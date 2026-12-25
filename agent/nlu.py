"""Turn one user utterance into a validated Decision.

Pipeline:  local rules  ->  LLM (tool call)  ->  deterministic guards  ->  degraded keyword mode

The LLM is never trusted with coordinates and never executes anything. It picks one
of the available tools; this module checks the result against the gazetteer and the current
queue, and anything doubtful becomes a question to the user instead of an action.
"""
import json
import re
from dataclasses import dataclass, field

from .gazetteer import norm
from .llm import LLMError

MAX_STOPS = 20
STYLES = {"comfort": "舒适 50 km/h", "standard": "标准 80 km/h",
          "sport": "运动 120 km/h", "wild": "狂野 180 km/h（不等红灯）"}
STYLE_ARG = {"type": "string", "enum": list(STYLES)}
STYLE_WORDS = {"舒适": "comfort", "慢慢开": "comfort", "慢一点": "comfort",
               "标准": "standard", "正常开": "standard", "不要闯红灯": "standard",
               "正常开就行": "standard", "开快一点": "sport", "开慢点": "comfort",
               "运动": "sport", "快一点": "sport", "开快点": "sport", "我赶时间": "sport",
               "狂野": "wild", "疯狂": "wild"}
WILD = re.compile("狂野|疯狂")
WILD_HINT = "狂野模式不等红灯，需要你明确说“狂野模式”才能切换。"


def explicit_style(text):
    for word, style in STYLE_WORDS.items():
        if norm(text) in {prefix + word + suffix for prefix in ("", "切换到", "改成", "换成") for suffix in ("", "模式")}:
            return style
    return None


@dataclass
class Decision:
    kind: str                       # route | roam | clarify | control | style | say | failed |
                                    # confirm_yes | confirm_no | confirm_unsure
    stops: list = None              # route: the full remaining itinerary after the change (place ids / "@n");
                                    # clarify: the stops that this answer settled
    question: str = None            # clarify
    option_ids: list = None         # clarify: candidate place ids, if the question is "which one?"
    action: str = None              # control: stop | continue | skip | retry | status
    text: str = None                # say / failed
    count: int = None               # roam: how many stops
    minutes: int = None             # roam: keep choosing new stops for this long
    notes: list = field(default_factory=list)   # things the user should see next to the plan
    drive_style: str = None
    source: str = "rule"            # rule | llm | fallback


@dataclass
class Context:
    nav: str = "idle"                               # idle | driving | waiting | stuck
    queue: list = field(default_factory=list)       # [{"id": str|None, "name": str}] remaining stops, in order
    history: list = field(default_factory=list)     # [(role, text)], oldest first, short
    pending: str = None                             # None | "confirm" | "clarify"
    pending_option_ids: list = field(default_factory=list)  # places on offer: answers to a question, or a plan's stops
    drive_style: str = "standard"
    scope_text: str = ""                            # earlier user turns of the same unfinished request
    unavailable_ids: set = field(default_factory=set)   # known places without usable coordinates


# --------------------------------------------------------------------------
# 1. Local rules: exact phrases only, no substring matching, no model latency.
# --------------------------------------------------------------------------

def _set(*phrases):
    return {norm(p) for p in phrases}


STOP = _set("停", "停下", "停车", "停止", "停下来", "快停", "快停下", "紧急停车", "刹车", "别开了", "不去了", "都不去了",
            "取消导航", "取消路线", "取消行程", "全部取消", "结束导航", "stop", "cancel all", "abort")
CANCEL_WORD = _set("取消", "cancel")
CONTINUE = _set("继续", "继续走", "继续开", "继续吧", "下一站", "去下一站", "continue", "next")
GO = _set("出发", "走", "走吧", "开车", "go")
RETRY = _set("重试", "再试一次", "再试试", "再试一下", "retry")
SKIP = _set("跳过", "跳过这站", "跳过这一站", "跳过当前站", "这站不去了", "skip")
STATUS = _set("状态", "到哪了", "到哪儿了", "到哪里了", "还有多远", "还要多久", "现在去哪", "status", "where are we")
YES = _set("是", "是的", "好", "好的", "确认", "确定", "可以", "行", "对", "对的", "嗯", "没问题", "ok", "okay", "yes", "y")
# Too casual to mean anything without a plan on the table. The model has no tool for confirming.
AGREE = YES | GO | _set("好啊", "好呀", "好嘞", "好吧", "好滴", "好哒", "行啊", "行吧", "行呀", "可以的", "可以啊", "可以呀",
                        "没问题的", "没问题啊", "确认吧", "确认了", "确定吧", "嗯嗯", "嗯好", "是啊", "来吧", "开始吧", "出发吧",
                        "去吧", "就这样", "就这样吧", "就这么办", "就这么办吧", "同意", "成", "中")
NO = _set("不", "不用", "不用了", "不要", "不行", "不对", "否", "算了", "n", "no")


def agrees(text):
    """Every part must agree: "好，走吧" does, "好，不去了" and "好吗" do not."""
    parts = [norm(p) for p in re.split(r"[\s,，。.!！~～、]+", text) if norm(p)]
    return bool(parts) and all(p in AGREE for p in parts)


COUNT = "[0-9]+|[一二两三四五六七八九十]"
ROAM = re.compile(f"(?:随机|随便)[逛转跑开走选兜]+[图风点]?(?:({COUNT}|几)个?(?:点|站|地方)?)?吧?")
ROAM_STOPS = 8
LONG_ROAM = re.compile(f"(?:随机|随便|自动|一直|不停|循环|地)*[逛转跑开走]+图?(?:({COUNT}|半)个?(半小时|小时|钟头|分钟))?吧?")
ENDLESS = 24 * 60           # minutes; "until I say stop"


def to_number(digits):
    return int(digits) if digits.isdecimal() else " 一二三四五六七八九十".find(digits.replace("两", "二"))


def local_rule(text, ctx):
    t = norm(text)
    if not t:
        return Decision("say", text="")
    if t in STOP:
        return Decision("control", action="stop")
    if ctx.pending == "confirm":
        if t in YES or agrees(text):
            return Decision("confirm_yes")
        if t in NO or t in CANCEL_WORD:
            return Decision("confirm_no")
    if t in YES and ctx.pending is None:
        return Decision("say", text="现在没有等你确认的操作，需要什么可以直接说。")
    if t in CANCEL_WORD:
        return Decision("control", action="stop")
    roam = ROAM.fullmatch(t)
    if roam:
        count = to_number(roam.group(1)) if roam.group(1) not in (None, "几") else ROAM_STOPS
        return Decision("roam", count=min(max(count, 1), MAX_STOPS))
    long = LONG_ROAM.fullmatch(t)
    if long and long.group(1):
        amount = .5 if long.group(1) == "半" else to_number(long.group(1))
        minutes = amount if long.group(2) == "分钟" else amount * 60 + 30 * (long.group(2) == "半小时")
        return Decision("roam", count=ROAM_STOPS, minutes=min(max(int(minutes), 1), ENDLESS))
    if long and re.search("一直|不停|循环", t):
        return Decision("roam", count=ROAM_STOPS, minutes=ENDLESS)
    if t in RETRY:
        return Decision("control", action="retry")
    if t in SKIP:
        return Decision("control", action="skip")
    if t in STATUS:
        return Decision("control", action="status")
    if t in CONTINUE or t in GO:
        return Decision("control", action="retry" if ctx.nav == "stuck" else "continue")
    return None     # a bare number answering a question is handled by interpret()


# --------------------------------------------------------------------------
# 2. LLM
# --------------------------------------------------------------------------

TOOLS = [
    {"type": "function", "function": {
        "name": "set_style", "description": "只调整驾驶风格，不改变路线。",
        "parameters": {"type":"object","properties":{"drive_style":STYLE_ARG},"required":["drive_style"]}}},
    {"type": "function", "function": {
        "name": "propose_route",
        "description": "用户想设定或修改行程。stops 是修改之后【完整的剩余行程】，按到达顺序排列。",
        "parameters": {"type": "object", "properties": {
            "drive_style": STYLE_ARG,
            "stops": {"type": "array", "items": {"type": "string"}, "description": "地点 id 列表，只能用地点表或当前队列里的 id"},
            "unresolved": {"type": "array", "items": {"type": "string"}, "description": "用户提到、但地点表里没有的地点原话"},
        }, "required": ["stops"]}}},
    {"type": "function", "function": {
        "name": "roam",
        "description": "用户没有目的地，想随便逛逛、兜风，或让你自己随机选点。由程序挑选路边的点。",
        "parameters": {"type": "object", "properties": {
            "count": {"type": "integer", "description": "站数，用户没说就省略"},
            "minutes": {"type": "integer", "description": f"用户要求跑多久，单位分钟；要一直跑就填 {ENDLESS}；没提时间就省略"},
            "drive_style": STYLE_ARG}}}},
    {"type": "function", "function": {
        "name": "ask_user",
        "description": "指令有歧义、自相矛盾或信息不足时向用户提问，不要猜。",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}, "description": "可选：候选地点 id"},
        }, "required": ["question"]}}},
    {"type": "function", "function": {
        "name": "control",
        "description": "不改变行程内容的控制指令。",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["stop", "continue", "skip", "retry", "status"]},
        }, "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "say",
        "description": "与导航无关的闲聊或无法归类的话，简短回应。",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}},
]

# Offered only while a plan waits for the user. Agreement is the one reply that executes something,
# so the program has the last word: any hint of doubt or of a new request means asking again.
ANSWER_PLAN = {"type": "function", "function": {
    "name": "answer_plan",
    "description": "用户在答复助手刚提出、正等待确认的方案：同意执行，或放弃。",
    "parameters": {"type": "object", "properties": {
        "agree": {"type": "boolean", "description": "明确同意为 true，拒绝为 false"}}, "required": ["agree"]}}}
PLAN_GUIDE = """
助手刚提出的方案正在等用户答复。用户只是同意或拒绝时，调用 answer_plan，不要重新提出同一方案。
用户提出别的要求、修改方案或提问时，照常使用其他工具。"""
DOUBT = re.compile(r"[不别没未勿?？吗呢嘛]|什么|怎|要么|先|但|如果|要是|等|换|改|再|取消|算了|停|慢|快|模式|档|万一")


SYSTEM_TEMPLATE = """你是 GTA5 车载导航助手的"指令理解"模块。你不开车，也不知道坐标；你只负责把用户的话变成一次工具调用。

【地点表】每行：id | 名称 | 别名 | 类别
{places}

【泛称】
{ambiguity}

【规则】
1. 每次必须调用且只调用一个工具，不要直接输出文字。
2. 只能使用地点表或剩余行程里出现的 id，绝不编造 id，绝不输出坐标。
3. propose_route.stops 是改动后的完整剩余行程：
   - 全新路线：只列新地点。
   - 追加（"再加一站""然后再去"）：原行程全部保留，新地点接在后面。
   - 删除或替换（"不去X了""把X换成Y"）：在原行程上改，其余站点和顺序保持不变。
   - 插入（"先去X""顺路先去X"）：把X放到合适的位置，其余保持不变。
4. 用户提到地点表里没有的地点：把原话放进 unresolved。不要忽略它，也不要拿相近的地点顶替。
5. 泛称没有默认项、用户又没说清是哪一个：调用 ask_user，并在 options 里给出候选 id。有默认项就用默认项。
6. 指令自相矛盾（例如"先去X，又不要去X"）或看不出想去哪：调用 ask_user，说清楚哪里不确定。
7. 出现在否定里的地点不是目的地（"不去机场了"不代表要去机场）。
8. 注意顺序词："去A之前先去B"的顺序是 B、A；"最后去C"表示C在末尾。
9. 停下、取消全部、继续、跳过当前站、重试、询问进度，用 control。
10. 和导航无关的话用 say，一句话回应。
11. 只调驾驶风格用 set_style。目的地和风格一起说用 propose_route 加 drive_style；没要求调风格时省略此字段。
慢慢开=comfort，正常开或不要闯红灯=standard，赶时间或开快点=sport，只有明确说狂野或疯狂才用 wild，直接调用工具，程序会请用户确认。前三档遵守红灯，狂野不等红灯。
用户：去机场，开快一点 → propose_route(stops=["lsia"], drive_style="sport")
用户：慢一点 → set_style(drive_style="comfort")

【示例】
用户：先去机场接个人，不过出发前先回趟麦克家 → propose_route(stops=["michael_house","lsia"])
用户：去赌场，然后去火星基地 → propose_route(stops=["casino"], unresolved=["火星基地"])
用户：带我去医院 → ask_user(question="你要去哪家医院？", options=[...全部医院 id...])
（剩余行程 lsia → casino）用户：再加一站天文台 → propose_route(stops=["lsia","casino","observatory"])
（剩余行程 lsia → casino）用户：不去机场了，改去高尔夫 → propose_route(stops=["golf","casino"])
用户：先去机场，算了别去机场 → ask_user(question="你前后说的不一致：要去机场还是不去？")"""
# Goes last: providers cache the unchanged start of a prompt.
STATE_TEMPLATE = """

【当前状态】
导航状态：{nav}，当前驾驶风格：{drive_style}
剩余行程（按顺序）：{queue}"""


def build_messages(text, ctx, gazetteer, guide=""):
    if ctx.queue:
        queue = " → ".join(f"{queue_token(i, s)}({s.get('name', '')})" for i, s in enumerate(ctx.queue))
    else:
        queue = "（空）"
    system = SYSTEM_TEMPLATE.format(places=gazetteer.prompt_table(), ambiguity=gazetteer.ambiguity_table())
    system += guide + STATE_TEMPLATE.format(nav=ctx.nav, queue=queue, drive_style=ctx.drive_style)
    messages = [{"role": "system", "content": system}]
    for role, content in ctx.history[-8:]:
        messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": text})
    return messages


def queue_token(index, stop):
    """Stops without a gazetteer id (picked on the in-game map) are referred to as @1, @2, ..."""
    return stop.get("id") or f"@{index + 1}"


def parse_tool_call(message):
    """Returns (name, args) or (None, None). Accepts a proper tool call or a JSON object in the content."""
    calls = message.get("tool_calls") or []
    if calls:
        fn = (calls[0] or {}).get("function") or {}
        name, raw = fn.get("name"), fn.get("arguments")
        try:
            args = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except ValueError:
            return None, None
        return (name, args) if isinstance(args, dict) else (None, None)
    content = message.get("content") or ""
    match = re.search(r"\{[\s\S]*\}", content)
    if match:
        try:
            obj = json.loads(match.group())
        except ValueError:
            return None, None
        if isinstance(obj, dict):
            name = obj.get("tool") or obj.get("name")
            args = obj.get("args") or obj.get("arguments") or obj.get("parameters")
            if isinstance(name, str) and isinstance(args, dict):
                return name, args
    return None, None


def not_measured(names):
    return ("这些地点的坐标还没有在游戏里实测，我不会拿未经确认的坐标去导航：" + "、".join(names) + "。\n"
            "可以去掉这一站或换个地点。想去的话，先把车停到该地点路边，运行 `python -m agent.capture <id>` 采点。行程没有改动。")


def which_one(term, options, left_out):
    question = f"「{term}」有好几个，你要去哪一个？" if len(options) > 1 else f"「{term}」目前只有一个能去，要去这里吗？"
    if left_out:
        question += f"（另有 {left_out} 个没有实测坐标，暂时不能去）"
    return Decision("clarify", question=question, option_ids=options, source="llm")


def _validate(name, args, text, ctx, gazetteer):
    """Returns (Decision, None) or (None, feedback_for_the_model)."""
    style = args.get("drive_style")
    if name == "set_style" or "drive_style" in args:
        if not isinstance(style, str) or style not in STYLES or name not in ("set_style", "propose_route", "roam"):
            return None, "只能指定四种预设驾驶风格。"
        if style == "wild" and (not WILD.search(text) or re.search("不|别|取消|禁止|遵守", text)):
            return None, "未明确要求狂野模式，不能开启，也不要询问是否开启。想开快点用 sport。"
    if name == "set_style":
        if args.get("stops"):
            return None, "包含目的地时请使用 propose_route。"
        return Decision("style", drive_style=style, source="llm"), None
    if name == "roam":
        count = args.get("count")
        count = count if isinstance(count, int) and not isinstance(count, bool) else ROAM_STOPS
        minutes = args.get("minutes")
        minutes = min(minutes, ENDLESS) if isinstance(minutes, int) and minutes > 0 and minutes is not True else None
        return Decision("roam", count=min(max(count, 1), MAX_STOPS), minutes=minutes, drive_style=style,
                        source="llm"), None
    if name == "answer_plan":
        if ctx.pending != "confirm" or not isinstance(args.get("agree"), bool):
            return None, "现在没有等待答复的方案。"
        if not args["agree"]:
            return Decision("confirm_no", source="llm"), None
        clear = len(text) <= 20 and not DOUBT.search(text.replace("没问题", "").replace("没事", ""))
        return Decision("confirm_yes" if clear and not any(gazetteer.find_in_text(text)) else "confirm_unsure", source="llm"), None
    if name == "say":
        reply = args.get("text")
        if not isinstance(reply, str) or not reply.strip():
            return None, "say.text 不能为空"
        return Decision("say", text=reply.strip()[:200], source="llm"), None

    if name == "control":
        action = args.get("action")
        if action not in ("stop", "continue", "skip", "retry", "status"):
            return None, "control.action 必须是 stop/continue/skip/retry/status 之一"
        return Decision("control", action=action, source="llm"), None

    if name == "ask_user":
        question = args.get("question")
        if not isinstance(question, str) or not question.strip():
            return None, "ask_user.question 不能为空"
        known = [o for o in (args.get("options") or []) if isinstance(o, str) and gazetteer.get(o)]
        options = [o for o in known if o not in ctx.unavailable_ids]
        if known and not options:       # no answer to this question could lead anywhere
            question = not_measured(f"{gazetteer.name(o)}({o})" for o in known)
            return Decision("clarify", question=question, source="llm"), None
        return Decision("clarify", question=question.strip()[:200], option_ids=options, source="llm"), None

    if name != "propose_route":
        return None, "只能调用 propose_route / roam / ask_user / control / say 之一"

    stops = args.get("stops")
    unresolved = args.get("unresolved") or []
    if not isinstance(stops, list) or not all(isinstance(s, str) for s in stops):
        return None, "propose_route.stops 必须是 id 字符串数组"
    if not isinstance(unresolved, list):
        unresolved = []
    unresolved = [str(u).strip() for u in unresolved if str(u).strip()]

    queue_tokens = {queue_token(i, s) for i, s in enumerate(ctx.queue)}
    bad = [s for s in stops if not gazetteer.get(s) and s not in queue_tokens]
    if bad:
        return None, ("这些 id 不存在：" + "、".join(bad) + "。只能用地点表里的 id；"
                      "如果用户说的地点不在表里，请把原话放进 unresolved。")

    # collapse immediate repeats ("去机场，去机场")
    cleaned = [s for i, s in enumerate(stops) if i == 0 or s != stops[i - 1]]
    if len(cleaned) > MAX_STOPS:
        return Decision("clarify", question=f"一次最多 {MAX_STOPS} 站，你说的有 {len(cleaned)} 站，可以分几次说吗？", source="llm"), None

    # Look at every new stop before asking anything. A stop that cannot be driven to comes first:
    # otherwise the user answers all the questions and is refused at the end.
    scope = (ctx.scope_text + " " + text).strip()
    notes, questions, refused = [], [], []
    # The user may talk about another stop instead of answering. Then the model's pick is only a guess.
    named = gazetteer.find_in_text(text)[0] if ctx.pending == "clarify" else []
    picked = gazetteer.pick(text, ctx.pending_option_ids) if named else None
    answered = [p for p in ctx.pending_option_ids if not named or p in named or p == picked]
    settled = [p for p in cleaned if p in answered]
    for pid in dict.fromkeys(cleaned):
        if pid in queue_tokens or pid in answered:
            continue
        group = gazetteer.ambiguity_for(pid, scope)
        if group is not None:
            # Guard against "picked one at random": the user only named this stop by a generic word.
            term = next((t for t in group["terms"] if norm(t) in norm(scope)), group["terms"][0])
            usable = [c for c in group["candidates"] if c not in ctx.unavailable_ids]
            if not usable:
                refused += [f"{gazetteer.name(c)}({c})" for c in group["candidates"]]
            elif not group.get("default") or pid in ctx.unavailable_ids:
                questions.append(which_one(term, usable, len(group["candidates"]) - len(usable)))
            elif pid == group["default"]:
                notes.append(f"「{term}」按默认理解为{gazetteer.name(pid)}")
            else:
                notes.append(f"「{term}」理解为{gazetteer.name(pid)}（不是默认的{gazetteer.name(group['default'])}）")
        elif pid in ctx.unavailable_ids:
            refused.append(f"{gazetteer.name(pid)}({pid})")
        elif not gazetteer.mentioned_literally(pid, scope):
            notes.append(f"{gazetteer.name(pid)}是根据你的描述推断的")
    if refused:
        return Decision("clarify", question=not_measured(dict.fromkeys(refused)), stops=settled, drive_style=style,
                        source="llm"), None

    # Unknown places: never drop them silently, never run a partial route.
    if unresolved:
        option_ids, lines = [], []
        for phrase in unresolved[:3]:
            near = [p for p in gazetteer.same_kind(phrase) or gazetteer.search(phrase) if p not in ctx.unavailable_ids]
            if near and option_ids:
                continue        # one choice at a time, or a single answer seems to settle both
            option_ids += near
            lines.append(f"我的地点库里没有「{phrase}」。")
        lines.append(("可以从下面选一个相近的，也可以" if option_ids else "可以")
                     + "换个说法，或在游戏地图上选点。原行程没有改动。")
        return Decision("clarify", question="\n".join(lines), option_ids=option_ids, stops=settled,
                        drive_style=style, source="llm"), None

    if not cleaned:
        if ctx.queue:
            return Decision("clarify", question="这样行程就空了。你是想取消全部行程吗？说「停下」即可取消。", source="llm"), None
        return Decision("clarify", question="我没听出要去哪里，可以直接说地点名，比如「先去赌场，再去天文台」。", source="llm"), None

    if questions:
        questions[0].stops, questions[0].drive_style = settled, style
        return questions[0], None
    return Decision("route", stops=cleaned, notes=notes, drive_style=style, source="llm"), None


def ask_llm(text, ctx, gazetteer, llm, scene=None):
    """One model call, plus at most one corrective retry. Raises LLMError if unusable."""
    guide = ""
    tools = TOOLS
    if scene:
        from .perception import INSPECT
        tools = TOOLS + [INSPECT]
        guide += scene.guide()
    if ctx.pending == "confirm":
        tools = tools + [ANSWER_PLAN]
        guide += PLAN_GUIDE
    messages = build_messages(text, ctx, gazetteer, guide)
    feedback = None
    for attempt in range(2):
        if feedback:
            messages = messages + [{"role": "user", "content": "（系统提示：上一次输出无效。" + feedback + " 请重新调用一个工具。）"}]
        message = llm.chat(messages, tools)
        name, args = parse_tool_call(message)
        if scene and name == "inspect_scene" and scene.names_destination():
            tools = TOOLS
            feedback = "用户说的是已知地点，不需要看画面，请直接处理行程。"
            continue
        if scene and name == "inspect_scene":
            return scene.inspect(args.get("focus", ""))
        if name is None:
            feedback = "你没有调用工具。"
            continue
        decision, feedback = _validate(name, args, text, ctx, gazetteer)
        if decision is not None:
            if scene and scene.blind_action(decision):
                return scene.inspect(trigger="guard")
            return decision
    if name == "set_style" and args.get("drive_style") == "wild":
        return Decision("say", text=WILD_HINT, source="llm")    # understood, just not allowed
    raise LLMError("bad_response", "model output invalid twice: " + (feedback or ""))


# --------------------------------------------------------------------------
# 3. Degraded mode: no usable model.
# --------------------------------------------------------------------------

_EDIT_MARKERS = ("不", "别", "取消", "改", "换", "删", "去掉", "除了", "加", "顺便", "顺路", "之前", "以前", "跳过")


def fallback_parse(text, ctx, gazetteer, why):
    prefix = f"（模型不可用：{why}）"
    style = explicit_style(text)
    if style:
        return Decision("style", drive_style=style, source="fallback")
    if norm(text) in ("我赶时间开快一点", "我赶时间开快点"):
        return Decision("style", drive_style="sport", source="fallback")
    # Only strip a complete, unambiguous suffix in keyword mode.
    parts = re.split(r"[,，。；;]", text.strip("。 "))
    if len(parts) > 1 and explicit_style(parts[-1]):
        style = explicit_style(parts[-1])
        text = "，".join(parts[:-1])
    if any(m in text for m in _EDIT_MARKERS):
        return Decision("failed", source="fallback",
                        text=prefix + "这句话我没法只靠关键词可靠理解，原行程没有改动。"
                             "可以稍后再试，或直接说「去A，然后去B」，也可以在游戏地图上选点。")
    ids, groups = gazetteer.find_in_text(text)
    if groups:
        g = groups[0]
        return Decision("clarify", source="fallback", option_ids=list(g["candidates"]),
                        question=prefix + f"「{g['terms'][0]}」有好几个，你要去哪一个？")
    if not ids:
        return Decision("failed", source="fallback",
                        text=prefix + "我没能从这句话里认出地点，原行程没有改动。可以稍后再试，或在游戏地图上选点。")
    cleaned = [s for i, s in enumerate(ids) if i == 0 or s != ids[i - 1]]
    return Decision("route", stops=cleaned, source="fallback", drive_style=style,
                    notes=[prefix + "以下是按关键词出现顺序匹配的结果，请仔细核对"])


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

NUMBER = re.compile(f"(?:选|要|就|去)?第?({COUNT})(?:个|号|家)?(?:吧)?")


def spell_out(text, ctx, gazetteer):
    """"2", "第二个" or "小首尔那家" in answer to a question -> that option's name."""
    match = NUMBER.fullmatch(norm(text))
    if ctx.pending == "clarify" and match:
        number = to_number(match.group(1))
        if 1 <= number <= len(ctx.pending_option_ids):
            return gazetteer.name(ctx.pending_option_ids[number - 1])
    if ctx.pending == "clarify" and ctx.pending_option_ids:
        # "丘马什那家" about shops is the shop there, not the beach of that name.
        short = re.sub("(?:的|那家|这家|那个|那边|吧)+$", "", norm(text))
        picked = gazetteer.pick(short, ctx.pending_option_ids)
        if picked and norm(gazetteer.name(picked)).startswith(short):
            return gazetteer.name(picked)
    return text


def interpret(text, ctx, gazetteer, llm, scene=None):
    """Never raises. Always returns a Decision."""
    text = (text or "").strip()
    decision = local_rule(text, ctx)
    if decision is not None:
        return decision

    text = spell_out(text, ctx, gazetteer)
    if scene and scene.explicit:
        return scene.inspect(trigger="shortcut")

    def without_planner(why):
        if scene and scene.likely:
            scene.llm = None        # it just failed; do not wait for it again to word the answer
            return scene.inspect(trigger="fallback")
        return fallback_parse(text, ctx, gazetteer, why)

    if llm is None:
        return without_planner("未配置")
    try:
        return ask_llm(text, ctx, gazetteer, llm, scene)
    except LLMError as e:
        reason = {"timeout": "超时", "network": "网络错误", "http": "接口报错",
                  "bad_response": "输出不合格式", "not_configured": "未配置 API key"}.get(e.kind, e.kind)
        return without_planner(reason)
    except Exception as e:  # a bug here must not take the agent down
        return without_planner(f"内部错误 {type(e).__name__}")
