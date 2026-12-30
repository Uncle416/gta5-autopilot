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
from .language import speaker
from .llm import LLMError

MAX_STOPS = 20
STYLES = {"comfort": "舒适 50 km/h", "standard": "标准 80 km/h",
          "sport": "运动 120 km/h", "wild": "狂野 180 km/h（不等红灯）"}
STYLE_ARG = {"type": "string", "enum": list(STYLES)}
STYLE_WORDS = {"comfort": ("舒适", "慢慢开", "慢一点", "开慢点", "慢点", "再慢点", "再慢一点",
                           "comfort", "slow down", "slower", "go slower", "drive slower", "drive slowly", "take it easy"),
               "standard": ("标准", "正常开", "正常开就行", "不要闯红灯",
                            "standard", "normal", "drive normally", "don't run red lights"),
               "sport": ("运动", "快一点", "开快点", "开快一点", "快点", "再快点", "再快一点", "我赶时间", "我赶时间，开快一点", "我赶时间，开快点",
                         "sport", "sports", "faster", "go faster", "drive faster", "speed up", "hurry up", "I'm in a hurry",
                         "I'm in a hurry, drive faster"),
               "wild": ("狂野", "疯狂", "wild", "crazy")}
SPOKEN_STYLES = {norm(before + word + after): style for style, words in STYLE_WORDS.items() for word in words
                 for before in ("", "切换到", "改成", "换成", "switch to ", "change to ", "please ")
                 for after in ("", "模式", " mode", " please")}
WILD = re.compile(r"狂野|疯狂|\b(?:wild|crazy)\b", re.I)
NOT_WILD = re.compile(r"不|别|取消|禁止|遵守|\b(?:no|not|never|don['’]?t|without|cancel|stop|leave|obey)\b", re.I)
WILD_HINT = "狂野模式不等红灯，需要你明确说“狂野模式”才能切换。"


def explicit_style(text):
    return SPOKEN_STYLES.get(norm(text))


@dataclass
class Decision:
    kind: str                       # route | roam | survey | clarify | control | style | say | failed | language |
                                    # confirm_yes | confirm_no | confirm_unsure
    stops: list = None              # route: the full remaining itinerary after the change (place ids / "@n");
                                    # clarify: the stops that this answer settled
    question: str = None            # clarify
    option_ids: list = None         # clarify: candidate place ids, if the question is "which one?"
    action: str = None              # control: stop | pull_over | continue | skip | retry | status
    text: str = None                # say / failed; language: zh | en
    count: int = None               # roam: how many stops
    minutes: int = None             # roam: keep choosing new stops for this long
    notes: list = field(default_factory=list)   # things the user should see next to the plan
    drive_style: str = None
    source: str = "rule"            # rule | llm | fallback


@dataclass
class Context:
    nav: str = "idle"                               # idle | driving | waiting | parked | stuck
    queue: list = field(default_factory=list)       # [{"id": str|None, "name": str}] remaining stops, in order
    history: list = field(default_factory=list)     # [(role, text)], oldest first, short
    pending: str = None                             # None | "confirm" | "clarify"
    pending_option_ids: list = field(default_factory=list)  # places on offer: answers to a question, or a plan's stops
    drive_style: str = "standard"
    scope_text: str = ""                            # earlier user turns of the same unfinished request
    unavailable_ids: set = field(default_factory=set)   # known places without usable coordinates
    lang: str = "zh"                                # what the user reads: zh | en. Both are always understood.

    @property
    def t(self):
        return speaker(self.lang)


# --------------------------------------------------------------------------
# 1. Local rules: exact phrases only, no substring matching, no model latency.
# --------------------------------------------------------------------------

def _set(*phrases):
    return {norm(p) for p in phrases}


STOP = _set("停", "停下", "停车", "停止", "停下来", "快停", "快停下", "紧急停车", "刹车", "别开了", "不去了", "都不去了",
            "取消导航", "取消路线", "取消行程", "全部取消", "结束导航", "stop", "stop it", "stop the car", "stop driving",
            "stop navigation", "halt", "brake", "emergency stop", "abort", "cancel all", "cancel everything", "cancel trip",
            "cancel the trip", "cancel the whole trip", "cancel route", "cancel the route", "cancel navigation")
CANCEL_WORD = _set("取消", "cancel", "cancel it", "cancel that")
CONTINUE = _set("继续", "继续走", "继续开", "继续吧", "下一站", "去下一站", "continue", "next", "next stop", "go on", "carry on",
                "keep going", "keep driving", "resume", "go to the next stop", "continue to the next stop")
# Halt at the roadside and keep the trip. "At that petrol station" or "over there" needs a look, so it is not covered.
_HERE = "(?:(?:前面|前方|前边|前头|路边|路旁|边上|旁边|附近|这里|这儿|这边)的?)*"
PULL_OVER = re.compile(f"""(?=.*(?:停|靠边|靠右|靠路边))
    (?:请|麻烦|你|帮我|给我|可不可以|可以|能不能|能|那|就|先|现在|我想|我要)*(?:在|到|去|往|把车)*{_HERE}
    (?:找?一?个?(?:安全|方便|合适|空|能停车?)?的?(?:地方|位置|空位))?
    (?:临时|暂时|先|再|把车|靠边|靠右|靠路边|{_HERE[3:-2]})*(?:停(?:一?[下会停]儿?|车|靠|在|到)*{_HERE})?
    (?:吧|啊|呗|好吗|好不好|行吗|可以吗|吗)?""", re.X)
_HERE_EN = r"""(?:\ (?:(?:just\ |right\ |up\ )?ahead|(?:over\ |right\ )?here|(?:somewhere|anywhere|(?:some|any)place)(?:\ safe)?|briefly
    |(?:at|on|by|to)\ the\ (?:side|roadside|kerb|curb|shoulder)(?:\ of\ the\ road)?|when\ (?:you\ can|(?:its|it\ is)\ safe)
    |(?:for\ )?(?:a|one)\ (?:little\ |short\ )?(?:bit|moment|minute|second|sec|while)))"""
PULL_OVER_EN = re.compile(rf"""(?:pull|move)(?:\ the\ car)?(?:\ (?:over|aside|off\ the\ road)|\ to\ the\ side(?:\ of\ the\ road)?){_HERE_EN}*
    |(?:stop|halt|park|pull\ up|pull\ in)(?:\ the\ car)?{_HERE_EN}+|wait\ here{_HERE_EN}*""", re.X)
# Visit the places whose coordinates nobody has checked, and photograph them.
SURVEY = re.compile("(?:请|帮我|你|自动|去|开车|开去|逐个|挨个|一个个|把)*(?:检查|验证|核对|核实)(?:一下|一遍)?"
                    "(?:所有|全部|那些|剩下的?|其他|还?没有?(?:验证|检查|核对)过?的?|未验证的?|的)*(?:地点|标点|坐标|点位)的?(?:坐标|位置)?吧?")
SURVEY_EN = re.compile("(?:please )?(?:check|verify|survey)(?: all| the| other| remaining| unverified| unchecked)* "
                       "(?:places|coordinates|locations|points)(?: please)?")
# On test drives: nobody gets hurt, the car stays whole. Only by these words, never by a guess of the model.
PROTECT = re.compile("(?:请|帮我|把)*(?:(打开|开启|启用|开|关闭|关掉|取消|关)(?:一下|了)?(?:测试)?(?:无敌|保护)(?:模式)?"
                     "|(?:测试)?(?:无敌|保护)(?:模式)?(打开|开启|开|关闭|关掉|关))(?:一下|吧|了)*")
PROTECT_EN = re.compile("(?:please )?(?:(?:turn|switch) )?(?:(on|off) (?:the )?(?:test )?(?:protection|god mode)"
                        "|(?:the )?(?:test )?(?:protection|god mode) (on|off))(?: please)?")
GO = _set("出发", "走", "走吧", "开车", "go", "let's go", "start", "start driving", "drive")
RETRY = _set("重试", "再试一次", "再试试", "再试一下", "retry", "try again", "try it again", "try once more")
SKIP = _set("跳过", "跳过这站", "跳过这一站", "跳过当前站", "这站不去了", "skip", "skip it", "skip this", "skip this one",
            "skip this stop", "skip the current stop")
STATUS = _set("状态", "到哪了", "到哪儿了", "到哪里了", "还有多远", "还要多久", "现在去哪", "status", "where are we",
              "where are we going", "how far", "how far is it", "how much farther", "how much further", "how long",
              "how much longer", "how long will it take", "are we there yet", "eta")
YES = _set("是", "是的", "好", "好的", "确认", "确定", "可以", "行", "对", "对的", "嗯", "没问题", "ok", "okay", "yes", "y",
           "yes please", "yeah", "yep", "yup", "sure", "confirm", "confirmed", "no problem")
# Too casual to mean anything without a plan on the table. The model has no tool for confirming.
AGREE = YES | GO | _set("好啊", "好呀", "好嘞", "好吧", "好滴", "好哒", "行啊", "行吧", "行呀", "可以的", "可以啊", "可以呀",
                        "没问题的", "没问题啊", "确认吧", "确认了", "确定吧", "嗯嗯", "嗯好", "是啊", "来吧", "开始吧", "出发吧",
                        "去吧", "就这样", "就这样吧", "就这么办", "就这么办吧", "同意", "成", "中")
AGREE_EN = re.compile(r"""(?:(?:ok|okay|yes|yeah|yep|yup|sure|sure\ thing|alright|all\ right|right|correct|fine|great|perfect|cool
    |confirm(?:ed)?|go|go\ ahead|go\ for\ it|let['’]?s\ (?:go|do\ it)|do\ it|do\ that|start|please|please\ do|no\ problem|of\ course
    |sounds\ (?:good|great|fine)|looks\ (?:good|great|right)|works\ for\ me|good|that['’]?s\ (?:right|fine|it|correct|good)
    )(?![\w'’])[\s,.!]*)+""", re.I | re.X)
NO = _set("不", "不用", "不用了", "不要", "不行", "不对", "否", "算了", "n", "no", "nope", "nah", "no thanks", "no thank you",
          "never mind", "forget it", "don't", "not now", "discard")


def agrees(text):
    """Every part must agree: "好，走吧" does, "好，不去了" and "好吗" do not."""
    parts = [norm(p) for p in re.split(r"[\s,，。.!！~～、]+", text) if norm(p)]
    return bool(parts) and all(p in AGREE for p in parts) or bool(AGREE_EN.fullmatch(text.strip()))


COUNT = "[0-9]+|[一二两三四五六七八九十]"
ROAM = re.compile(f"(?:随机|随便)[逛转跑开走选兜]+[图风点]?(?:({COUNT}|几)个?(?:点|站|地方)?)?吧?")
ROAM_STOPS = 8
LONG_ROAM = re.compile(f"(?:随机|随便|自动|一直|不停|循环|地)*[逛转跑开走]+图?(?:({COUNT}|半)个?(半小时|小时|钟头|分钟))?吧?")
ENDLESS = 24 * 60           # minutes; "until I say stop"
NEW_ROADS = "(?:全图|全地图|整[个张]地图|没[去到跑走开]过的地方)"
EXPLORE = re.compile(f"(?:随机|随便|自动|一直|不停|地)*(?:[逛转跑开走去到遍完满一圈]|探索)+{NEW_ROADS}[逛转跑开走遍完满一圈]*吧?"
                     f"|把?{NEW_ROADS}(?:随机|随便|自动|都)*[逛转跑开走]+[遍完满一圈]*吧?|探索地图")
EXPLORE_EN = re.compile(r"""explore(?:\ the\ map)?
    |(?:explore|(?:drive|go|cruise|roam)(?:\ around|\ across|\ through|\ all\ over|\ over)?)\ (?:the\ )?(?:whole|entire|full)\ map
    |(?:explore|visit|(?:drive|go)\ to)\ (?:some\ )?(?:new\ (?:places|areas|parts\ of\ the\ map)
      |(?:places|areas)\ (?:i|you|we)\ (?:have\ never|have\ not|havent)\ (?:been\ to|been|seen|visited))""", re.X)
WORDS_EN = "one two three four five six seven eight nine ten".split()
COUNT_EN = "[0-9]+|" + "|".join(WORDS_EN)
ROAM_EN = re.compile(rf"(?:(?:drive|go) (?:me )?to |take me to |visit |pick |choose )?(?:({COUNT_EN}|a few|some) )?"
                     "random (?:stops?|places?|points?|spots?|locations?)")
LONG_ROAM_EN = re.compile(rf"""(?:keep\ )?(?:(?:drive|driving|cruise|cruising|roam|roaming|wander)(\ around|\ randomly|\ anywhere
    |\ somewhere|\ about|\ (?:the\ |through\ the\ )?(?:city|town))*|(go\ for|take\ me\ for|take\ me\ on)\ a\ (?:drive|ride|spin))
    (?:\ (non\ ?stop|forever|endlessly|all\ day|until\ i\ (?:say|tell\ you\ to)\ stop)
     |\ for\ (?:(half\ an|an?|{COUNT_EN})\ )(hour|minute|min)s?)?""", re.X)
SPEAK = re.compile("(?:请|切换到|切换成|切换|换成|改成|改用|用|说|讲)*(英文|英语|english|中文|汉语|普通话|chinese)"
                   "(?:回答|回复|说|讲|模式|吧)*", re.I)
SPEAK_EN = re.compile("(?:please )?(?:(?:speak|use|talk|answer|reply|respond|switch|change)(?: in| to)? |in )?"
                      "(english|chinese)(?: please| mode)?")


def to_number(digits):
    if digits in WORDS_EN:
        return WORDS_EN.index(digits) + 1
    return int(digits) if digits.isdecimal() else " 一二三四五六七八九十".find(digits.replace("两", "二"))


def roam_in_english(text):
    """"5 random stops", "drive around", "keep driving for 3 hours" or "explore the whole map"; else None."""
    words = " ".join(re.findall("[a-z0-9]+", re.sub("['’]", "", text.lower())))
    words = re.sub(r"^(?:(?:just|please|lets|now|can you|could you|i want to|id like to) )+| (?:please|now)$", "", words)
    match = ROAM_EN.fullmatch(words)
    if match:
        known = match.group(1) not in (None, "a few", "some")
        return Decision("roam", count=min(max(to_number(match.group(1)), 1), MAX_STOPS) if known else ROAM_STOPS)
    if EXPLORE_EN.fullmatch(words):
        return Decision("roam", count=ROAM_STOPS, minutes=ENDLESS)
    match = LONG_ROAM_EN.fullmatch(words)
    if not match or not any(match.groups()):    # "drive" alone means go
        return None
    endless, amount, unit = match.group(3, 4, 5)
    minutes = ENDLESS if endless else None
    if unit:
        minutes = (30 if amount == "half an" else (1 if amount in ("a", "an") else to_number(amount))
                   * (60 if unit == "hour" else 1))
    return Decision("roam", count=ROAM_STOPS, minutes=minutes and min(max(minutes, 1), ENDLESS))


def wants_to_pull_over(text):
    """"在前面停一下" or "pull over up ahead". Plain "停下" ends the trip and was looked for before."""
    if CHINESE.search(text):
        return bool(PULL_OVER.fullmatch(norm(text)))
    words = " ".join(re.findall("[a-z0-9]+", re.sub("['’]", "", text.lower())))
    words = re.sub(r"^(?:(?:just|please|lets|now|can you|could you|i want to|id like to|ok|okay) )+| (?:please|now)$", "", words)
    return bool(PULL_OVER_EN.fullmatch(words))


def local_rule(text, ctx):
    t = norm(text)
    if not t:
        return Decision("say", text="")
    language = SPEAK.fullmatch(t) or t.isascii() and SPEAK_EN.fullmatch(" ".join(re.findall("[a-z0-9]+", text.lower())))
    if language:
        return Decision("language", text="en" if language.group(1).lower() in ("英文", "英语", "english") else "zh")
    bare = norm(re.sub(r"\b(?:please|now)\b", " ", text, flags=re.I))
    if bare and t not in YES | NO:
        t = bare        # "please stop" and "stop now" are as plain as "stop"
    if t in STOP:
        return Decision("control", action="stop")
    if ctx.pending == "confirm":
        if t in YES or agrees(text):
            return Decision("confirm_yes")
        if t in NO or t in CANCEL_WORD:
            return Decision("confirm_no")
    if t in YES and ctx.pending is None:
        return Decision("say", text=ctx.t("现在没有等你确认的操作，需要什么可以直接说。"))
    if t in CANCEL_WORD:
        return Decision("control", action="stop")
    if wants_to_pull_over(text):
        return Decision("control", action="pull_over")
    if SURVEY.fullmatch(t) or t.isascii() and SURVEY_EN.fullmatch(" ".join(re.findall("[a-z0-9]+", text.lower()))):
        return Decision("survey")
    protect = PROTECT.fullmatch(t) or t.isascii() and PROTECT_EN.fullmatch(" ".join(re.findall("[a-z0-9]+", text.lower())))
    if protect:
        on = (protect.group(1) or protect.group(2)) in ("打开", "开启", "启用", "开", "on")
        return Decision("control", action="protect" if on else "unprotect")
    roam = ROAM.fullmatch(t)
    if roam:
        count = to_number(roam.group(1)) if roam.group(1) not in (None, "几") else ROAM_STOPS
        return Decision("roam", count=min(max(count, 1), MAX_STOPS))
    long = LONG_ROAM.fullmatch(t)
    if long and long.group(1):
        amount = .5 if long.group(1) == "半" else to_number(long.group(1))
        minutes = amount if long.group(2) == "分钟" else amount * 60 + 30 * (long.group(2) == "半小时")
        return Decision("roam", count=ROAM_STOPS, minutes=min(max(int(minutes), 1), ENDLESS))
    if long and re.search("一直|不停|循环", t) or EXPLORE.fullmatch(t):
        return Decision("roam", count=ROAM_STOPS, minutes=ENDLESS)
    roam = t.isascii() and roam_in_english(text)
    if roam:
        return roam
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

CONTROLS = ["stop", "pull_over", "continue", "skip", "retry", "status"]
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
        "description": "用户没有目的地，想随便逛逛、兜风、跑遍全图，或让你自己随机选点。由程序挑选路边的点，没去过的地方优先。",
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
            "action": {"type": "string", "enum": CONTROLS},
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
DOUBT = re.compile(r"[不别没未勿?？吗呢嘛]|什么|怎|要么|先|但|如果|要是|等|换|改|再|取消|算了|停|慢|快|模式|档|万一"
                   r"|\b(?:no|not|never|\w+n['’]t|dont|but|if|unless|wait|hold on|first|before|instead|rather|except|without"
                   r"|change\w*|switch\w*|add|skip|cancel|stop|slow\w*|fast\w*|mode|maybe|perhaps|later|think|hmm+"
                   r"|what|why|how|which|where|who|when|(?:is|are|can|could|will|would|does|should|do) (?:it|that|this|you|we|i))\b",
                   re.I)
NO_DOUBT = re.compile(r"没问题|没事|\b(?:no problem|no worries|not a problem|why not|do (?:it|that))\b", re.I)


SYSTEM_TEMPLATE = """你是 GTA5 车载导航助手的"指令理解"模块。你不开车，也不知道坐标；你只负责把用户的话变成一次工具调用。

【地点表】每行：id | 名称 | 英文名 | 别名 | 类别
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
9. 停下、取消全部、继续、跳过当前站、重试、询问进度，用 control。stop 会取消整个行程；只想在前面路边停一会儿、之后接着走，用 pull_over。
10. 和导航无关的话用 say，一句话回应。
11. 只调驾驶风格用 set_style。目的地和风格一起说用 propose_route 加 drive_style；没要求调风格时省略此字段。
慢慢开=comfort，正常开或不要闯红灯=standard，赶时间或开快点=sport，只有明确说狂野或疯狂才用 wild，直接调用工具，程序会请用户确认。前三档遵守红灯，狂野不等红灯。当前已经是wild还要更快，就填wild，程序会说明这是最快的一档。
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
IN_ENGLISH = "\n用户说英文：question 和 text 用英文写，地点用英文名，unresolved 照抄原话。"
CHINESE = re.compile("[\u4e00-\u9fff]")


def build_messages(text, ctx, gazetteer, guide=""):
    if ctx.queue:
        queue = " → ".join(f"{queue_token(i, s)}({s.get('name', '')})" for i, s in enumerate(ctx.queue))
    else:
        queue = "（空）"
    system = SYSTEM_TEMPLATE.format(places=gazetteer.prompt_table(), ambiguity=gazetteer.ambiguity_table())
    system += guide + STATE_TEMPLATE.format(nav=ctx.nav, queue=queue, drive_style=ctx.drive_style)
    system += IN_ENGLISH if ctx.lang == "en" else ""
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


def not_measured(ids, gazetteer, t):
    return t("这些地点的坐标还没有在游戏里实测，我不会拿未经确认的坐标去导航：{places}。\n"
             "可以去掉这一站或换个地点。想去的话，先把车停到该地点路边，运行 `python -m agent.capture <id>` 采点。行程没有改动。",
             places=t("、").join(f"{gazetteer.name(p, t.lang)}({p})" for p in dict.fromkeys(ids)))


def which_one(term, options, left_out, t):
    question = t("「{term}」有好几个，你要去哪一个？" if len(options) > 1 else "「{term}」目前只有一个能去，要去这里吗？", term=term)
    if left_out:
        question += t("（另有 {count} 个没有实测坐标，暂时不能去）", count=left_out)
    return Decision("clarify", question=question, option_ids=options, source="llm")


def _validate(name, args, text, ctx, gazetteer):
    """Returns (Decision, None) or (None, feedback_for_the_model)."""
    t = ctx.t
    longest = 200 if ctx.lang == "zh" else 500      # characters of free text
    style = args.get("drive_style")
    if name == "set_style" or "drive_style" in args:
        if not isinstance(style, str) or style not in STYLES or name not in ("set_style", "propose_route", "roam"):
            return None, "只能指定四种预设驾驶风格。"
        already = name == "set_style" and ctx.drive_style == "wild"     # "faster" in wild style: nothing to switch on
        if style == "wild" and (NOT_WILD.search(text) or not already and not WILD.search(text)):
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
        clear = len(text) <= (20 if CHINESE.search(text) else 60) and not DOUBT.search(NO_DOUBT.sub("", text))
        return Decision("confirm_yes" if clear and not any(gazetteer.find_in_text(text)) else "confirm_unsure", source="llm"), None
    if name == "say":
        reply = args.get("text")
        if not isinstance(reply, str) or not reply.strip():
            return None, "say.text 不能为空"
        return Decision("say", text=reply.strip()[:longest], source="llm"), None

    if name == "control":
        action = args.get("action")
        if action not in CONTROLS:
            return None, "control.action 必须是 " + "/".join(CONTROLS) + " 之一"
        return Decision("control", action=action, source="llm"), None

    if name == "ask_user":
        question = args.get("question")
        if not isinstance(question, str) or not question.strip():
            return None, "ask_user.question 不能为空"
        known = [o for o in (args.get("options") or []) if isinstance(o, str) and gazetteer.get(o)]
        options = [o for o in known if o not in ctx.unavailable_ids]
        if known and not options:       # no answer to this question could lead anywhere
            return Decision("clarify", question=not_measured(known, gazetteer, t), source="llm"), None
        return Decision("clarify", question=question.strip()[:longest], option_ids=options, source="llm"), None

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
        return Decision("clarify", question=t("一次最多 {most} 站，你说的有 {count} 站，可以分几次说吗？", most=MAX_STOPS,
                                              count=len(cleaned)), source="llm"), None

    # Look at every new stop before asking anything. A stop that cannot be driven to comes first:
    # otherwise the user answers all the questions and is refused at the end.
    scope = (ctx.scope_text + "\n" + text).strip()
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
            term = gazetteer.term(group, scope, ctx.lang)
            usable = [c for c in group["candidates"] if c not in ctx.unavailable_ids]
            if not usable:
                refused += group["candidates"]
            elif not group.get("default") or pid in ctx.unavailable_ids:
                questions.append(which_one(term, usable, len(group["candidates"]) - len(usable), t))
            elif pid == group["default"]:
                notes.append(t("「{term}」按默认理解为{place}", term=term, place=gazetteer.name(pid, ctx.lang)))
            else:
                notes.append(t("「{term}」理解为{place}（不是默认的{usual}）", term=term, place=gazetteer.name(pid, ctx.lang),
                               usual=gazetteer.name(group["default"], ctx.lang)))
        elif pid in ctx.unavailable_ids:
            refused.append(pid)
        elif not gazetteer.mentioned_literally(pid, scope):
            notes.append(t("{place}是根据你的描述推断的", place=gazetteer.name(pid, ctx.lang)))
    if refused:
        return Decision("clarify", question=not_measured(refused, gazetteer, t), stops=settled, drive_style=style,
                        source="llm"), None

    # Unknown places: never drop them silently, never run a partial route.
    if unresolved:
        option_ids, lines = [], []
        for phrase in unresolved[:3]:
            near = [p for p in gazetteer.same_kind(phrase) or gazetteer.search(phrase) if p not in ctx.unavailable_ids]
            if near and option_ids:
                continue        # one choice at a time, or a single answer seems to settle both
            option_ids += near
            lines.append(t("我的地点库里没有「{phrase}」。", phrase=phrase))
        lines.append(t("可以从下面选一个相近的，也可以换个说法，或在游戏地图上选点。原行程没有改动。" if option_ids else
                       "可以换个说法，或在游戏地图上选点。原行程没有改动。"))
        return Decision("clarify", question="\n".join(lines), option_ids=option_ids, stops=settled,
                        drive_style=style, source="llm"), None

    if not cleaned:
        if ctx.queue:
            return Decision("clarify", question=t("这样行程就空了。你是想取消全部行程吗？说「停下」即可取消。"), source="llm"), None
        return Decision("clarify", question=t("我没听出要去哪里，可以直接说地点名，比如「先去赌场，再去天文台」。"), source="llm"), None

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
    if scene:
        scene.start_early()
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
            if ctx.lang == "en" and attempt == 0 and CHINESE.search(str(args.get("text") or args.get("question") or "")):
                feedback = "用户说英文，请用英文回答。"
                continue
            return decision
    if name == "set_style" and args.get("drive_style") == "wild":
        return Decision("say", text=ctx.t(WILD_HINT), source="llm")     # understood, just not allowed
    raise LLMError("bad_response", "model output invalid twice: " + (feedback or ""))


# --------------------------------------------------------------------------
# 3. Degraded mode: no usable model.
# --------------------------------------------------------------------------

_EDITS = re.compile(r"不|别|取消|改|换|删|去掉|除了|加(?!油)|顺便|顺路|之前|以前|跳过"
                    r"|\b(?:not?|never|\w+n['’]t|dont|cancel|change|swap|replace|instead|rather|remove|delete|drop|except|without"
                    r"|add|also|as well|before|but|skip|unless|if|insert|on the way)\b", re.I)


def fallback_parse(text, ctx, gazetteer, why):
    t = ctx.t
    prefix = t("（模型不可用：{why}）", why=t(why))
    style = explicit_style(text)
    if style:
        return Decision("style", drive_style=style, source="fallback")
    # Only strip a complete, unambiguous suffix in keyword mode.
    parts = re.split(r"[,，。；;]", text.strip("。 "))
    if len(parts) > 1 and explicit_style(parts[-1]):
        style = explicit_style(parts[-1])
        text = "，".join(parts[:-1])
    if _EDITS.search(text):
        return Decision("failed", source="fallback",
                        text=prefix + t("这句话我没法只靠关键词可靠理解，原行程没有改动。"
                                        "可以稍后再试，或直接说「去A，然后去B」，也可以在游戏地图上选点。"))
    ids, groups = gazetteer.find_in_text(text)
    if groups:
        g = groups[0]
        return Decision("clarify", source="fallback", option_ids=list(g["candidates"]),
                        question=prefix + t("「{term}」有好几个，你要去哪一个？", term=gazetteer.term(g, text, ctx.lang)))
    if not ids:
        return Decision("failed", source="fallback",
                        text=prefix + t("我没能从这句话里认出地点，原行程没有改动。可以稍后再试，或在游戏地图上选点。"))
    cleaned = [s for i, s in enumerate(ids) if i == 0 or s != ids[i - 1]]
    return Decision("route", stops=cleaned, source="fallback", drive_style=style,
                    notes=[prefix + t("以下是按关键词出现顺序匹配的结果，请仔细核对")])


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

NUMBER = re.compile(f"(?:选|要|就|去)?第?({COUNT})(?:个|号|家)?(?:吧)?")
ORDINALS = "first second third fourth fifth sixth seventh eighth ninth tenth".split()
NUMBER_EN = re.compile(r"(?:i['’]?ll take |let['’]?s go with |go with |take |pick |choose )?(?:the )?(?:number |option |no\.? ?(?=[0-9])|#)?"
                       rf"({'|'.join([*ORDINALS, *WORDS_EN])}|[0-9]+)(?:st|nd|rd|th)?(?: one| option)?(?:,? please)?[.!]?")


def spell_out(text, ctx, gazetteer):
    """"2", "第二个", "the second one" or "小首尔那家" in answer to a question -> that option's name."""
    if ctx.pending != "clarify" or not ctx.pending_option_ids:
        return text
    match = NUMBER.fullmatch(norm(text)) or NUMBER_EN.fullmatch(" ".join(text.lower().split()))
    if match:
        word = match.group(1)
        number = ORDINALS.index(word) + 1 if word in ORDINALS else to_number(word)
        if 1 <= number <= len(ctx.pending_option_ids):
            return gazetteer.name(ctx.pending_option_ids[number - 1], ctx.lang)
    # "丘马什那家" about shops is the shop there, not the beach of that name.
    short = re.sub("^(?:the )?(?:one )?(?:(?:in|at|near|on|by) )?(?:the )?|(?:的|那家|这家|那个|那边|吧| one)+$", "",
                   text.strip(" 。.!！"), flags=re.I)
    picked = gazetteer.pick(short, ctx.pending_option_ids)
    if picked and any(norm(name).startswith(norm(short)) for name in gazetteer.names_of(picked)):
        return gazetteer.name(picked, ctx.lang)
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
        return without_planner("未配置 API key")
    try:
        return ask_llm(text, ctx, gazetteer, llm, scene)
    except LLMError as e:
        reason = {"timeout": "超时", "network": "网络错误", "http": "接口报错",
                  "bad_response": "输出不合格式", "not_configured": "未配置 API key"}.get(e.kind, e.kind)
        # What somebody with a new key meets first; the rest of the server's answer is only for the log.
        reason = {"401": "密钥被拒绝", "402": "账户余额不足"}.get(e.detail.partition(" HTTP ")[2][:3], reason)
        return without_planner(reason)
    except Exception as e:  # a bug here must not take the agent down
        return without_planner(ctx.t("内部错误 {name}", name=type(e).__name__))
