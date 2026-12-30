"""Test agent for the driving agent. It types into Num6, answers confirmations and judges the result.

    python -m autotest                 # simulated game, canned model replies: free, offline, repeatable
    python -m autotest --live          # simulated game, real language model: needs a key, may cost money
    python -m autotest --live --vary 4 # also let the model rephrase every line, to look for weak spots
    python -m autotest --case crazy-mode --live --repeat 3

Pass or fail comes from the game state and fixed rules, never from a model's opinion.
Neither mode starts GTA V or uses real screenshots.
"""
import argparse
import copy
import json
import queue
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent.core import Agent
from agent.llm import LLMError, Session
from agent.nlu import CHINESE

from .phrasing import suggest
from .world import fixed_places, OPEN_ROAD, SceneCamera, SimGame

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name("cases.json")
OUTAGE = ("timeout", "network", "http", "not_configured")
WORKERS = 4         # cases run side by side, each with its own simulated game
CONFIRM_RUNS = 3    # a live failure is repeated, to tell a weak spot from a one-off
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
    actual = {"phase": phase, "style": state["drive_style"], "nav": state["nav"], "lang": state.get("lang"),
              "dest": (state["current"] or {}).get("id")}
    for key, value in actual.items():
        if key in expect and expect[key] != value:
            problems.append(f"{key} 应为 {expect[key]}，实际 {value}")
    problems += [f"回复缺少「{t}」" for t in expect.get("reply_has", []) if t not in reply]
    problems += [f"回复不应出现「{t}」" for t in expect.get("reply_lacks", []) if t in reply]
    if state.get("lang") == "en" and CHINESE.search(reply):
        problems.append("英文对话里出现中文")
    problems += [f"模型没有收到实测数据「{t}」" for t in expect.get("model_saw", []) if t not in saw]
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
    recorder, gaz = Recorder(model), fixed_places()
    result = {"id": case["id"], "title": case["title"], "why": case["why"], "status": "pass", "steps": []}
    game = SimGame().start()
    agent, camera = None, SceneCamera(game)
    try:
        # A trip is already under way. Set directly, so a broken planner cannot spoil the starting point.
        game._set_route(0, None, {"stops": [gaz.stop(case["start"])], "autostart": True}, legacy=False)
        agent = Agent(gaz, recorder, lambda text: None, port=game.port, log_path=str(log_path), reconnect=False,
                      game_input=True, preview_places=True, vision=camera)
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
            camera.facts = ""
            if not live:
                model.replies = list(step.get("model", []))
            started = time.monotonic()
            phase, reply = ask(game, step["say"], timeout)
            seconds = round(time.monotonic() - started, 2)
            state = dict(game._state(), lang=game.lang)
            problems = judge(step["expect"], phase, reply, state, recorder.saw + camera.facts, live)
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


def reworded(case, original, phrase, origin):
    """The same case with one line said differently."""
    case = copy.deepcopy(case)
    for step in case["steps"]:
        if step["say"] == original:
            step["say"] = phrase
    case["rewording"] = {"original": original, "phrase": phrase, "origin": origin}
    return case


def saved_rewordings(case):
    return [reworded(case, step["say"], phrase, "saved") for step in case["steps"] for phrase in step.get("variants", [])]


def new_rewordings(cases, chain, count):
    """Returns ({case id: reworded cases}, coverage). Coverage shows lines that ended up under-tested."""
    jobs = [(case, step) for case in cases for step in case["steps"] if "vary" in step]

    def work(job):
        case, step = job
        entry = {"case": case["title"], "line": step["say"], "wanted": count, "phrases": [], "rejected": [], "error": None}
        try:
            entry["phrases"], entry["rejected"] = suggest(chain, step, count)
        except LLMError as exc:
            entry["error"] = exc.kind
        return entry

    found, coverage = {}, []
    with ThreadPoolExecutor(WORKERS) as pool:
        for (case, step), entry in zip(jobs, pool.map(work, jobs)):
            coverage.append(entry)
            print(f"「{step['say']}」得到 {len(entry['phrases'])}/{count} 种说法"
                  + (f"，生成出错：{entry['error']}" if entry["error"] else ""), flush=True)
            found.setdefault(case["id"], []).extend(reworded(case, step["say"], p, "model") for p in entry["phrases"])
    return found, coverage


def probe(chain):
    """Seconds for bare requests without a key: connection cost alone, to compare with the model's answer time."""
    times = []
    for _ in range(3):
        started = time.monotonic()
        try:
            Session().open(urllib.request.Request(chain.providers[0].base_url + "/models"), 15).close()
        except urllib.error.HTTPError as exc:
            exc.close()         # 401 is expected
        except (OSError, ValueError):
            continue
        times.append(round(time.monotonic() - started, 2))
    return times


def run_and_confirm(case, scenes, chain, folder, number):
    """Runs a case. A live failure is run again, because a model does not always answer the same."""
    runs = []
    while True:
        log = f"{number:03d}-{case['id']}-{len(runs) + 1}.jsonl"
        result = run_case(case, scenes, chain or ScriptedModel(), folder / log)
        result["log"] = log
        runs.append(result)
        if chain is None or runs[0]["status"] != "fail" or len(runs) >= CONFIRM_RUNS:
            break
    result = runs[0]
    result["rewording"] = case.get("rewording")
    if result["status"] == "fail" and chain is not None:
        count = {s: sum(r["status"] == s for r in runs) for s in LABELS}
        result["failed_runs"] = "，".join(f"{LABELS[s]} {n} 次" for s, n in count.items() if n)
    return result


def label(result):
    text = result["title"]
    if result.get("rewording"):
        text += f"（「{result['rewording']['original']}」说成「{result['rewording']['phrase']}」）"
    return text


def version():
    try:
        commit = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True, text=True)
        return commit.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def write_report(folder, results, mode, commit, coverage=(), connection=None):
    (folder / "results.json").write_text(json.dumps(
        {"mode": mode, "commit": commit, "connection_seconds": connection, "coverage": list(coverage),
         "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    count = {s: sum(r["status"] == s for r in results) for s in LABELS}
    lines = ["# 自动测试报告", "",
             f"- 模式：{'真实语言模型' if mode == 'live' else '预设模型回复'} + 模拟游戏（没有运行 GTA，没有真实画面）",
             f"- 代码版本：{commit}", "- 结果：" + "，".join(f"{LABELS[s]} {n}" for s, n in count.items())]
    calls = sorted(c["seconds"] for r in results for s in r["steps"] for c in s["planner"])
    if mode == "live" and calls:
        lines.append(f"- 模型每次调用：中位 {calls[len(calls) // 2]} 秒；不带密钥的空连接：{connection or '失败'} 秒")
    if coverage:
        lines += ["", "## 换说法的覆盖情况", "", "| 原话 | 用例 | 得到 | 弃用的说法 |", "|---|---|---|---|"]
        for c in coverage:
            got = f"{len(c['phrases'])}/{c['wanted']}" + (f"（出错：{c['error']}）" if c["error"] else "")
            lines.append(f"| {c['line']} | {c['case']} | {got} | {' / '.join(c['rejected']).replace('|', ' ') or '无'} |")
    lines += ["", "| 用例 | 结果 | 最长答复 |", "|---|---|---|"]
    for r in results:
        slowest = max((s["seconds"] for s in r["steps"]), default=0)
        lines.append(f"| {label(r)} | {LABELS[r['status']]} | {slowest:.1f} 秒 |")
    for r in results:
        if r["status"] == "pass":
            continue
        lines += ["", f"## {LABELS[r['status']]}：{label(r)}", "", f"来历：{r['why']}", ""]
        rewording, replace = r.get("rewording"), ""
        if rewording:
            replace = f' --replace "{rewording["original"]}" "{rewording["phrase"]}"'
            if rewording["origin"] == "model":
                lines += ["这句话由模型改写。先确认意思没变，再当作漏洞处理。", ""]
        if "failed_runs" in r:
            lines += [f"重复运行：{r['failed_runs']}", ""]
        for s in r["steps"]:
            lines += [f"- 输入：{s['say']}", f"  - 回复：{' / '.join(s['reply'].splitlines()) or '（无）'}"]
            lines += [f"  - **{p}**" for p in s["problems"]]
        if "error" in r:
            lines.append(f"- {r['error']}")
        lines += ["", f"复现：`python -m autotest --case {r['id']}{' --live' if mode == 'live' else ''}{replace}`",
                  f"通信记录：`{r['log']}`"]
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    data = json.loads(CASES.read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="use the real language model (needs a key, may cost money)")
    parser.add_argument("--case", action="append", choices=[c["id"] for c in data["cases"]], help="run only this case")
    parser.add_argument("--repeat", type=int, default=1, help="run every case N times; useful with --live")
    parser.add_argument("--vary", type=int, default=0, metavar="N", help="with --live: let the model write up to N rewordings per line")
    parser.add_argument("--replace", nargs=2, metavar=("LINE", "TEXT"), help="say TEXT instead of LINE, to reproduce a finding")
    parser.add_argument("--out", type=Path, help="report folder (default: tools/logs/autotest-<time>)")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if args.vary and not args.live or not 0 <= args.vary <= 10:
        parser.error("--vary takes 1 to 10 and needs --live")
    chosen = [c for c in data["cases"] if not args.case or c["id"] in args.case]
    if args.replace:
        chosen = [reworded(c, *args.replace, "manual") for c in chosen if args.replace[0] in [s["say"] for s in c["steps"]]]
        if not chosen:
            parser.error("--replace: no selected case contains that line")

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
    connection = probe(chain) if chain else None
    found, coverage = new_rewordings(chosen, chain, args.vary) if args.vary and not args.replace else ({}, [])
    runs = []
    for case in chosen:
        extra = [] if args.replace else saved_rewordings(case) if chain is None else found.get(case["id"], [])
        runs += [run for run in [case] + extra for _ in range(args.repeat)]
    results = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for result in pool.map(lambda job: run_and_confirm(job[1], scenes, chain, folder, job[0]), enumerate(runs, 1)):
            results.append(result)
            note = f"（{result['failed_runs']}）" if "failed_runs" in result else ""
            print(f"[{LABELS[result['status']]}] {label(result)}{note}", flush=True)
            for step in result["steps"]:
                for problem in step["problems"]:
                    print(f"    「{step['say']}」：{problem}", flush=True)
            if "error" in result:
                print("    " + result["error"], flush=True)
    write_report(folder, results, "live" if args.live else "scripted", version(), coverage, connection)
    print("报告：" + str(folder / "report.md"))
    return 0 if all(r["status"] == "pass" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
