"""Makes up conversations to find weak spots, instead of replaying written ones.

    python -m autotest.explore                    # offline and free: a stand-in planner that makes typical mistakes
    python -m autotest.explore --live --count 40  # the real language model (needs a key, may cost money)
    python -m autotest.explore --seed 17          # show one conversation

A simulated passenger knows where it wants to go. It words the request at random, leaves things open, answers
questions in different ways, interrupts and changes its mind. The goal is known, so fixed rules can judge
conversations nobody wrote down. Every failure is cut down to a short example.
"""
import argparse
import itertools
import json
import random
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent.nlu import STYLES

from .world import SimGame

ROOT = Path(__file__).resolve().parents[1]
GAZ = Gazetteer()
USABLE = {pid for pid, p in GAZ.places.items() if p.get("verified") or p.get("approximate")}
MAX_TURNS = 16

AGREE = ["好", "行", "可以", "好的，出发", "没问题", "就这样吧", "嗯嗯", "走吧", "可以，按你说的来"]
STOP = ["停下", "停车！", "别开了", "都不去了", "先别走了，靠边停一下"]
INTERRUPTIONS = {"status": ["还有多远", "到哪了", "大概还要多久能到"],
                 "chat": ["你叫什么名字", "今天天气不错", "等等，让我想想"],
                 "style": ["开快点", "我赶时间，开快一点"]}
EVENTS = [(when, what) for when in ("clarify", "confirm") for what in (*INTERRUPTIONS, "change", "stop")]


# --------------------------------------------------------------------------
# What a passenger may ask for
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Item:
    kind: str
    phrase: str
    want: str = None                # place id, or None if it cannot be reached
    candidates: tuple = ()          # what the phrase could mean


def _catalogue():
    items = {k: [] for k in ("exact", "open", "default", "partial", "near", "closed", "closed_kind", "unknown")}
    for pid, place in GAZ.places.items():
        for name in GAZ.names_of(pid):
            if GAZ.find_in_text(name) == ([pid], []):
                items["exact" if pid in USABLE else "closed"].append(Item("exact" if pid in USABLE else "closed", name,
                                                                          pid if pid in USABLE else None, (pid,)))
    for group in GAZ.ambiguous:
        all_, usable = tuple(group["candidates"]), [c for c in group["candidates"] if c in USABLE]
        for term in group["terms"]:
            if not usable:
                items["closed_kind"].append(Item("closed_kind", term, None, all_))
            elif group.get("default") in USABLE:
                items["default"].append(Item("default", term, group["default"], all_))
            else:
                kind = "partial" if len(usable) < len(all_) else "open"
                items[kind] += [Item(kind, term, want, all_) for want in usable]
                for prefix in ("市中心", "城西", "最大的"):
                    if kind == "open" and not GAZ.find_in_text(prefix + term)[0]:
                        items["near"] += [Item("near", prefix + term, want, all_) for want in usable]
    items["unknown"] = [Item("unknown", p) for p in ("火星基地", "白金汉宫", "我表哥的店")]
    return items


ITEMS = _catalogue()


@dataclass(frozen=True)
class Scenario:
    seed: int
    items: tuple
    events: tuple = ()              # (phase, what), each happens once
    queue: tuple = ()               # stops of the trip that is already under way
    add: bool = False               # add to that trip instead of replacing it

    def features(self):
        found = {i.kind for i in self.items} | {f"{what}@{when}" for when, what in self.events}
        return found | {"add" if self.add else "new"} | ({"driving"} if self.queue else set())


def invent(seed):
    rng = random.Random(seed)
    first = rng.choice(["exact", "default", "open", "partial", "near"])     # at least one stop can be reached
    kinds = [first] + rng.choices(list(ITEMS), k=rng.choice([0, 1, 1, 2, 2, 3]))
    items, used = [], set()
    for kind in kinds:
        item = rng.choice([i for i in ITEMS[kind] if not used & {i.want, *i.candidates, i.phrase}] or [None])
        if item:
            items.append(item)
            used |= {item.want, *item.candidates, item.phrase} - {None}
    rng.shuffle(items)
    if len(items) > 1 and items[0].kind in ("exact", "default") and rng.random() < .2:
        items.append(items[0])      # round trip
    queue = tuple(rng.sample(sorted(USABLE - used), rng.choice([0, 0, 1, 2])))
    return Scenario(seed, tuple(items), tuple(rng.sample(EVENTS, rng.choice([0, 0, 1, 1, 2]))), queue,
                    bool(queue) and rng.random() < .5)


# --------------------------------------------------------------------------
# The other side of the conversation
# --------------------------------------------------------------------------
class Direct:
    """GameClient without sockets or waiting: requests go straight into the simulated plugin."""
    connected = True

    def __init__(self, game):
        self.game, self.acks = game, []
        game._send = lambda cid, obj: self.acks.append(obj)

    @property
    def last_state(self):
        return self.game._state()

    def request(self, type_, timeout=None, **fields):
        self.game._handle_line(0, json.dumps(dict(fields, type=type_, id="x"), ensure_ascii=False))
        return self.acks[-1]

    def note(self, **fields):
        pass

    def close(self):
        pass


class Passenger:
    def __init__(self, scenario, rng):
        self.scenario, self.rng = scenario, rng
        self.items = list(scenario.items)
        self.settled = set()            # items whose question was answered
        self.style = None
        self.act = "route"              # what the last line meant; the stand-in planner reads it

    def goal(self):
        stops = [*(self.scenario.queue if self.scenario.add else ()), *(i.want for i in self.items if i.want)]
        return [s for n, s in enumerate(stops) if n == 0 or s != stops[n - 1]]

    def request(self):
        def go(item):
            return item.phrase if item.phrase in ("回家", "到家") else "去" + item.phrase
        parts, names = [go(i) for i in self.items], "、".join(i.phrase for i in self.items)
        if self.scenario.add:
            return self.rng.choice(["后面再加上" + names, "最后再" + "，再".join(parts), "原来的不变，再加一站" + names])
        if len(parts) == 1:
            return self.rng.choice(["{}", "带我{}", "我想{}", "现在{}"]).format(parts[0])
        return self.rng.choice(["，然后".join(parts[:-1]) + "，最后" + parts[-1], "先" + "，再".join(parts),
                                "帮我跑一趟：" + names, "我要" + "，之后".join(parts), "依次去" + names])

    def answer(self, item, options):
        name, number = GAZ.name(item.want), options.index(item.want) + 1
        forms = [str(number), name, f"第{number}个", f"选{number}吧"]
        term = next((t for g in GAZ.ambiguous for t in g["terms"] if name.endswith(t)), None)
        if term and len(name) - len(term) >= 2:
            forms.append(name[:-len(term)] + "那家")
        self.settled.add(item)
        self.act = "route"
        return self.rng.choice(forms)

    def drop(self, items):
        self.items = [i for i in self.items if i not in items]
        self.act = "route"
        return "那就" + "，".join(f"不{'' if i.phrase in ('回家', '到家') else '去'}{i.phrase}" for i in items) + "，其他照旧"

    def interrupt(self, what):
        self.act = what
        if what == "stop":
            return self.rng.choice(STOP)
        if what == "change":
            taken = {c for i in self.items for c in (i.want, *i.candidates)} | set(self.scenario.queue)
            old = self.rng.choice([i for i in self.items if i.want])
            new = self.rng.choice([i for i in ITEMS["exact"] if i.want not in taken])
            self.items = [new if i == old else i for i in self.items]
            self.act = "route"
            return f"{old.phrase}不去了，换成{new.phrase}"
        if what == "style":
            self.style = "sport"
        return self.rng.choice(INTERRUPTIONS[what])


class StandIn:
    """Plays the language model. It understands the passenger, but errs in the ways real models did."""
    def __init__(self, passenger, rng):
        self.passenger, self.rng = passenger, rng

    def chat(self, messages, tools=None):
        offered = {t["function"]["name"] for t in tools}
        name, args = self._choose(offered, retry="系统提示" in messages[-1]["content"])
        if name is None:
            return {"content": args}
        return {"tool_calls": [{"function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}

    def _choose(self, offered, retry):
        p, act = self.passenger, self.passenger.act
        if act == "agree":
            return ("answer_plan", {"agree": True}) if "answer_plan" in offered else ("say", {"text": "好的。"})
        if act in ("status", "stop"):
            return "control", {"action": act}
        if act == "chat":
            return "say", {"text": "好的，有需要随时说。"}
        if act == "style":
            return "set_style", {"drive_style": p.style}
        if not retry and self.rng.random() < .1:
            return self.rng.choice([(None, "好的，马上出发！"), ("propose_route", {"stops": ["made_up_place"]})])
        vague = [i for i in p.items if i.kind in ("open", "partial", "closed_kind") and i not in p.settled]
        if vague and self.rng.random() < .25:
            item = self.rng.choice(vague)
            question = {"question": f"{item.phrase}你要去哪一个？"}
            return "ask_user", dict(question, options=list(item.candidates)) if self.rng.random() < .8 else question
        stops, unresolved = list(p.scenario.queue if p.scenario.add else ()), []
        for item in p.items:
            if item in p.settled or item.kind in ("exact", "default"):
                stops.append(item.want)
            elif item.kind == "unknown" or item.kind == "near" and self.rng.random() < .7:
                unresolved.append(item.phrase)
            else:
                stops.append(self.rng.choice(item.candidates))      # picks one without asking
        args = {"stops": stops, "unresolved": unresolved}
        return "propose_route", dict(args, drive_style=p.style) if p.style else args


# --------------------------------------------------------------------------
# One conversation and its rules
# --------------------------------------------------------------------------
class Problem(Exception):
    pass


class Conversation:
    def __init__(self, scenario, model=None):
        rng = random.Random(scenario.seed)
        self.passenger, self.lines = Passenger(scenario, rng), []
        self.events = list(scenario.events)
        self.game = SimGame()
        self.said = []
        self.agent = Agent(GAZ, model or StandIn(self.passenger, rng), self.said.append, async_llm=False,
                           reconnect=False, preview_places=True)
        self.agent.client = Direct(self.game)
        if scenario.queue:
            self.agent.client.request("set_route", stops=[GAZ.stop(s) for s in scenario.queue], autostart=True)

    def route(self):
        return [s["id"] for s in self.game.queue]

    def pending(self):
        return self.agent._pending or {}

    def say(self, text):
        """One line to the agent, plus the rules that hold for every line."""
        p, before, waiting = self.passenger, self.route(), self.pending().get("kind")
        self.said.clear()
        self.agent.submit(text)
        reply = "\n".join(self.said)
        self.lines.append((text, reply))
        if not reply:
            raise Problem("没有任何回答")
        for part in self.said:
            repeated = [l for l, n in Counter(re.sub(r"^\s*\d+\. ", "", l) for l in part.splitlines()).items() if n > 1]
            if repeated:
                raise Problem("同一条回答里有重复的话")
        if self.route() != before and p.act != "stop" and not (p.act == "agree" and waiting == "confirm"):
            raise Problem("没有同意就改了行程")
        options = self.pending().get("option_ids") or []
        if set(options) - USABLE:
            raise Problem("让用户选去不了的地点")
        if options and not any(i.want in options for i in p.items if i not in p.settled) \
                and any(i.want in options for i in p.items if i in p.settled):
            raise Problem("回答过的问题又问一遍")
        return reply

    def next_line(self, reply):
        p, pending = self.passenger, self.pending()
        phase = pending.get("kind")
        if phase == "confirm" and pending["plan"].get("new") == p.goal():
            p.settled |= set(p.items)       # shown to the passenger and not objected to
        for event in self.events:
            if event[0] == phase:
                self.events.remove(event)
                return p.interrupt(event[1])
        if phase == "confirm":
            plan = pending["plan"]
            wrong = plan["mode"] != "style" and plan["new"] != p.goal() or plan.get("drive_style") != p.style
            if wrong:
                raise Problem("方案和用户要求的不一致")
            p.act = "agree"
            return "好" if "不确定你是不是同意" in reply else p.rng.choice(AGREE)
        options = pending.get("option_ids") or []
        for item in p.items:
            if item.want in options and item not in p.settled:
                return p.answer(item, options)
        hopeless = [i for i in p.items if not i.want
                    and (i.phrase in reply or any(GAZ.name(c) in reply for c in i.candidates))]
        if hopeless and not options:
            return p.drop(hopeless)
        for item in p.items:
            if phase == "clarify" and not options and item.want and item not in p.settled and item.phrase in reply:
                p.settled.add(item)         # an open question without a list: answer with the name
                p.act = "route"
                return GAZ.name(item.want)
        raise Problem("对话接不下去")

    def run(self):
        """Returns the broken rule, or None."""
        p = self.passenger
        try:
            text = p.request()
            for _ in range(MAX_TURNS):
                interrupted = p.act in ("status", "chat")
                reply = self.say(text)
                if p.act == "stop":
                    if self.route() or self.game.nav != "idle" or self.pending():
                        raise Problem("喊停之后没有停下")
                    return None
                if p.act == "agree" and not self.pending():
                    if self.route() != p.goal():
                        raise Problem("用户同意了，行程却不对")
                    if p.style and self.game.profile != p.style:
                        raise Problem("用户同意了，驾驶风格却不对")
                    return None
                if p.act in INTERRUPTIONS and not self.pending():
                    raise Problem("中途插一句话，之前说的就丢了")
                text = self.next_line(reply)
            raise Problem("说了太多轮还没说清")
        except Problem as exc:
            return str(exc)
        except Exception as exc:
            return f"程序出错 {type(exc).__name__}: {exc}"


def shorten(scenario, problem):
    """Drops everything that is not needed to break the same rule."""
    def smaller(s):
        for n in range(len(s.items)):
            if len(s.items) > 1:
                yield replace(s, items=s.items[:n] + s.items[n + 1:])
        for n in range(len(s.events)):
            yield replace(s, events=s.events[:n] + s.events[n + 1:])
        if s.queue:
            yield replace(s, queue=(), add=False)

    improved = True
    while improved:
        improved = False
        for candidate in smaller(scenario):
            if not any(i.want for i in candidate.items):
                continue
            for seed in range(12):          # the dice fall differently in a shorter talk
                trial = replace(candidate, seed=seed)
                if Conversation(trial).run() == problem:
                    scenario, improved = trial, True
                    break
            if improved:
                break
    return scenario


def pairs(scenarios):
    return {pair for s in scenarios for pair in itertools.combinations(sorted(s.features()), 2)}


def transcript(conversation):
    return "\n".join(f"  乘客：{said}\n  助手：" + reply.replace("\n", "\n        ") for said, reply in conversation.lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, help="number of conversations (default: 1500 offline, 30 live)")
    parser.add_argument("--start", type=int, default=0, help="first seed; another start gives other conversations")
    parser.add_argument("--seed", type=int, help="run and show only this conversation")
    parser.add_argument("--live", action="store_true", help="use the real language model (needs a key, may cost money)")
    parser.add_argument("--out", type=Path, help="report file (default: tools/logs/explore-<time>.md)")
    args = parser.parse_args(argv)
    chain = None
    if args.live:
        from agent.windows import credentials
        from agent.llm import chain_from_env
        chain = chain_from_env()
        chain = chain if chain.providers else credentials()
        if not chain.providers:
            parser.error("--live needs a model key")

    if args.seed is not None:
        conversation = Conversation(invent(args.seed), chain)
        problem = conversation.run()
        print(transcript(conversation), "\n结果：" + (problem or "通过"))
        return bool(problem)

    from .__main__ import OUTAGE, Recorder

    def play(scenario):
        model = Recorder(chain) if chain else None
        conversation = Conversation(scenario, model)
        problem = conversation.run()
        return scenario, conversation, "模型接口故障" if model and model.outage in OUTAGE else problem

    started = time.monotonic()
    scenarios = [invent(s) for s in range(args.start, args.start + (args.count or (30 if chain else 1500)))]
    if chain:
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(play, scenarios))
    else:
        results = [play(s) for s in scenarios]
    failed = {}
    for scenario, conversation, problem in results:
        if problem:
            failed.setdefault(problem, []).append((scenario, conversation))
    seconds, turns = time.monotonic() - started, sum(len(c.lines) for _, c, _ in results)
    lines = [f"# 自动探索报告（{'真实语言模型' if chain else '替身模型，离线'}）", "",
             f"{len(results)} 段对话，{turns} 句话，{seconds:.0f} 秒。没有问题 {len(results) - sum(map(len, failed.values()))} 段。",
             f"情形两两组合覆盖 {len(pairs(scenarios))} 种。"]
    for problem, cases in sorted(failed.items(), key=lambda kv: -len(kv[1])):
        scenario, conversation = min(cases, key=lambda c: len(c[1].lines))
        lines += ["", f"## {problem}：{len(cases)} 段", "", f"种子 {', '.join(str(s.seed) for s, _ in cases[:8])}"]
        if not chain:
            conversation = Conversation(shorten(scenario, problem))
            conversation.run()
        lines += ["", "最短的例子：", "", transcript(conversation)]
    report = "\n".join(lines) + "\n"
    out = args.out or ROOT / "tools" / "logs" / time.strftime("explore-%Y%m%d-%H%M%S.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(report + f"\n报告：{out}")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
