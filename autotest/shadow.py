"""What the vision model said while the car stood, beside what then happened. Nothing is sent anywhere.

It began as a shadow run: the answers were only written down. Since 31 December 2026 they can also get the car free.

    python -m autotest.shadow                       # every drive with such looks
    python -m autotest.shadow --drive 20261230      # only drives that start like this

agent/standing.py asks and writes the answers into the session log. Here they are graded. At a red light or in a queue
the plugin itself gives the right answer: nothing fixed in the way. The other stops are judged by eye, in
tools/scenes/causes.json, as for the patrol report.
"""
import argparse
import json
import math
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from agent.gazetteer import Gazetteer
from agent.spatial import close_ahead
from agent.standing import CAUSES, FIXED, HERE_M, UNKNOWN
from autotest import patrol, sight
from autotest.patrol import _table, _text
from autotest.why import FALSE_ALARM, RECOGNISED

# Fixed before the first run: with fewer pictures the two rates say nothing yet.
ENOUGH_FIXED, ENOUGH_FREE = 10, 60
DID = {"reverse": "倒车换路", "line": "没倒车，换路", "stuck": "这里试过两次，算卡住"}


@dataclass
class Look:
    stop: patrol.Stall      # from stopping until the car got away, with the picture and what was seen on it by eye
    reason: str             # why the plugin thinks it stands: light, queue or unknown
    t: float                # when the answer came
    cause: str = None       # the answer, a key of CAUSES; None if there was none
    see: str = ""
    seconds: float = 0
    trouble: str = ""       # why there was no answer
    in_time: bool = True    # the car was still there when the answer came
    did: str = None         # what the game did because of it, or why nothing; None if it was not asked to

    @property
    def known(self):
        return self.reason != UNKNOWN

    @property
    def said_fixed(self):
        return self.cause in FIXED

    @property
    def fixed(self):
        """Whether something fixed was in the way, None as long as nobody can tell."""
        if self.known:
            return False
        return None if self.stop.cause in (None, "unclear") else self.stop.cause in patrol.UNLISTED

    @property
    def longer(self):
        """Seconds the car went on standing after the answer."""
        return max(0, self.stop.end - self.t)


def looks(drive, folder):
    """The looks of one drive, each with the stop it belongs to."""
    file = folder / patrol.ANSWERS
    by_eye = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    samples = {s["image"]: s for s in sight.samples(folder / drive.name / "samples.jsonl")}
    found = []
    for t, note in drive.notes:
        if note.get("type") != "standing":
            continue
        asked = t - (note.get("seconds") or 0)
        stop = _stop(drive, asked)
        if not stop:
            continue
        name = note.get("image")
        if name and (folder / drive.name / name).exists():
            stop.picture = f"{drive.name}/{name}"
            stop.facts = close_ahead(samples[name]["spatial"]) if name in samples else ""
            stop.cause, stop.note = by_eye.get(stop.picture, (None, ""))
        found.append(Look(stop, note["reason"], t, note.get("cause"), note.get("see", ""), note.get("seconds", 0),
                          note.get("skipped") or note.get("error") or "", note.get("still_there", True), note.get("did")))
    return found


def _stop(drive, t):
    """The stop during which this happened, or None if the car was not being driven."""
    before = [i for i, (when, _) in enumerate(drive.states) if when <= t]
    if not before or not patrol._driving(drive.states[before[-1]][1]):
        return None
    middle = before[-1]
    at = patrol._xy(drive.states[middle][1])

    def last(step):
        i = middle
        while (0 <= i + step < len(drive.states) and patrol._driving(drive.states[i + step][1])
               and abs(drive.states[i + step][0] - drive.states[i][0]) <= patrol.GAP_S
               and math.dist(patrol._xy(drive.states[i + step][1]), at) <= HERE_M):
            i += step
        return drive.states[i][0]
    start, end = last(-1), last(1)
    state = drive.states[middle][1]
    goal = patrol._goal(state)
    return patrol.Stall(drive.name, start, end, at, goal.get("name") or "", goal.get("dist_m") or 0, state.get("drive_style") or "",
                        events=[e for when, e in drive.events if start <= when <= end + 3])


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def verdict(answered):
    """([(title, marks, limit, whether at least, how many are needed)], sentence)"""
    rows = (("前面真有固定的东西挡着，认出来了", [k.said_fixed for k in answered if k.fixed], RECOGNISED, True, ENOUGH_FIXED),
            ("其实等着就行，却说被挡住（误报）", [k.said_fixed for k in answered if k.fixed is False], FALSE_ALARM, False, ENOUGH_FREE))
    failed = [title for title, marks, limit, at_least, _ in rows if marks and
              sight._verdict(sum(marks) / len(marks), limit, at_least) != "合格"]
    missing = [f"{need - len(marks)} 张{'被挡住的' if at_least else '不用管的'}" for _, marks, _, at_least, need in rows if len(marks) < need]
    if missing:
        return rows, f"图还不够，再攒 {'、'.join(missing)}才下结论。" + ("目前有不过线的项。" if failed else "")
    return rows, "有不过线的项，不能让看图决定倒车。" if failed else "两项都过线，可以考虑让看图决定等还是倒车。"


def summary(found):
    """The outcome in a few sentences, also printed in the terminal."""
    answered = [k for k in found if k.cause]
    if not found:
        return ["日志里没有停车看图的记录。启动助手时，在“停车时看图帮车脱困”那一问输入 YES。"]
    unknown = [k for k in answered if not k.known]
    lines = [f"停车时看了 {len(found)} 次，{len(answered)} 次有回答：{len(unknown)} 次插件不知道为什么停，{len(answered) - len(unknown)} 次是等灯或排队时的对照。",
             verdict(answered)[1]]
    blocked = [k for k in unknown if k.said_fixed]
    if blocked:
        right = [k for k in blocked if k.fixed and k.in_time]
        lines.append(f"插件不知道原因的停车里，模型有 {len(blocked)} 次说被挡住，看图核实 {sum(bool(k.fixed) for k in blocked)} 次是真的，"
                     f"{sum(k.fixed is False for k in blocked)} 次是误报。"
                     + (f"说对的那些，回答之后车又停了 {patrol._span(sum(k.longer for k in right))}，这是最多能省下的时间。" if right else ""))
    freed = Counter(k.did for k in found if k.did in DID)
    if freed:
        lines.append(f"看图之后让车脱困 {sum(freed.values())} 次：" + "，".join(f"{DID[how]} {n} 次" for how, n in freed.items()) + "。")
    unseen = sum(k.fixed is None and bool(k.stop.picture) and not k.stop.cause for k in unknown)
    if unseen:
        lines.append(f"还有 {unseen} 张没有看图核实，没有算进结果。")
    return lines


def _answer(look):
    if not look.cause:
        return f"没有回答（{look.trouble}）"
    return (f"{CAUSES[look.cause]}：{look.see}，{look.seconds:.1f} 秒" + ("" if look.in_time else "，这时车已经开走了")
            + (f"。{DID.get(look.did, f'插件没有照做（{look.did}）')}" if look.did else ""))


def report(found, folder, gaz):
    answered = [k for k in found if k.cause]
    unknown = [k for k in found if not k.known]
    control = [k for k in answered if k.known]
    seconds = [k.seconds for k in answered]
    tiles = ((len(answered), "有回答的停车"), (sum(not k.known for k in answered), "插件不知道原因"), (len(control), "等灯或排队的对照"),
             (f"{statistics.median(seconds):.1f} 秒" if seconds else "—", "回答用时中位数"), (len(found) - len(answered), "没看成"))
    page = [patrol.head("停车看图报告", f"{patrol._clock(found[0].t)} 到 {patrol._clock(found[-1].t)}"
                        + ("" if any(k.did for k in found) else "，只记录，没有让车做任何动作") if found else "")]
    page.append("<div class=tiles>" + "".join(f"<div class=tile><b>{a}</b><span>{b}</span></div>" for a, b in tiles) + "</div>")
    page += [f"<p>{_text(line)}</p>" for line in summary(found)]
    if answered:
        page += ["<h2>够不够格决定倒车</h2>", _table(("项目", "结果", "合格线", "至少要"), [
            (title, sight._rate(marks), f"{'至少' if at_least else '最多'} {limit:.0%}", f"{need} 张")
            for title, marks, limit, at_least, need in verdict(answered)[0]])]
    shown = [k for k in unknown if k.stop.picture]
    if shown:
        page += ["<h2>插件不知道原因的停车</h2><p class=soft>“千问”是当时的回答，“看图”是 Claude 事后看图核实的原因。</p><div class=finds>",
                 *(patrol._finding(n, k.stop, folder, gaz, (("千问", _text(_answer(k))),)) for n, k in enumerate(shown, 1)), "</div>"]
    if control:
        said = Counter((k.reason, k.cause) for k in control)
        page += ["<h2>对照：等灯或排队时</h2>", _table(("插件知道", *CAUSES.values()), [
            ({"light": "在等红灯", "queue": "在排队"}[reason], *(said[reason, cause] or "" for cause in CAUSES)) for reason in ("light", "queue")],
            range(1, len(CAUSES) + 1))]
        wrong = [k for k in control if k.said_fixed and k.stop.picture]
        if wrong:
            page += ["<h2>对照里的误报</h2><div class=finds>", *(patrol._finding(n, k.stop, folder, gaz, (
                ("千问", _text(_answer(k))), ("插件知道", {"light": "在等红灯", "queue": "在排队"}[k.reason])))
                for n, k in enumerate(wrong, len(shown) + 1)), "</div>"]
    trouble = Counter(k.trouble for k in found if not k.cause)
    if trouble:
        page += ["<h2>没看成的</h2>", _table(("原因", "次数"), [(_text(what), count) for what, count in trouble.most_common()], (1,))]
    page.append("<h2>怎么算的</h2><p>车停住 8 秒看一次，同一次停车不重复看。插件知道在等灯或排队时，最多每两分钟看一次，正确答案就是“不用倒车”。"
                "其他停车由 Claude 事后看图核实，没核实的不算。“结果”只说停住之后发生了什么，不能证明是哪个动作起了作用。</p></main></html>")
    return "".join(page)


def main(argv=None):
    parser = argparse.ArgumentParser(description="对照停车时看图的回答和后来发生的事，不联网。")
    parser.add_argument("--drive", default="", help="只看名字这样开头的驾驶，例如 20261230")
    parser.add_argument("--logs", type=Path, default=patrol.LOGS)
    parser.add_argument("--scenes", type=Path, default=sight.SCENES)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    found = [look for path in sorted(args.logs.glob(f"agent-{args.drive}*.jsonl")) for look in looks(patrol.read_drive(path), args.scenes)]
    print("\n".join(summary(found)))
    if not found:
        return 1
    out = args.out or args.logs / time.strftime("shadow-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(report(found, args.scenes, Gazetteer()), encoding="utf-8")
    unseen = [k.stop.picture for k in found if not k.known and k.cause and k.stop.picture and not k.stop.cause]
    if unseen:
        print(f"还没核实的图，写进 {args.scenes / patrol.ANSWERS}：{'、'.join(unseen)}")
    print(f"报告：{out / 'report.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
