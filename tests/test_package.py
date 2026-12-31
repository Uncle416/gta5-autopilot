"""The zip whose two folders are dragged into the game folder: complete, able to run by itself, and without private files."""
import configparser
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import package  # noqa: E402
from agent import background  # noqa: E402
from mock_game import MockGame  # noqa: E402

INI = package.PLUGIN / "GTA5AutoPilot.ini"


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.game = Path(cls.temp.name) / "Epic Games" / "侠盗 V"        # a space and Chinese, as on many computers
        # The compiled files are not in Git, so stand-ins take their place here. Python is not in Git either.
        sources = {name: INI if path.parent == package.BUILT else path for name, path in package.files().items()}
        cls.own_python = package.PYTHON_ZIP.exists() and package.CAPTURE.exists()
        target = package.build(Path(cls.temp.name) / "GTA5AutoPilot-v9.9.zip", sources, package.programs() if cls.own_python else ())
        with zipfile.ZipFile(target) as z:
            cls.names = z.namelist()
            z.extractall(cls.game)
        cls.home = cls.game / "GTA5AutoPilot"
        cls.python = cls.home / "python" / "python.exe" if cls.own_python else Path(sys.executable)

    def test_two_folders_and_the_notes(self):
        self.assertEqual({n.split("/")[0] for n in self.names}, {"scripts", "GTA5AutoPilot", "INSTALL.txt", "INSTALL.zh-CN.txt"})
        self.assertEqual({n for n in self.names if n.startswith("scripts/")},
                         {"scripts/" + n for n in ("GTA5AutoPilot.dll", "GTA5AutoPilot.ini", "Newtonsoft.Json.dll")})
        self.assertTrue((self.game / "INSTALL.zh-CN.txt").read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertIn("MIT License", (self.home / "LICENSE.txt").read_text("utf-8"))

    def test_nothing_private_or_needless(self):
        for name in self.names:
            for word in ("logs", "scenes", "captured", ".env", "HANDOFF", "eval", "tests/", ".pdb", ".cmd"):
                self.assertNotIn(word, name)

    def test_settings_as_delivered(self):
        ini = configparser.ConfigParser()
        ini.read_string((self.game / "scripts" / "GTA5AutoPilot.ini").read_text("utf-8"))
        self.assertFalse(ini.getboolean("Testing", "Protection"))       # nobody is invincible unless they ask
        self.assertTrue(ini.getboolean("Assistant", "AutoStart"))
        self.assertEqual(dict(ini["Keys"]), {"chat": "F9", "stop": "F11"})
        self.assertEqual((ini["Assistant"]["DeepSeekKey"], ini["Assistant"]["QwenKey"]), ("", ""))

    def start(self, prelude="", name=""):
        """The assistant with a simulated game. Returns both, a function to wait and one that reads all its logs."""
        game = MockGame(port=0, speedup=2000.0, heartbeat_s=.05).start()
        self.addCleanup(game.stop)
        logs = Path(self.temp.name) / (self.id() + name)
        # The port is fixed in the package, so this test hands over its own.
        code = (f"import sys, agent.core as c; c.Agent.__init__.__defaults__ = "
                f"tuple({game.port} if d == 21556 else d for d in c.Agent.__init__.__defaults__)\n"
                f"from agent import background\n{prelude}\nsys.exit(background.main(*sys.argv[1:]))")
        run = subprocess.Popen([self.python, "-B", "-X", "utf8", "-c", code, self.game / "scripts" / "GTA5AutoPilot.ini", "zh"],
                               cwd=self.home, stdin=subprocess.PIPE, env={**os.environ, "LOCALAPPDATA": str(logs)})
        self.addCleanup(run.stdin.close)
        self.addCleanup(run.wait, 5)
        self.addCleanup(run.kill)

        def log():
            return "\n".join(p.read_text("utf-8") for p in logs.rglob("*") if p.is_file())

        def wait(text):
            end = time.monotonic() + 15
            while text not in log().replace("\\", ""):
                self.assertIsNone(run.poll(), "it ended by itself: " + log()[-2000:])
                self.assertLess(time.monotonic(), end, text + " is missing: " + log()[-2000:])
                time.sleep(.05)
        wait('"error": "unknown_type"')      # the simulated game has no Num6 window; pretend that it has
        game._broadcast({"type": "ack", "id": "num6", "ok": True})
        return game, run, wait, log

    def test_it_runs_from_there_and_ends_when_the_game_lets_go(self):
        game, run, wait, log = self.start()
        hello = next(json.loads(json.loads(line)["line"]) for line in log().splitlines() if "register_agent" in line)
        self.assertEqual((hello["background"], hello["vision"], hello["note"]), (True, False, background.NO_KEY))
        game._broadcast({"type": "event", "event": "user_input", "text": "先去钻石赌场，再去伽利略天文台"})
        wait('"phase": "confirm"')
        game._broadcast({"type": "event", "event": "user_input", "text": "好"})
        wait("mission_completed")
        run.stdin.close()
        self.assertEqual(run.wait(5), 0)
        self.assertRegex(log(), r"\d ended\n")

    def test_a_key_that_does_not_work_is_explained(self):
        game, run, wait, log = self.start("""
from agent.llm import LLMError, Provider, LLMChain
codes = iter(("401 key sk-secret", "401 key sk-secret", "402 Insufficient Balance"))
class Bad(Provider):
    def chat(self, *args): raise LLMError("http", "deepseek HTTP " + next(codes))
background.chain_from_env = lambda env: LLMChain([Bad("deepseek", "https://example.test", "sk-secret", "m")])""")
        self.assertNotIn('note\\"', log())
        for text, answer in (("我想去个能看海的地方", "密钥被拒绝"), ("找个热闹的地方", "密钥被拒绝"), ("带我去吃饭", "账户余额不足")):
            game._broadcast({"type": "event", "event": "user_input", "text": text})
            wait(answer)
            wait(text)
            time.sleep(.2)
        wait("余额")
        self.assertEqual(log().count("不认这个密钥"), 1)          # said once, next to the answer
        self.assertNotIn("sk-secret", log())

    def test_vision_with_the_component_from_the_package(self):
        if not self.own_python:
            self.skipTest("Python or the capture component has not been downloaded")
        ini = self.game / "scripts" / "GTA5AutoPilot.ini"
        before = ini.read_text("utf-8")
        self.addCleanup(ini.write_text, before, "utf-8")
        for key, state, note in (("", "off", "还没填千问密钥"), ("sk-test", "on", None)):
            with self.subTest(key=key):
                ini.write_text(before.replace("Vision = false", "Vision = true").replace("QwenKey =", "QwenKey = " + key), "utf-8")
                game, run, wait, log = self.start(name=state)
                hello = next(json.loads(json.loads(line)["line"]) for line in log().splitlines() if "register_agent" in line)
                self.assertEqual((hello["vision"], hello.get("note", "").count(note or "看图")), (state == "on", bool(note)))
                wait("vision: " + state)
                if state == "on":       # no game window here, so nothing is sent
                    game._broadcast({"type": "event", "event": "user_input", "text": "看图：前面有什么？"})
                    wait("没有新鲜的游戏画面")


class Keys(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.ini"
            path.write_bytes(text.encode("utf-8-sig"))
            return background.settings(path)

    @staticmethod
    def usable(found):
        return found["DEEPSEEK_API_KEY"] or found["DASHSCOPE_API_KEY"] or "VISION" in found

    def test_the_file_as_delivered_with_a_key_pasted_in(self):
        text = INI.read_text("utf-8")
        self.assertFalse(self.usable(self.read(text)))
        found = self.read(text.replace("DeepSeekKey =", 'DeepSeekKey = "sk-test" ').replace("= singapore", "= Beijing"))
        self.assertEqual((found["DEEPSEEK_API_KEY"], found["DASHSCOPE_API_KEY"]), ("sk-test", ""))
        self.assertIn("//dashscope.aliyuncs", found["QWEN_BASE_URL"])
        self.assertIn("dashscope-intl", self.read(text.replace("QwenKey =", "QwenKey=sk-test"))["QWEN_BASE_URL"])

    def test_what_cannot_be_a_key(self):
        for text in ("", "sk-test", "[Assistant]\nsk-test", "[Assistant]\nDeepSeekKey = 在这里粘贴", "[Assistant]\nDeepSeekKey = my key"):
            with self.subTest(text=text), unittest.mock.patch("builtins.print") as printed:
                self.assertFalse(self.usable(self.read(text)))
                self.assertNotIn("sk-test", str(printed.call_args_list))
        self.assertFalse(self.usable(background.settings("does-not-exist.ini")))

    def test_the_game_is_only_looked_at_when_allowed(self):
        text = INI.read_text("utf-8")
        self.assertNotIn("VISION", self.read(text))
        self.assertIn("VISION", self.read(text.replace("Vision = false", "Vision = True")))


if __name__ == "__main__":
    unittest.main()
