"""Test agent for the driving agent. It types into Num6, answers confirmations and judges the result.

    python -m autotest                 # simulated game, canned model replies: free, offline, repeatable
    python -m autotest --live          # simulated game, real language model: needs a key, may cost money
    python -m autotest --case crazy-mode --live --repeat 3

Pass or fail comes from the game state and fixed rules, never from a model's opinion.
Neither mode starts GTA V or uses real screenshots.
"""
import argparse
import json
import queue
import re
import subprocess
import sys
import time
from pathlib import Path

from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent.llm import LLMError

from .world import OPEN_ROAD, SceneCamera, SimGame

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name("cases.json")
OUTAGE = ("timeout", "network", "http", "not_configured")
LABELS = {"pass": "通过", "fail": "失败", "inconclusive": "无法判定"}


class ScriptedModel:
    """Plays back the replies written in the case, including the bad ones seen in real runs."""
    def __init__(self):
        self.replies = []

    def chat(self, messages, tools=None):
        offered = {t["function"]["name"] for t in tools or []}
        while self.replies:
            name, args = self.replies.pop(0)
            if name in offered:
                return {"tool_calls": [{"type": "function", "function": {
                    "name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}
        raise LLMError("bad_response", "no scripted reply fits the offered tools")


class Recorder:
    """Passes calls through and keeps what the planner was told and what it chose."""
    def __init__(self, model):
        self.model = model
        self.begin()

    def begin(self):
        self.saw, self.calls, self.outage = "", [], None

    def chat(self, messages, tools=None):
        self.saw += "".join(m["content"] or "" for m in messages if m["role"] == "tool")
        started = time.monotonic()
        try:
            message = self.model.chat(messages, tools)
        except LLMError as exc:
            if exc.kind in OUTAGE:
                self.outage = exc.kind
            self.calls.append({"error": exc.kind, "seconds": round(time.monotonic() - started, 2)})
            raise
        chosen = [c.get("function") for c in message.get("tool_calls") or []]
        self.calls.append({"tools": chosen or message.get("content"), "seconds": round(time.monotonic() - started, 2)})
        return message


def judge(expect, phase, reply, state, saw, live):
    """Returns the list of broken expectations."""
    problems = []
    actual = {"phase": phase, "style": state["drive_style"], "nav": state["nav"],
              "dest": (state["current"] or {}).get("id")}
    for key, value in actual.items():
        if key in expect and expect[key] != value:
            problems.append(f"{key} 应为 {expect[key]}，实际 {value}")
    problems += [f"回复缺少「{t}」" for t in expect.get("reply_has", []) if t not in reply]
    problems += [f"回复不应出现「{t}」" for t in expect.get("reply_lacks", []) if t in reply]
    problems += [f"模型没有收到实测数据「{t}」" for t in expect.get("planner_saw", []) if t not in saw]
    # With canned replies this would only test the script itself.
    if live and "live_reply" in expect and not re.search(expect["live_reply"], reply):
        problems.append(f"回复不符合 {expect['live_reply']}")
    return problems


def ask(game, text, timeout):
    """Type one line into Num6 and wait for the answer. Progress notices are skipped."""
    while not game.replies.empty():
        game.replies.get_nowait()
    game.type_num6(text)
    deadline = time.monotonic() + timeout
    while True:
        try:
            phase, reply = game.replies.get(timeout=max(0.01, deadline - time.monotonic()))
        except queue.Empty:
            return "no_answer", ""
        if phase != "notice":
            return phase, reply


def run_case(case, scenes, model, log_path, timeout=40):
    live = not isinstance(model, ScriptedModel)
    recorder, gaz = Recorder(model), Gazetteer()
    result = {"id": case["id"], "title": case["title"], "why": case["why"], "status": "pass", "steps": []}
    game = SimGame().start()
    agent = None
    try:
        # A trip is already under way. Set directly, so a broken planner cannot spoil the starting point.
        game._set_route(0, None, {"stops": [gaz.stop(case["start"])], "autostart": True}, legacy=False)
        agent = Agent(gaz, recorder, lambda text: None, port=game.port, log_path=str(log_path), reconnect=False,
                      game_input=True, preview_places=True, vision=SceneCamera(game))
        deadline = time.monotonic() + 5
        if not agent.connect():
            raise RuntimeError("无法连接模拟游戏")
        while game.num6 is None:
            if time.monotonic() > deadline:
                raise RuntimeError("Num6 注册超时")
            time.sleep(.02)
        for step in case["steps"]:
            game.scene = scenes[step["scene"]] if "scene" in step else game.scene
            time.sleep(.3)      # let a heartbeat carry the new state to the agent
            recorder.begin()
            if not live:
                model.replies = list(step.get("model", []))
            started = time.monotonic()
            phase, reply = ask(game, step["say"], timeout)
            seconds = round(time.monotonic() - started, 2)
            state = game._state()
            problems = judge(step["expect"], phase, reply, state, recorder.saw, live)
            result["steps"].append({
                "say": step["say"], "reply": reply, "phase": phase, "seconds": seconds, "problems": problems,
                "state": {k: state[k] for k in ("nav", "drive_style", "at_light", "speed_mps", "current")},
                "planner": recorder.calls})
            if recorder.outage:     # keyword mode answered instead, which says nothing about the model
                result["status"], result["error"] = "inconclusive", "模型接口故障：" + recorder.outage
                break
            if problems:
                result["status"] = "fail"
                break       # later steps depend on this one
    except Exception as exc:
        result["status"] = "inconclusive"
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if agent:
            agent.close()
        game.stop()
    return result


def version():
    try:
        commit = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True, text=True)
        return commit.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def write_report(folder, results, mode, commit):
    (folder / "results.json").write_text(json.dumps(
        {"mode": mode, "commit": commit, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    count = {s: sum(r["status"] == s for r in results) for s in LABELS}
    lines = ["# 自动测试报告", "",
             f"- 模式：{'真实语言模型' if mode == 'live' else '预设模型回复'} + 模拟游戏（没有运行 GTA，没有真实画面）",
             f"- 代码版本：{commit}", "- 结果：" + "，".join(f"{LABELS[s]} {n}" for s, n in count.items()), "",
             "| 用例 | 结果 | 最长答复 |", "|---|---|---|"]
    for r in results:
        slowest = max((s["seconds"] for s in r["steps"]), default=0)
        lines.append(f"| {r['title']} | {LABELS[r['status']]} | {slowest:.1f} 秒 |")
    for r in results:
        if r["status"] == "pass":
            continue
        lines += ["", f"## {LABELS[r['status']]}：{r['title']}", "", f"来历：{r['why']}", ""]
        for s in r["steps"]:
            lines += [f"- 输入：{s['say']}", f"  - 回复：{' / '.join(s['reply'].splitlines()) or '（无）'}"]
            lines += [f"  - **{p}**" for p in s["problems"]]
        if "error" in r:
            lines.append(f"- {r['error']}")
        lines += ["", f"复现：`python -m autotest --case {r['id']}{' --live' if mode == 'live' else ''}`",
                  f"通信记录：`{r['log']}`"]
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    data = json.loads(CASES.read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="use the real language model (needs a key, may cost money)")
    parser.add_argument("--case", action="append", choices=[c["id"] for c in data["cases"]], help="run only this case")
    parser.add_argument("--repeat", type=int, default=1, help="run every case N times; useful with --live")
    parser.add_argument("--out", type=Path, help="report folder (default: tools/logs/autotest-<time>)")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")

    chain = None
    if args.live:
        from agent.llm import chain_from_env
        from agent.windows import credentials
        chain = chain_from_env()
        if not chain.providers:
            chain = credentials()
        if not chain.providers:
            parser.error("--live needs a model key")
    folder = args.out or ROOT / "tools" / "logs" / time.strftime("autotest-%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    scenes = {name: dict(OPEN_ROAD, **scene) for name, scene in data["scenes"].items()}
    results = []
    for case in data["cases"]:
        if args.case and case["id"] not in args.case:
            continue
        for attempt in range(args.repeat):
            log = f"{case['id']}-{attempt + 1}.jsonl"
            result = run_case(case, scenes, chain or ScriptedModel(), folder / log)
            result["log"] = log
            results.append(result)
            print(f"[{LABELS[result['status']]}] {case['title']}", flush=True)
            for step in result["steps"]:
                for problem in step["problems"]:
                    print(f"    「{step['say']}」：{problem}", flush=True)
            if "error" in result:
                print("    " + result["error"], flush=True)
    write_report(folder, results, "live" if args.live else "scripted", version())
    print("报告：" + str(folder / "report.md"))
    return 0 if all(r["status"] == "pass" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
