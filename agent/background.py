"""The assistant as the game starts it: without a console, and it ends with the game.

The plugin runs  python -m agent.background <GTA5AutoPilot.ini> <zh|en>  and holds the other end of standard input. The
keys are read from the ini file, so they are on no command line; nothing here prints or logs them.
"""
import configparser
import os
import sys
import threading
import time
from pathlib import Path

from .core import Agent
from .language import speaker
from .llm import QWEN_BEIJING, QWEN_SINGAPORE, chain_from_env
from .roam import from_logs
from .windows import local_places, log_status, stay_awake

KEEP = 30                   # sessions whose logs are kept; an hour on the road takes about 2 MB
NO_KEY = ("还没有可用的密钥，现在只听得懂“先去机场，再去赌场”这类简单的话。\n要用大模型：退出游戏，用记事本打开游戏文件夹里的 "
          "scripts\\GTA5AutoPilot.ini，把密钥粘贴在等号后面，保存后再开游戏。")
BAD_KEY = "{service} 不认这个密钥。请退出游戏，检查 scripts\\GTA5AutoPilot.ini 里的密钥，千问还要看区域对不对，再开游戏。"


def keys(path):
    """What chain_from_env() needs, from the settings of the plugin. Without a usable key it is empty."""
    ini = configparser.ConfigParser(interpolation=None, strict=False, allow_no_value=True, inline_comment_prefixes=(";",))
    try:
        ini.read_string(Path(path).read_bytes().decode("utf-8-sig", "replace"))
    except (OSError, configparser.Error) as exc:
        print("settings:", type(exc).__name__)      # its message can quote a line with a key

    def value(name):
        text = (ini.get("Assistant", name, fallback="") or "").strip(" \t\"'")
        return text if text.isascii() and " " not in text else ""
    found = {"DEEPSEEK_API_KEY": value("DeepSeekKey"), "DASHSCOPE_API_KEY": value("QwenKey"),
             "QWEN_BASE_URL": QWEN_BEIJING if value("QwenRegion").lower().startswith("b") else QWEN_SINGAPORE}
    return found if found["DEEPSEEK_API_KEY"] or found["DASHSCOPE_API_KEY"] else {}


def open_log(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for old in sorted(folder.glob("agent-*.jsonl"))[:-KEEP]:
        try:
            old.unlink()
        except OSError:
            pass        # still in use
    path = folder / "assistant.log"
    fresh = path.exists() and path.stat().st_size > 1_000_000
    return path.open("w" if fresh else "a", encoding="utf-8", buffering=1)


def main(ini, lang="zh"):
    os.environ["GTA_LANG"] = lang
    folder = Path(os.environ["LOCALAPPDATA"]) / "GTA5AutoPilot" / "logs"
    sys.stdout = sys.stderr = open_log(folder)
    stamp, t = time.strftime("%Y%m%d-%H%M%S"), speaker(lang)
    chain = chain_from_env(keys(ini))
    print(stamp, "started, models:", ", ".join(p.name for p in chain.providers) or "none")
    agent = Agent(local_places(), chain if chain.providers else None, lambda text: None,
                  log_path=str(folder / f"agent-{stamp}.jsonl"), confirm=True, reconnect=True, dwell_s=4, game_input=True,
                  preview_places=True, roads=from_logs(folder), lang=lang,
                  about={"background": True, **({} if chain.providers else {"note": t(NO_KEY)})})
    rejected = set()

    def attempt(provider, error):
        status = log_status(error) if error else "response"
        print(time.strftime("%H:%M:%S"), provider.name, provider.model, status)
        if status == "HTTP 401" and provider.name not in rejected:
            rejected.add(provider.name)
            agent.notice(BAD_KEY, service={"qwen": agent.t("Qwen 百炼")}.get(provider.name, "DeepSeek"))
    chain.on_attempt = attempt
    if not agent.connect():
        agent.start_reconnect()
    threading.Thread(target=stay_awake, args=(agent,), daemon=True).start()
    sys.stdin.buffer.read()         # until the game lets go of it, or is gone
    last_resort = threading.Timer(10, os._exit, (0,))
    last_resort.daemon = True
    last_resort.start()
    agent.close()
    print(time.strftime("%Y%m%d-%H%M%S"), "ended")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
