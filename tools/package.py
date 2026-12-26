"""Build the zip that people can install without compiling anything: python tools/package.py

It takes the plugin built from the current commit, so commit first and build Release after that.
"""
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "phase1_rule_based" / "GTA5AutoPilot"
BUILT = PLUGIN / "bin" / "Release" / "net48"
TEXTS = {".txt", ".cmd", ".ini"}


def files():
    """Path in the zip -> file. Only files named here or known to Git, so no logs, pictures or keys get in."""
    found = {"copy-to-scripts/" + name: BUILT / name
             for name in ("GTA5AutoPilot.dll", "GTA5AutoPilot.ini", "Newtonsoft.Json.dll")}
    for name in ("INSTALL.txt", "INSTALL.zh-CN.txt", "THIRD-PARTY.txt"):
        found[name] = ROOT / "packaging" / name
    for name in ("Start-Navigation.cmd", "Start-Vision.cmd", "Start-Vision-English.cmd", "tools/gta_client.py"):
        found[name] = ROOT / name
    for name in git("ls-files", "agent").splitlines():
        if not name.startswith("agent/eval"):
            found[name] = ROOT / name
    return found


def git(*args):
    return subprocess.run(("git",) + args, cwd=ROOT, check=True, capture_output=True, encoding="utf-8").stdout


def content(path):
    data = path.read_bytes()
    if path.suffix not in TEXTS:
        return data
    data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return b"\xef\xbb\xbf" + data if path.suffix == ".txt" and not data.isascii() else data    # for Notepad


def build(target, sources):
    target.parent.mkdir(exist_ok=True)
    top = target.stem + "/"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name, path in sorted(sources.items()):
            out.writestr(top + name, content(path))
    return target


def main():
    version = re.search(r"<Version>(\d+\.\d+)", (PLUGIN / "GTA5AutoPilot.csproj").read_text("utf-8")).group(1)
    if git("status", "--porcelain", "--untracked-files=no").strip():
        sys.exit("There are changes that are not committed.")
    # The build writes the version and the commit into the plugin.
    head, plugin = git("rev-parse", "HEAD").strip(), BUILT / "GTA5AutoPilot.dll"
    if not plugin.exists() or f"{version}.0+{head}".encode("utf-16-le") not in plugin.read_bytes():
        sys.exit("The plugin was not built from this commit. Build Release first.")
    target = build(ROOT / "dist" / f"GTA5AutoPilot-v{version}.zip", files())
    print(f"{target}  {target.stat().st_size / 1024:.0f} KB  {head[:7]}")


if __name__ == "__main__":
    main()
