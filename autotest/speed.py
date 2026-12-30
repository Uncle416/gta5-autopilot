"""How much faster can an answer that needs a look at the screen be, and is it still right?

    python -m autotest.speed                  # offline: what will be asked
    python -m autotest.speed --live           # ask the real models (needs keys, may cost money)
    python -m autotest.speed --replies FILE   # grade saved replies again, no calls

Every question goes through the assistant's own code in three ways: one step after the other, with the look started
while the planner is still choosing, and with the vision model wording the answer itself on top of that.
The questions are in tools/scenes/speed.json, about saved pictures and what was measured with them:
[{"image": "drive/0001.jpg", "question": "前面有几辆车？", "answer": 2}, ...]
Graded is the first thing the reply says about what was asked: how many cars or people, or which colour. "Cannot tell"
is not zero, and a look that never reached the model is shown apart from a wrong answer.
"""
import argparse
import json
import re
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent.gazetteer import Gazetteer
from agent.llm import LLMChain, Provider, chain_from_env
from agent.nlu import COUNT, STYLES, Context, interpret, to_number
from agent.perception import SceneTurn
from agent.spatial import describe
from agent.vision import Vision, vision_model
from autotest import sight

WAYS = {"原来": {"head_start": False, "one_answer": False}, "提前看": {"head_start": True, "one_answer": False},
        "提前看＋直接答": {"head_start": True, "one_answer": True}}
# Fixed before the first run: faster is only better if hardly any answer gets worse.
FASTER, WORSE = .5, 1       # seconds saved at the median, right answers that may be lost
COLOURS = "红绿黄黑白灰银蓝橙棕"
NONE = "(?:没有|没看到|看不到|未见|无)"
CARS = re.compile(rf"({COUNT})\s*[辆台]|{NONE}前?车")
PEOPLE = re.compile(rf"({COUNT})\s*(?:[名位]|个?行?人|个(?!\w))|{NONE}行?人|行?人数量?[为是]\s*({COUNT})")
RIGHT, WRONG, UNSAID, FAILED = "✓", "✗", "？", "—"


class Still(Vision):
    """Sees one saved picture and nothing else."""
    def __init__(self, model, jpg):
        self.jpg = jpg
        super().__init__(model)

    @property
    def frames(self):
        return [(time.monotonic() - .1, self.jpg)]

    @frames.setter
    def frames(self, _):
        pass


def load(folder):
    return sight.by_eye(folder, "speed.json")


def surroundings(sample):
    return describe(sample["spatial"]) + ("\n本车正停在红灯前。" if sample["at_light"] else "")


def ask(item, path, sample, way, gaz, chain, eyes):
    style = sample.get("drive_style")
    ctx = Context(nav="driving", queue=[{"id": "lsia", "name": gaz.name("lsia")}], drive_style=style if style in STYLES else "standard")
    scene = SceneTurn(item["question"], ctx, gaz, chain, Still(eyes, path.read_bytes()), None, lambda: True, lambda: surroundings(sample))
    vars(scene).update(WAYS[way])
    started = time.monotonic()
    decision = interpret(item["question"], ctx, gaz, chain, scene)
    return {"image": item["image"], "question": item["question"], "way": way, "reply": decision.text or decision.question,
            "seconds": round(time.monotonic() - started, 2), "looked": bool(scene.observation), "trigger": scene.trigger}


def ask_all(found, chain, eyes, file):
    """The three ways one after the other for each question, in turning order. Questions run side by side."""
    local, lock, gaz, done = threading.local(), threading.Lock(), Gazetteer(), 0

    def job(numbered):
        nonlocal done
        number, (item, path, sample) = numbered
        if not hasattr(local, "chain"):         # a client serves one call at a time
            local.chain, local.eyes = LLMChain([own(p) for p in chain.providers]), own(eyes)
        for k in range(len(WAYS)):
            way = list(WAYS)[(number + k) % len(WAYS)]
            record = ask(item, path, sample, way, gaz, local.chain, local.eyes)
            with lock:
                print(json.dumps(record, ensure_ascii=False), file=file, flush=True)
                done += 1
                print(f"\r{done}/{len(found) * len(WAYS)}", end="", flush=True)

    with ThreadPoolExecutor(sight.WORKERS) as pool:
        list(pool.map(job, enumerate(found)))
    print()


def own(p):
    return Provider(p.name, p.base_url, p.api_key, p.model, p.timeout, p.extra_body, p.tool_choice)


# --------------------------------------------------------------------------
# Grading
# --------------------------------------------------------------------------

def said(item, reply):
    """The number or colour the reply gives for what was asked, None if it gives none."""
    if isinstance(item["answer"], int):
        found = (CARS if "车" in item["question"] else PEOPLE).search(reply)
        return found and to_number(next(filter(None, found.groups()), "0"))
    # "The red-green light is green", "not red but green": neither names red.
    found = re.search(f"[{COLOURS}]", re.sub("红黄?绿灯|不是[^，。；]*", "", reply))
    return found and found.group()


def mark(item, record):
    if record["trigger"] and not record["looked"]:
        return FAILED           # it asked for a look and got none: no connection, no answer
    value = said(item, record["reply"])
    if value is None:
        return UNSAID
    return RIGHT if value in (item["answer"] if isinstance(item["answer"], list) else [item["answer"]]) else WRONG


def report(found, records):
    items = [item for item, *_ in found]
    by_way = {way: {(r["image"], r["question"]): r for r in records if r["way"] == way} for way in WAYS}
    lines = ["# 看图提速对比", "", f"{len({i['image'] for i in items})} 张图，{len(items)} 个问题，三种做法各问一遍。", "",
             "| 做法 | 耗时中位数 | 九成在 | 最慢 | 答对 | 看图没成功 | 不算没成功的，答对 |", "|---|---|---|---|---|---|---|"]
    middle, marks = {}, {}
    for way, answers in by_way.items():
        rows = [(i, answers[i["image"], i["question"]]) for i in items if (i["image"], i["question"]) in answers]
        if not rows:
            continue
        seconds = sorted(r["seconds"] for _, r in rows)
        middle[way] = statistics.median(seconds)
        graded = [mark(i, r) for i, r in rows]
        marks[way] = {(i["image"], i["question"]): m == RIGHT for (i, _), m in zip(rows, graded)}
        lines.append(f"| {way} | {middle[way]:.1f} 秒 | {seconds[int(len(seconds) * .9)]:.1f} 秒内 | {seconds[-1]:.1f} 秒 | "
                     f"{sight._rate([m == RIGHT for m in graded])} | {graded.count(FAILED)} | "
                     f"{sight._rate([m == RIGHT for m in graded if m != FAILED])} |")
    lines.append("")
    whole = all(len(marks.get(way, ())) == len(items) for way in WAYS)
    ways = list(WAYS)
    for old, new in zip(ways, ways[1:]):
        if not whole:
            lines.append("没有问完，先补齐再下结论。")
            break
        better = sum(marks[new][k] and not marks[old][k] for k in marks[new])
        worse = sum(marks[old][k] and not marks[new][k] for k in marks[new])
        good = middle[old] - middle[new] >= FASTER and worse - better <= WORSE
        lines.append(f"- “{new}”比“{old}”：快 {middle[old] - middle[new]:.1f} 秒，答对的多 {better} 题、少 {worse} 题。"
                     + ("**可以采用。**" if good else "**不采用。**"))
    lines += ["", f"事先定好的标准：中位数至少快 {FASTER} 秒，答对的题净少不超过 {WORSE} 题。看图没成功也算没答对。",
              "- 问数量的题，答案就写在发给模型的实测文字里。考的是助手会不会照实说，不是模型能不能从图里数出来。",
              f"- 判分看回答里最先说到的数量或颜色。下面逐题列出，供人核对：{RIGHT} 答对，{WRONG} 答错，{UNSAID} 没说出答案，{FAILED} 看图没成功。", ""]
    for item in items:
        lines += [f"**{item['image']}** {item['question']} 应为 {'或'.join(item['answer']) if isinstance(item['answer'], list) else item['answer']}", ""]
        for way, answers in by_way.items():
            r = answers.get((item["image"], item["question"]))
            if r:
                lines.append(f"- {mark(item, r)} {way} {r['seconds']:.1f} 秒：{' '.join(r['reply'].split())}")
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="ask the real models (needs keys, may cost money)")
    parser.add_argument("--replies", type=Path, help="grade the replies.jsonl of an earlier run, no calls")
    parser.add_argument("--out", type=Path, help="report folder (default: tools/logs/speed-<time>)")
    args = parser.parse_args(argv)
    if args.live and args.replies:
        parser.error("--live and --replies exclude each other")
    found, gone = load(sight.SCENES)
    if not found:
        print(f"没有考题：需要 {sight.SCENES / 'speed.json'} 和里面写到的图片。")
        return 1
    pictures = len({item["image"] for item, *_ in found})
    print(f"{pictures} 张图，{len(found)} 个问题，三种做法各问一遍。" + (f"另有 {gone} 题的图片找不到，跳过。" if gone else ""))
    out = args.out or sight.LOGS / time.strftime("speed-%Y%m%d-%H%M%S")
    if args.live:
        chain = chain_from_env()
        if not (chain.providers and any(p.name == "qwen" for p in chain.providers)):
            from agent.windows import credentials
            chain = credentials()
        qwen = next((p for p in chain.providers if p.name == "qwen"), None)
        if not qwen:
            print("看图需要千问密钥，未提问。")
            return 1
        eyes = vision_model(qwen.base_url, qwen.api_key)
        print(f"将把 {pictures} 张游戏画面和当时测到的车辆、行人发给阿里云百炼（{eyes.model}），看图约 {len(found) * len(WAYS)} 次；"
              f"导航模型 {chain.providers[0].name} 约 {len(found) * 5} 次。可能计费。")
        if input("输入 YES 开始，回车取消 > ").strip() != "YES":
            print("已取消，没有发送图片。")
            return 1
        out.mkdir(parents=True, exist_ok=True)
        args.replies = out / "replies.jsonl"
        with args.replies.open("w", encoding="utf-8") as file:
            ask_all(found, chain, eyes, file)
    if not args.replies:
        return 0
    records = list(sight.samples(args.replies))
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(report(found, records), encoding="utf-8")
    print("\n".join(report(found, records).splitlines()[2:14]) + f"\n报告：{out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
