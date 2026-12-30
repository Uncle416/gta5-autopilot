"""What went wrong on the drives so far, from the session logs and the saved pictures. Nothing is sent anywhere.

    python -m autotest.patrol                       # every drive
    python -m autotest.patrol --drive 20261226      # only drives that start like this

Finds the places where the car stood without a red light or a queue, where it drove in circles, and where it crawled for
minutes. A stop comes with the time, the place, the picture of that moment and what the plugin did about it.

The game names cars and people near the car, but no gates, walls or trees. What a picture shows is therefore read by eye
and kept in tools/scenes/causes.json: {"drive/0001.jpg": ["barrier", "a word on it"], ...}, see CAUSES.
"""
import argparse
import base64
import html
import json
import math
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from agent.gazetteer import Gazetteer
from agent.roam import RoadMap
from agent.spatial import _relative, _same_level, people
from autotest import sight

LOGS = Path(__file__).resolve().parent.parent / "tools" / "logs"
ANSWERS = "causes.json"     # in sight.SCENES
STILL_S = 15                # standing this long without a reason is a finding
HERE_M = 10                 # jolting to and fro inside this circle is still standing
SAME_M, SAME_S = 50, 90     # two stops this close belong to one finding
GAP_S = 5                   # no heartbeat for longer: the game was paused or left
ROUNDS = 3                  # passing one spot this often in one direction, on one leg, is driving in circles
SPOT_M, ROUND_M, ROUND_S = 40, 250, 1200
SLOW_MPS, CRAWL_S = 6, 60   # below this speed for this long, without a light or a queue, is crawling
AGAIN_M = 60                # findings this close are the same place

CAUSES = {"barrier": "关着的门或栏杆", "obstacle": "顶住墙、护栏、柱子或树", "car": "被别的车或人挡住", "queue": "跟在车流后面",
          "light": "在等红灯", "unclear": "看不出来"}
NORMAL = ("queue", "light")     # not a fault, only not recognised by the plugin
UNLISTED = ("barrier", "obstacle")      # the game data does not contain these
UNSOLVED = ("skipped", "user")


@dataclass
class Drive:
    name: str
    states: list            # (time, heartbeat)
    events: list            # (time, event of the game)


@dataclass
class Stall:
    drive: str
    start: float
    end: float
    at: tuple               # x, y
    goal: str
    goal_m: float
    style: str
    waited: Counter = field(default_factory=Counter)    # seconds without moving: odd, light, queue
    events: list = field(default_factory=list)
    picture: str = None     # drive/file
    facts: str = ""         # what the game measured when the picture was taken
    cause: str = None       # a key of CAUSES, or None if nobody has looked
    note: str = ""

    @property
    def seconds(self):
        """From stopping to getting away, jolting to and fro included, without the ordinary waiting."""
        return self.end - self.start - self.waited["light"] - self.waited["queue"]


@dataclass
class Loop:
    drive: str
    start: float
    end: float
    at: tuple
    goal: str
    rounds: int
    metres: float
    skipped: bool


@dataclass
class Crawl:
    drive: str
    start: float
    end: float
    at: tuple               # where it began
    goal: str
    metres: float = 0


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def read_drive(path):
    states, events = [], []
    with open(path, encoding="utf-8") as lines:
        for line in lines:
            try:
                record = json.loads(line)
                message = json.loads(record["line"]) if record["dir"] == "recv" else None
            except (ValueError, KeyError, TypeError):
                continue                # half a line, written when the program was closed
            kind = message.get("type") if isinstance(message, dict) else None
            if kind == "state":
                states.append((record["t"], message))
            elif kind == "event":
                events.append((record["t"], message))
    return Drive(path.stem.removeprefix("agent-"), states, events)


def tells_waiting(drive):
    """Early plugins did not say whether the car waits at a light or in a queue. Their stops cannot be judged."""
    return bool(drive.states) and all(key in drive.states[0][1] for key in ("at_light", "queuing"))


def _driving(state):
    return bool(state.get("nav") == "driving" and state.get("autopilot") and state.get("in_vehicle")
                and not state.get("blocked") and state.get("pos"))


def _xy(state):
    return state["pos"]["x"], state["pos"]["y"]


def _goal(state):
    return state.get("current") or {}


def distance(drive):
    """(seconds, metres) the autopilot has driven"""
    seconds = metres = 0
    for (t0, a), (t1, b) in zip(drive.states, drive.states[1:]):
        if _driving(a) and _driving(b) and t1 - t0 <= GAP_S:
            step = math.dist(_xy(a), _xy(b))
            seconds += t1 - t0
            metres += step if step < 120 * (t1 - t0) else 0     # else put somewhere else by the plugin
    return seconds, metres


# --------------------------------------------------------------------------
# Findings
# --------------------------------------------------------------------------

def stalls(drive):
    stops, here = [], None
    for t, state in drive.states:
        driving = _driving(state)
        if here and (not driving or t - here.end > GAP_S or math.dist(_xy(state), here.at) > HERE_M):
            stops.append(here)
            here = None
        still = driving and state["speed_mps"] < 1
        if here is None and still:
            goal = _goal(state)
            here = Stall(drive.name, t, t, _xy(state), goal.get("name") or "", goal.get("dist_m") or 0,
                         state.get("drive_style") or "")
        if still:
            reason = "light" if state.get("at_light") else "queue" if state.get("queuing") else "odd"
            here.waited[reason] += min(t - here.end, 2)
        if here:
            here.end = t
    if here:
        stops.append(here)

    found = []
    for stop in (s for s in stops if s.waited["odd"] >= STILL_S):
        last = found[-1] if found else None
        if (last and stop.start - last.end <= SAME_S and math.dist(stop.at, last.at) <= SAME_M
                and not any(last.end <= t <= stop.start and e["event"] == "arrived" for t, e in drive.events)):
            last.waited += stop.waited
            last.end = stop.end
        else:
            found.append(stop)
    for stop in found:
        stop.events = [e for t, e in drive.events if stop.start <= t <= stop.end + 3]
    return [s for s in found if _is_a_finding(s)]


def _is_a_finding(stop):
    names = {e["event"] for e in stop.events}
    if "stuck" in names:
        return True
    if "arrived" in names and stop.waited["odd"] < 2 * STILL_S:
        return False            # near enough to the goal: the plugin waits 18 s before it says so
    return stop.waited["odd"] >= stop.waited["light"]


def ending(stop):
    """(key, words) for how it went on. What came last is not proven to have helped."""
    names = {e["event"] for e in stop.events}
    actions = {e.get("action") for e in stop.events}
    if "skipped" in names:
        return "skipped", "放弃这一站" + ("，插件把车挪回路上" if "rescued" in names else "")
    if names & {"paused", "cancelled"}:
        return "user", "你手动接管或改了行程"
    if "arrived" in names:
        return "arrived", "就近算作到站"
    if "stuck" in names:
        return "retry", "判定卡住，重试之后开走"
    if "gate" in actions:
        return "gate", "慢慢穿过栏杆之后开走"
    if "reverse" in actions:
        return "reverse", "倒车之后开走"
    if "replan" in actions or any(e.get("reason") == "standing" for e in stop.events):
        return "order", "重新下达指令之后开走"
    return "alone", "没有干预，自己开走"


def loops(drive):
    """Legs on which the car came past one spot again and again."""
    found, leg = [], None

    def close():
        if best and best[0] >= ROUNDS:
            rounds, at, start, end, metres = best
            found.append(Loop(drive.name, start, end, at, name, rounds, metres, any(
                e["event"] == "skipped" and t > start and (e.get("mission_id"), e["stop"]["name"]) == leg
                for t, e in drive.events)))

    best = name = before = None
    for t, state in drive.states:
        if not _driving(state):
            before = None
            continue
        here, goal = _xy(state), _goal(state).get("name")
        if (state.get("mission_id"), goal) != leg:
            close()
            leg, name, passed = (state.get("mission_id"), goal), goal or "", defaultdict(list)
            driven, best, before = 0, None, None
        step = math.dist(here, before) if before else 0
        if step > 200:
            passed.clear()          # put somewhere else
            step = 0
        driven += step
        if step > 3:
            heading = round(math.degrees(math.atan2(here[1] - before[1], here[0] - before[0])) / 90) % 4
            times = passed[(*(round(c / SPOT_M) for c in here), heading)]
            if not times or driven - times[-1][1] > ROUND_M:
                times.append((t, driven))
            times[:] = [p for p in times if t - p[0] < ROUND_S]
            if best is None or len(times) > best[0]:
                best = len(times), here, times[0][0], t, driven - times[0][1]
        before = here
    close()
    return found


def measured(sample):
    """What the game lists right in front of the car and beside it."""
    data = sample["spatial"]
    ego, near = data["ego"], []
    for what, items in (("车", data["vehicles"]), ("人", people(data))):
        for item in items:
            ahead, right, _ = _relative(ego, item)
            if not _same_level(ego, item):
                continue
            if 2 < ahead <= 12 and abs(right) <= 2:
                near.append((ahead, f"正前方 {ahead:.0f} 米有{what}"))
            elif what == "车" and abs(ahead) <= 5 and abs(right) <= 3.5:
                near.append((abs(right) + 100, f"{'右' if right > 0 else '左'}侧 {abs(right):.0f} 米有车"))
    words = list(dict.fromkeys(text for _, text in sorted(near)[:3]))
    return "，".join(words) or "正前方 12 米内没有车和人"


def crawls(drive):
    """Stretches on which the car never stood and never went faster than SLOW_MPS.

    Not a second of break is allowed: with ten, the time on the first 18 drives grew from 20 to 56 minutes, with thirty
    to six hours, because ordinary stop and go in the city got in.
    """
    found, here, before = [], None, None
    for t, state in drive.states:
        slow = _driving(state) and 1 <= state["speed_mps"] < SLOW_MPS and not state.get("at_light") and not state.get("queuing")
        if here and (not slow or t - here.end > GAP_S):
            found.append(here)
            here = None
        if slow:
            if here:
                here.metres += math.dist(_xy(state), before)
                here.end = t
            else:
                here = Crawl(drive.name, t, t, _xy(state), _goal(state).get("name") or "")
            before = _xy(state)
    return [c for c in [*found, here] if c and c.end - c.start >= CRAWL_S]


def add_pictures(stops, folder):
    """Gives each stop the last picture taken while the car stood, looking ahead if there is one."""
    causes = folder / ANSWERS
    causes = json.loads(causes.read_text(encoding="utf-8")) if causes.exists() else {}
    samples = {}
    for stop in stops:
        listing = folder / stop.drive / "samples.jsonl"
        if stop.drive not in samples:
            samples[stop.drive] = [(datetime.strptime(s["time"], "%Y-%m-%dT%H:%M:%S%z").timestamp(), s)
                                   for s in sight.samples(listing)]
        # Giving up ends with the car being put on another road, and that picture must not get in.
        taken = [s for t, s in samples[stop.drive] if stop.start + 3 <= t <= stop.end - 1
                 and math.dist(_xy(s["spatial"]["ego"]), stop.at) <= SAME_M and (folder / stop.drive / s["image"]).exists()]
        if not taken:
            continue
        sample = max(enumerate(taken), key=lambda s: (_looks_ahead(s[1]), s[0]))[1]
        stop.picture = f"{stop.drive}/{sample['image']}"
        stop.facts = measured(sample)
        stop.cause, stop.note = causes.get(stop.picture, (None, ""))


def _looks_ahead(sample):
    """The game swings the camera round when the car stands for long."""
    forward = sample["spatial"]["ego"]["forward"]
    return sum(a * forward[k] for a, k in zip(sight._forward(sample["spatial"]["camera"]), "xy")) > .9


def repeated(findings):
    """Groups of findings at one place, from different times."""
    groups = []
    for finding in findings:
        group = next((g for g in groups if math.dist(g[0].at, finding.at) <= AGAIN_M), None)
        group.append(finding) if group else groups.append([finding])
    return [g for g in groups if len(g) > 1]


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

STYLE = """
:root{color-scheme:light;--page:#f6f6f4;--card:#fff;--ink:#191919;--soft:#666;--line:#e2e2de;--road:#c9c9c4;--done:#257de0;--open:#f47230}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--page:#111;--card:#191919;--ink:#efefef;--soft:#9c9c9c;--line:#333;--road:#4a4a4a;--done:#338ced;--open:#e76624}}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:16px/1.65 "Microsoft YaHei UI","PingFang SC",system-ui,sans-serif}
main{max-width:1080px;margin:0 auto;padding:40px 20px 80px}h1{font-size:30px;line-height:1.3;margin:0 0 4px}h2{font-size:21px;margin:48px 0 12px}
p{margin:0 0 12px;max-width:46em}.soft{color:var(--soft)}a{color:inherit}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:24px 0}.tile,.find,.map{background:var(--card);border:1px solid var(--line);border-radius:10px}
.tile{padding:14px 16px}.tile b{display:block;font-size:28px;line-height:1.25;font-weight:600}.tile span{font-size:14px;color:var(--soft)}
.map{padding:12px;display:flex;flex-wrap:wrap;gap:20px;align-items:flex-start}.map svg{width:100%;max-width:560px;height:auto}.map ul{list-style:none;margin:8px 0;padding:0}.side{flex:1 1 220px;font-size:14px}
.map li{margin:6px 0}.map ol{margin:4px 0 0;padding-left:1.6em}.dot{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:8px;vertical-align:-1px}
.finds{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,480px),1fr));gap:16px}.find{overflow:hidden;scroll-margin-top:16px}.find img{display:block;width:100%;aspect-ratio:16/9;object-fit:cover;object-position:bottom}
.find div{padding:14px 16px}.find h3{font-size:17px;margin:0 0 6px}.find dl{display:grid;grid-template-columns:5.5em 1fr;gap:2px 10px;margin:0;font-size:14px}.find dt{color:var(--soft)}.find dd{margin:0}
.scroll{overflow-x:auto}table{border-collapse:collapse;font-size:14px;min-width:100%;background:var(--card)}th,td{text-align:left;padding:8px 12px;border-bottom:1px solid var(--line);white-space:nowrap}th{color:var(--soft);font-weight:500}.n{text-align:right;font-variant-numeric:tabular-nums}
text{fill:var(--ink);font-size:13px;font-weight:600;paint-order:stroke;stroke:var(--card);stroke-width:3px}svg a:hover circle{fill-opacity:.75}
"""


def _text(value):
    return html.escape(str(value))


def _clock(t):
    return time.strftime("%m-%d %H:%M", time.localtime(t))


def _span(seconds):
    return f"{seconds:.0f} 秒" if seconds < 90 else f"{seconds / 60:.1f} 分钟"


def _where(at, gaz):
    place = min(gaz.places.values(), key=lambda p: math.dist((p["x"], p["y"]), at))
    metres = math.dist((place["x"], place["y"]), at)
    return f"{place['name']}旁" if metres < 60 else f"离{place['name']} {metres:.0f} 米" if metres < 1000 else f"离{place['name']} {metres / 1000:.1f} 公里"


def _table(head, rows, numbers=()):
    cells = "".join("<tr>" + "".join(f"<td{' class=n' if i in numbers else ''}>{cell}</td>" for i, cell in enumerate(row)) + "</tr>"
                    for row in rows)
    names = "".join(f"<th{' class=n' if i in numbers else ''}>{name}</th>" for i, name in enumerate(head))
    return f"<div class=scroll><table><tr>{names}</tr>{cells}</table></div>"


def _map(drives, stops, circles, gaz):
    roads = RoadMap()
    for drive in drives:
        for _, state in drive.states:
            if state.get("pos"):
                roads.learn(state)
    points = [p[:2] for p in roads.driven.values()] + [f.at for f in (*stops, *circles)]
    if not points:
        return ""
    west, south = (min(p[i] for p in points) - 300 for i in (0, 1))
    east, north = (max(p[i] for p in points) + 300 for i in (0, 1))
    scale = 560 / (east - west)

    def spot(at):
        return f"{(at[0] - west) * scale:.1f}", f"{(north - at[1]) * scale:.1f}"

    parts = [f'<svg viewBox="0 0 560 {(north - south) * scale:.0f}" role="img" aria-label="跑过的路和出问题的地方">']
    parts += ['<circle cx="{}" cy="{}" r="1.8" fill="var(--road)"/>'.format(*spot(p)) for p in roads.driven.values()]
    for number, stop in reversed([*enumerate(stops, 1)]):       # the longest on top
        x, y = spot(stop.at)
        color = "open" if ending(stop)[0] in UNSOLVED else "done"
        parts.append(f'<a href="#f{number}"><circle cx="{x}" cy="{y}" r="{4 + min(stop.seconds, 180) ** .5 * .55:.1f}" fill="var(--{color})" '
                     f'stroke="var(--card)" stroke-width="2"/><circle cx="{x}" cy="{y}" r="13" fill="transparent"/>'
                     f"<title>{number}. {_text(_clock(stop.start))} 停了 {_span(stop.seconds)}，{_text(ending(stop)[1])}</title></a>")
    longest, labels = stops[:8], []         # labels: [place, numbers]; one label for stops at the same place
    for number, stop in enumerate(longest, 1):
        label = next((k for k in labels if math.dist(k[0], stop.at) * scale < 14), None)
        label[1].append(str(number)) if label else labels.append([stop.at, [str(number)]])
    for at, numbers in labels:
        x, y = map(float, spot(at))
        side = 'end" x="%.1f' % (x - 12) if x > 510 else 'start" x="%.1f' % (x + 12)
        parts.append(f'<text text-anchor="{side}" y="{y + 4:.1f}">{"、".join(numbers)}</text>')
    for number, circle in enumerate(circles, 1):
        x, y = spot(circle.at)
        parts.append(f'<circle cx="{x}" cy="{y}" r="13" fill="none" stroke="var(--ink)" stroke-width="2" stroke-dasharray="4 3">'
                     f"<title>兜圈：{_text(circle.goal)}，{circle.rounds} 次经过同一处</title></circle>")
    legend = ("<div class=side><ul><li><span class=dot style='background:var(--done)'></span>停住后又开走了</li>"
              "<li><span class=dot style='background:var(--open)'></span>放弃了这一站，或由你接管</li>"
              "<li><span class=dot style='border:2px dashed var(--ink)'></span>在兜圈</li>"
              "<li><span class=dot style='background:var(--road)'></span>开过的路</li>"
              "<li class=soft>圆越大，停得越久。点圆可跳到那一条。</li></ul>")
    if longest:
        legend += f"<b>停得最久的 {len(longest)} 次</b><ol>" + "".join(
            f"<li><a href='#f{n}'>{_text(_where(s.at, gaz))}</a>，{_span(s.seconds)}"
            f"{'，' + _text(CAUSES[s.cause]) if s.cause else ''}</li>" for n, s in enumerate(longest, 1)) + "</ol>"
    return f"<div class=map>{''.join(parts)}</svg>{legend}</div></div>"


def _finding(number, stop, folder, gaz):
    picture = base64.b64encode((folder / stop.picture).read_bytes()).decode("ascii")
    steps = Counter({"replan": "重新规划", "reverse": "倒车", "gate": "穿栏杆"}.get(e.get("action")) or
                    {"stuck": "判定卡住"}.get(e["event"]) or ("重发指令" if e.get("reason") == "standing" else None)
                    for e in stop.events)
    done = "，".join(f"{name} {count} 次" for name, count in steps.items() if name) or "没有动作"
    seen = _text(CAUSES[stop.cause] + (f"：{stop.note}" if stop.note else "")) if stop.cause else "还没看"
    rows = (("地点", f"{_text(_where(stop.at, gaz))}（{stop.at[0]:.0f}, {stop.at[1]:.0f}）"),
            ("要去", f"{_text(stop.goal)}，还有 {stop.goal_m:.0f} 米"), ("实测", _text(stop.facts)), ("看图", seen),
            ("插件", _text(done)), ("结果", _text(ending(stop)[1])))
    return (f"<article class=find id=f{number}><img src='data:image/jpeg;base64,{picture}' alt='{number} 号停车时的画面' loading=lazy>"
            f"<div><h3>{number}. {_clock(stop.start)}，停了 {_span(stop.seconds)}</h3>"
            f"<dl>{''.join(f'<dt>{a}</dt><dd>{b}</dd>' for a, b in rows)}</dl></div></article>")


def summary(stops, circles, slow, seconds, metres):
    """The findings in a few sentences, also printed in the terminal."""
    if not seconds:
        return ["没有可用的驾驶记录。"]
    lost, shown = sum(s.seconds for s in stops), [s for s in stops if s.picture]
    lines = [f"自动驾驶 {seconds / 3600:.1f} 小时、{metres / 1000:.0f} 公里，不等灯也不排队却停住 {len(stops)} 次，共 {lost / 60:.0f} 分钟，"
             f"占驾驶时间的 {lost / seconds:.1%}。"]
    long = [s for s in stops if s.seconds >= 60]
    if long:
        unsolved = sum(ending(s)[0] in UNSOLVED for s in long)
        lines.append(f"停得最久的 {len(long)} 次都超过一分钟，占了停掉时间的 {sum(s.seconds for s in long) / lost:.0%}。"
                     f"{sum(s.goal_m < 500 for s in long)} 次离目的地不到 500 米，{unsolved} 次最后放弃了那一站或由你接管。")
    judged = [s for s in shown if s.cause]
    if judged:
        unlisted, normal = (sum(s.cause in kind for s in judged) for kind in (UNLISTED, NORMAL))
        among = sum(s.cause in UNLISTED for s in long)
        lines.append(f"看过图的有 {len(judged)} 次，{sum(s.cause != 'unclear' for s in judged)} 次看得出原因。{unlisted} 次是被门、栏杆、护栏、墙或树挡住"
                     + (f"（最久的 {len(long)} 次里占 {among} 次）" if among else "")
                     + f"，插件现在给不出这些东西，只有画面能看到；{normal} 次其实是正常等灯或排队，插件没认出来。")
    if circles:
        lines.append(f"兜圈 {len(circles)} 次，最长一次绕了 {max(c.metres for c in circles) / 1000:.1f} 公里。")
    if slow:
        lines.append(f"另有 {len(slow)} 段路一直在慢慢开（时速 {3.6 * SLOW_MPS:.0f} 公里以下，不等灯也不排队，每段连续 {CRAWL_S} 秒以上），"
                     f"共 {sum(c.end - c.start for c in slow) / 60:.0f} 分钟，没有算进停车时间。中间快过一秒就算断开，所以这是下限。")
    return lines


def report(drives, left_out, stops, circles, slow, folder, gaz):
    totals = {d.name: distance(d) for d in drives}
    seconds, metres = (sum(t[i] for t in totals.values()) for i in (0, 1))
    counts = Counter(e["event"] for d in drives for _, e in d.events)
    near = [(d.name, t, e) for d in drives for t, e in d.events if e["event"] == "arrived" and e.get("near")]
    shown = [(n, s) for n, s in enumerate(stops, 1) if s.picture]
    rest = [(n, s) for n, s in enumerate(stops, 1) if not s.picture]
    lost = sum(s.seconds for s in stops)
    tiles = ((f"{seconds / 3600:.1f} 小时", "自动驾驶"), (f"{metres / 1000:.0f} 公里", "里程"), (f"{counts['arrived']} 站", "到达"),
             (f"{counts['skipped']} 站", "放弃"), (f"{len(stops)} 次", "异常停车"),
             (f"{lost / 60:.0f} 分钟", f"停掉了（{lost / max(seconds, 1):.1%}）"))
    page = ["<!DOCTYPE html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>GTA5 自动驾驶巡检报告</title><style>{STYLE}</style><main><h1>GTA5 自动驾驶巡检报告</h1>"
            f"<p class=soft>{_clock(drives[0].states[0][0])} 到 {_clock(drives[-1].states[-1][0])} 的驾驶日志和存图</p>" if drives else
            f"<!DOCTYPE html><meta charset=utf-8><title>GTA5 自动驾驶巡检报告</title><style>{STYLE}</style><main><h1>GTA5 自动驾驶巡检报告</h1>"]
    page.append("<div class=tiles>" + "".join(f"<div class=tile><b>{a}</b><span>{b}</span></div>" for a, b in tiles) + "</div>")
    page += [f"<p>{_text(line)}</p>" for line in summary(stops, circles, slow, seconds, metres)[1:]]
    page += ["<h2>出问题的地方</h2>", _map(drives, stops, circles, gaz)]

    judged = {key: [s for _, s in shown if s.cause == key] for key in CAUSES}
    if any(judged.values()):
        rows = [(_text(CAUSES[key]), len(group), _span(sum(s.seconds for s in group)), sum(ending(s)[0] in UNSOLVED for s in group),
                 "正常等待，插件没认出来" if key in NORMAL else "插件给不出，只有画面能看到" if key in UNLISTED else "")
                for key, group in judged.items() if group]
        page += ["<h2>看图得出的原因</h2>", _table(("原因", "次数", "共停了", "放弃或接管", "说明"), rows, (1, 2, 3)),
                 "<p class=soft>原因是 Claude 逐张看图判断的，不是千问的回答。</p>"]
    if shown:
        page += ["<h2>异常停车：有图的</h2><p class=soft>按停住的时间从长到短编号。</p>",
                 f"<div class=finds>{''.join(_finding(n, s, folder, gaz) for n, s in shown)}</div>"]
    if rest:
        page += ["<h2>异常停车：没有图的</h2>", _table(("编号", "时间", "停了", "地点", "坐标", "要去", "结果"), [
            (f"<span id=f{n}>{n}</span>", _clock(s.start), _span(s.seconds), _text(_where(s.at, gaz)), f"{s.at[0]:.0f}, {s.at[1]:.0f}",
             _text(s.goal), _text(ending(s)[1])) for n, s in rest], (0,))]
    if circles:
        page += ["<h2>兜圈</h2>", _table(("时间", "要去", "地点", "经过同一处", "绕了", "结果"), [
            (_clock(c.start), _text(c.goal), _text(_where(c.at, gaz)), f"{c.rounds} 次", f"{c.metres / 1000:.1f} 公里",
             "放弃了这一站" if c.skipped else "后来开出去了") for c in circles])]
    if slow:
        page += ["<h2>长时间慢慢开</h2>", _table(("时间", "开了", "走了", "从哪里开始", "要去"), [
            (_clock(c.start), _span(c.end - c.start), f"{c.metres:.0f} 米", _text(_where(c.at, gaz)), _text(c.goal))
            for c in sorted(slow, key=lambda c: c.start - c.end)], (1, 2))]
    groups = repeated(stops)
    if groups:
        numbers = {id(s): n for n, s in enumerate(stops, 1)}
        page += ["<h2>不止一次出问题的地方</h2>", _table(("地点", "坐标", "编号", "共停了"), [
            (_text(_where(g[0].at, gaz)), f"{g[0].at[0]:.0f}, {g[0].at[1]:.0f}",
             "、".join(f"<a href='#f{numbers[id(s)]}'>{numbers[id(s)]}</a>" for s in g), _span(sum(s.seconds for s in g))) for g in groups])]
    if near:
        page += ["<h2>开不到标记点上的站</h2><p class=soft>车停在附近就算到站，多半是标记点离可以开车的路太远。</p>",
                 _table(("时间", "目的地", "差多远"), [(_clock(t), _text(e["stop"]["name"]), f"{e['dist_m']:.0f} 米") for _, t, e in near], (2,))]
    page += ["<h2>每次驾驶</h2>", _table(("开始", "时长", "里程", "异常停车", "停了", "兜圈"), [
        (_clock(d.states[0][0]), f"{totals[d.name][0] / 60:.0f} 分钟", f"{totals[d.name][1] / 1000:.1f} 公里",
         sum(s.drive == d.name for s in stops), _span(sum(s.seconds for s in stops if s.drive == d.name)) if any(s.drive == d.name for s in stops) else "",
         sum(c.drive == d.name for c in circles) or "") for d in drives if totals[d.name][0] >= 60], (1, 2, 3, 4, 5))]
    page += ["<h2>怎么算的</h2>",
             f"<p>不在等灯、不在排队，却在 {HERE_M} 米内停够 {STILL_S} 秒，算一次异常停车；等灯比这更久的不算。时间从停住算到离开那里，来回挪车也算在内，等灯和排队的时间扣掉。"
             f"去同一站的路上，{ROUND_S // 60} 分钟内同方向经过同一处 {ROUNDS} 次以上，算兜圈。</p>",
             "<p>“实测”是拍图时插件从游戏读到的车和人，门、栏杆、墙和树不在里面。</p>",
             "<p>“结果”只说停住之后发生了什么，不能证明是那个动作起了作用。这些驾驶跨了多个插件版本，有些问题后来已经修过。"
             "撞车没有统计：游戏的司机本来就常急刹，只看车速分不出来。</p>"
             + (f"<p>最早的 {left_out} 次驾驶没有算进来，那时的插件还不记录是否在等灯或排队。</p>" if left_out else ""), "</main></html>"]
    return "".join(page)


def as_records(stops, circles, slow):
    """For programs: the same findings as plain data."""
    return {"stalls": [{"number": n, "drive": s.drive, "time": round(s.start), "seconds": round(s.seconds), "x": round(s.at[0], 1),
                        "y": round(s.at[1], 1), "goal": s.goal, "goal_m": round(s.goal_m), "drive_style": s.style, "ending": ending(s)[0],
                        "picture": s.picture, "measured": s.facts, "cause": s.cause, "note": s.note}
                       for n, s in enumerate(stops, 1)],
            "loops": [{"drive": c.drive, "time": round(c.start), "x": round(c.at[0], 1), "y": round(c.at[1], 1), "goal": c.goal,
                       "rounds": c.rounds, "metres": round(c.metres), "skipped": c.skipped} for c in circles],
            "crawls": [{"drive": c.drive, "time": round(c.start), "seconds": round(c.end - c.start), "x": round(c.at[0], 1),
                        "y": round(c.at[1], 1), "goal": c.goal, "metres": round(c.metres)} for c in slow]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="从驾驶日志和存图生成巡检报告，不联网。")
    parser.add_argument("--drive", default="", help="只看名字这样开头的驾驶，例如 20261226")
    parser.add_argument("--logs", type=Path, default=LOGS)
    parser.add_argument("--scenes", type=Path, default=sight.SCENES)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    everything = [d for d in map(read_drive, sorted(args.logs.glob(f"agent-{args.drive}*.jsonl"))) if any(_driving(s) for _, s in d.states)]
    drives = [d for d in everything if tells_waiting(d)]
    if not drives:
        print("没有可用的驾驶日志。")
        return 1
    stops = sorted((s for d in drives for s in stalls(d)), key=lambda s: -s.seconds)
    circles, slow = ([c for d in drives for c in find(d)] for find in (loops, crawls))
    add_pictures(stops, args.scenes)
    out = args.out or args.logs / time.strftime("patrol-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(report(drives, len(everything) - len(drives), stops, circles, slow, args.scenes, Gazetteer()), encoding="utf-8")
    (out / "findings.json").write_text(json.dumps(as_records(stops, circles, slow), ensure_ascii=False, indent=1), encoding="utf-8")
    totals = [distance(d) for d in drives]
    print("\n".join(summary(stops, circles, slow, *(sum(t[i] for t in totals) for i in (0, 1)))))
    unseen = [s.picture for s in stops if s.picture and not s.cause]
    if unseen:
        print(f"还没看图判断原因的有 {len(unseen)} 张，写进 {args.scenes / ANSWERS}：{'、'.join(unseen)}")
    print(f"报告：{out / 'report.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
