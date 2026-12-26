"""The zip for people who do not compile anything: complete, able to start, and without private files."""
import configparser
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import package  # noqa: E402

INI = package.PLUGIN / "GTA5AutoPilot.ini"


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        folder = Path(cls.temp.name)
        # The compiled files are not in Git, so stand-ins take their place here.
        sources = {name: INI if path.parent == package.BUILT else path for name, path in package.files().items()}
        cls.zip = package.build(folder / "GTA5AutoPilot-v9.9.zip", sources)
        with zipfile.ZipFile(cls.zip) as z:
            cls.names = z.namelist()
            z.extractall(folder)
        cls.top = folder / "GTA5AutoPilot-v9.9"

    def test_assistant_starts_from_the_package_alone(self):
        code = ("import agent.windows, agent.vision, agent.collect, agent.survey, agent.cli;"
                "print(len(agent.windows.local_places().places), agent.windows.__file__)")
        run = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code], cwd=self.top, capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(run.stdout.startswith("81 "), run.stdout)
        self.assertIn("GTA5AutoPilot-v9.9", run.stdout)

    def test_nothing_private_or_needless(self):
        for name in self.names:
            for word in ("logs", "scenes", "captured", ".env", "HANDOFF", "eval", "tests/", ".pdb"):
                self.assertNotIn(word, name)

    def test_plugin_folder_and_notes(self):
        inside = {n.split("/", 1)[1] for n in self.names}
        self.assertEqual({n for n in inside if n.startswith("copy-to-scripts/")},
                         {"copy-to-scripts/" + n for n in ("GTA5AutoPilot.dll", "GTA5AutoPilot.ini", "Newtonsoft.Json.dll")})
        self.assertLessEqual({"INSTALL.txt", "INSTALL.zh-CN.txt", "THIRD-PARTY.txt", "Start-Navigation.cmd"}, inside)
        self.assertTrue((self.top / "INSTALL.zh-CN.txt").read_bytes().startswith(b"\xef\xbb\xbf"))
        cmd = (self.top / "Start-Navigation.cmd").read_bytes()
        self.assertEqual(cmd.count(b"\n"), cmd.count(b"\r\n"))

    def test_nobody_is_invincible_unless_asked(self):
        ini = configparser.ConfigParser()
        ini.read_string(INI.read_text("utf-8"))
        self.assertFalse(ini.getboolean("Testing", "Protection"))


if __name__ == "__main__":
    unittest.main()
