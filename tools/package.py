"""Build the zip whose two folders are dragged into the game folder: python tools/package.py

It takes the plugin built from the current commit, so commit first and build Release after that. Python comes from
python.org as it is, except for the list of folders it imports from; download it once to the place in PYTHON_ZIP.
"""
import hashlib
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "phase1_rule_based" / "GTA5AutoPilot"
BUILT = PLUGIN / "bin" / "Release" / "net48"
TEXTS = {".txt", ".ini"}
HOME = "GTA5AutoPilot/"             # next to the game and not in "scripts", where every DLL is taken for a plugin
PYTHON_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
PYTHON_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"     # its MD5 is the one python.org gives
CAPTURE = ROOT / ".vision-deps" / "windows_capture" / "windows_capture.pyd"
CAPTURE_SHA256 = "9464e5a6a05e980418eeab6b3a774441b4c737ba6bd596ff0d1eead3e48bf7aa"    # as in windows-capture 2.0.1 on PyPI
PYTHON_ZIP = ROOT / "build" / "python" / PYTHON_URL.rpartition("/")[2]


def files():
    """Path in the zip -> file. Only files named here or known to Git, so no logs, pictures or keys get in."""
    found = {"scripts/GTA5AutoPilot.dll": BUILT / "GTA5AutoPilot.dll",
             "scripts/GTA5AutoPilot.ini": PLUGIN / "GTA5AutoPilot.ini",
             "scripts/Newtonsoft.Json.dll": BUILT / "Newtonsoft.Json.dll",
             HOME + "LICENSE.txt": ROOT / "LICENSE",
             HOME + "THIRD-PARTY.txt": ROOT / "packaging" / "THIRD-PARTY.txt",
             HOME + "tools/gta_client.py": ROOT / "tools" / "gta_client.py"}
    for name in ("INSTALL.txt", "INSTALL.zh-CN.txt"):
        found[name] = ROOT / "packaging" / name
    for name in git("ls-files", "agent").splitlines():
        if not name.startswith("agent/eval"):
            found[HOME + name] = ROOT / name
    return found


def verified(path, sha256):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        sys.exit(f"{path} is not the published file")
    return data


def programs():
    """Path in the zip -> content of Python itself and of the component that captures the game window."""
    data = verified(PYTHON_ZIP, PYTHON_SHA256)
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        found = {HOME + "python/" + name: source.read(name) for name in source.namelist()}
    paths = next(name for name in found if name.endswith("._pth"))      # it imports from the folders listed here only
    found[paths] = f"{paths.rpartition('/')[2][:-5]}.zip\r\n.\r\n..\r\n".encode()
    found[HOME + ".vision-deps/windows_capture/windows_capture.pyd"] = verified(CAPTURE, CAPTURE_SHA256)
    return found


def git(*args):
    return subprocess.run(("git",) + args, cwd=ROOT, check=True, capture_output=True, encoding="utf-8").stdout


def content(path):
    data = path.read_bytes()
    if path.suffix not in TEXTS:
        return data
    data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return b"\xef\xbb\xbf" + data if path.suffix == ".txt" and not data.isascii() else data    # for Notepad


def build(target, sources, more=()):
    target.parent.mkdir(exist_ok=True)
    contents = {**{name: content(path) for name, path in sources.items()}, **dict(more)}
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in sorted(contents.items()):
            out.writestr(name, data)
    return target


def main():
    version = re.search(r"<Version>(\d+\.\d+\.\d+)", (PLUGIN / "GTA5AutoPilot.csproj").read_text("utf-8")).group(1)
    if git("status", "--porcelain", "--untracked-files=no").strip():
        sys.exit("There are changes that are not committed.")
    # The build writes the version and the commit into the plugin.
    head, plugin = git("rev-parse", "HEAD").strip(), BUILT / "GTA5AutoPilot.dll"
    if not plugin.exists() or f"{version}+{head}".encode("utf-16-le") not in plugin.read_bytes():
        sys.exit("The plugin was not built from this commit. Build Release first.")
    if not PYTHON_ZIP.exists():
        sys.exit(f"Download {PYTHON_URL} to {PYTHON_ZIP.parent} first.")
    if not CAPTURE.exists():
        sys.exit("Install windows-capture 2.0.1 to .vision-deps first, see docs/VISION.md.")
    target = build(ROOT / "dist" / f"GTA5AutoPilot-v{version}.zip", files(), programs())
    print(f"{target}  {target.stat().st_size / 1e6:.1f} MB  {head[:7]}")


if __name__ == "__main__":
    main()
