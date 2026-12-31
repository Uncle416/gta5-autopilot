"""The agent: dialogue state, plan confirmation, execution over the TCP protocol, and
reactions to game events. See docs/AGENT.md for the behaviour this implements.

Threads: user input (submit), one worker per model call, the game event loop, timers.
All shared state is guarded by self._lock. Model calls run outside the lock, and their
results are applied only if no newer user input arrived in the meantime (self._epoch).
"""
import json
import math
import os
import random
import sys
import threading
import time

from .language import language, speaker
from .perception import SceneTurn
from .roam import BATCH, Laps, RoadMap, xyz
from .spatial import describe, snapshot
from .nlu import Context, Decision, ENDLESS, interpret, local_rule, not_measured, queue_token, ROAM_STOPS, spell_out, STYLES

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
from gta_client import GameClient, GameConnectionError, NoAck  # noqa: E402

ERROR_TEXT = {
    "no_vehicle": "你现在不在车里。",
    "player_dead": "角色当前不可用（死亡或正在重生）。",
    "empty_queue": "行程是空的。",
    "invalid_state": "当前状态下不能这样做。",
    "stale_mission": "游戏里的任务已经变了，我的信息过期了。",
    "stale_stop": "车已经不是在去那一站的路上了。",
    "invalid_stop": "有站点的坐标不合法，游戏拒绝了这条路线。",
    "invalid_route": "游戏拒绝了这条路线。",
}
BLOCK_TEXT = {
    "no_vehicle": "你下车了，导航已暂停，行程保留。回到车上会自动继续。",
    "vehicle_destroyed": "车辆已损毁，导航已暂停，行程保留。换一辆车上车后会自动继续。",
    "player_dead": "角色死亡，导航已暂停，行程保留。",
}

NO_POSITION = "游戏还在加载，暂时不知道你在哪，过一会儿再说一次。行程没有改动。"
IN_SIGHT_M = 150            # a car stuck this close to a place may still get a picture of it
MORE_STOPS = 3              # added at a time on a long random drive; few, because the car learns new roads on the way
SILENT_S = 5.0              # without a heartbeat this long the game is paused, and its last state is out of date
SURVEY_S = 1.0              # pause between two questions about the roads around the car


class Agent:
    def __init__(self, gazetteer, llm, say, host="127.0.0.1", port=21556, log_path=None,
                 allow_unverified=False, confirm=True, auto_continue=True, dwell_s=3.0,
                 max_auto_retry=1, async_llm=True, reconnect=True, ack_timeout=3.0, game_input=False,
                 preview_places=False, vision=None, roads=None, lang="zh", survey=None, about=None, protect=None):
        self.lang = lang                # what the user reads; follows the language they write in
        self._lang_fixed = False        # they asked for a language by name, so stop following
        self.vision = vision
        self.about = about or {}        # more to tell the Num6 window when registering, see background.py
        self.roads = roads or RoadMap()         # where a drive without a destination can stop
        self._roam_number = 0
        self._optional = set()          # stops the agent chose itself; one that cannot be reached is skipped
        self.protect = protect          # test drives without damage: True, False, or None for what the plugin's settings say
        self.survey = survey            # photographs places nobody has checked; None without pictures
        self._surveying = False         # the current trip visits such places
        self._roam_until = None         # a long random drive: keep adding stops until this time
        self._halted_at = None          # since when that drive has been standing at a stop or stuck
        self._hold = False              # the user wants to stand: do not go on before they say so
        self._scene_memory = None
        self._num6_retry_at = None
        self._stop_key = None           # the key next to numpad 2, as the plugin names it; None from older plugins
        self.game_input = game_input
        self.preview_places = preview_places
        self._input_client = None
        self._from_game = False
        self._answering = False
        self.gaz = gazetteer
        self.llm = llm
        self._say_cb = say
        self.host, self.port, self.log_path = host, port, log_path
        self.allow_unverified = allow_unverified
        self.confirm = confirm
        self.auto_continue = auto_continue
        self.dwell_s = dwell_s
        self.max_auto_retry = max_auto_retry
        self._laps = Laps()
        self._led = None                # the stop to which the car follows the GPS line because it drove in circles
        self.async_llm = async_llm
        self.reconnect = reconnect
        self.ack_timeout = ack_timeout

        self._lock = threading.RLock()
        self._epoch = 0                 # bumped on every user input; stale model results are dropped
        self._closed = False
        self._stop = threading.Event()
        self._connect_lock = threading.Lock()
        self._retrying = False
        self._probe = None
        self.client = None
        self.mission_id = None          # the mission this agent started most recently
        self._mission_counter = 0
        self._pending = None            # None | {"kind": "confirm", "plan": {...}} |
                                        # {"kind": "clarify", "question", "option_ids", "drive_style"}
        self._history = []              # [(role, text)]
        self._scope = ""                # user turns of the request that is still being clarified
        self._unconfirmed = None        # mission id sent without receiving an ack
        self._paused_notice_at = 0.0

    # ------------------------------------------------------------------
    # output
    # ------------------------------------------------------------------
    @property
    def t(self):
        return speaker(self.lang)

    def _speak(self, lang):
        if lang == self.lang:
            return
        self.lang = lang
        client = self._input_client
        if client and client is self.client and client.connected:
            try:    # nothing to show, but the Num6 window relabels its buttons
                client.send_raw(json.dumps({"type": "agent_reply", "text": "", "lang": lang}))
            except GameConnectionError:
                pass        # handled as a disconnect by the event loop

    def _name(self, stop, unknown="?"):
        """A stop of the game's queue in the user's language. Points set on the map only have the game's name."""
        known = self.gaz.get((stop or {}).get("id"))
        return self.gaz.name(known["id"], self.lang) if known else (stop or {}).get("name", unknown)

    def _error(self, ack):
        error = str(ack.get("error"))
        return self.t(ERROR_TEXT.get(error, error))

    def _say(self, text, remember=True):
        text = (text or "").strip()     # an English sentence that usually follows another one starts with a space
        if not text:
            return
        if remember:
            self._remember("assistant", text)
        try:
            self._say_cb(text)
            if not self._from_game:
                self._note(type="say", text=text)
            client = self._input_client
            if self._from_game and client and client is self.client and client.connected:
                phase = (self._pending or {}).get("kind", "done") if self._answering else "notice"
                client.send_raw(json.dumps({"type": "agent_reply", "text": text, "phase": phase, "lang": self.lang},
                                           ensure_ascii=False))
        except Exception:
            pass

    def notice(self, sentence, **values):
        """Something the user should know although they did not ask. For other threads."""
        with self._lock:
            self._say(self.t(sentence, **values), remember=False)

    def _remember(self, role, text):
        self._history.append((role, text))
        del self._history[:-10]

    def _note(self, **fields):
        """Terminal dialogue and look decisions go to the session log. Num6 traffic is there already."""
        if self.client:
            self.client.note(**fields)

    # ------------------------------------------------------------------
    # connection
    # ------------------------------------------------------------------
    def connect(self):
        return self._connect_once(probe=False)

    def _register(self, client):
        """Receive what is typed into the Num6 window. The window shows its buttons in the given language."""
        client.send_raw(json.dumps({"type": "register_agent", "id": "num6", "lang": self.lang, "vision": bool(self.vision),
                                    **self.about}, ensure_ascii=False))

    def _connect_once(self, probe):
        # Keep probes private. Only a healthy session may consume game events.
        with self._connect_lock:
            with self._lock:
                if self._closed:
                    return False
                if self.client and self.client.connected:
                    return True
                if self.client:
                    self._detach()
            candidate = GameClient(self.host, self.port, log_path=self.log_path)
            installed = False
            try:
                candidate.connect()
                with self._lock:
                    if self._closed:
                        return False
                    self._probe = candidate
                if probe:
                    ack = candidate.request("get_state", timeout=self.ack_timeout)
                    state = ack.get("state")
                    if not ack.get("ok") or not isinstance(state, dict) or not state.get("nav"):
                        return False
                with self._lock:
                    if self._closed or not candidate.connected:
                        return False
                    if self.game_input:
                        self._register(candidate)
                    self._num6_retry_at = None
                    self.client = candidate
                    self._probe = None
                    installed = True
                    threading.Thread(target=self._event_loop, args=(candidate,),
                                     name="agent-events", daemon=True).start()
                    threading.Thread(target=self._survey, args=(candidate,), name="agent-survey", daemon=True).start()
                    if probe:
                        self._say(self.t("已重新连上游戏。") + self._describe_state(state) + self._mission_drift(state))
                    return True
            except (GameConnectionError, NoAck):
                return False
            finally:
                if not installed:
                    with self._lock:
                        self._probe = None
                    candidate.close()

    def _survey(self, client):
        """Keep asking the game for roads around the car, beside the conversation. The logs keep the answers."""
        while not client.last_state:        # no heartbeat while the game is paused
            if self._stop.wait(.2) or not client.connected:
                return
        with self._lock:                    # after a restart the game has forgotten it
            if client is self.client and self.protect is not None and (self.protect or client.last_state.get("protection")):
                self._protection(self.protect)
        while not self._stop.wait(SURVEY_S) and client.connected:
            with self._lock:
                self.roads.learn(client.last_state)
                places = self.roads.unknown()[:BATCH]
            if not places:
                continue
            try:
                ack = client.request("find_roads", timeout=30, places=[{"x": x, "y": y} for x, y in places])
            except NoAck:
                continue                    # paused: ask again
            except GameConnectionError:
                return
            if not ack.get("ok"):
                return                      # an older plugin: random drives keep to the roads known from earlier ones
            with self._lock:
                self.roads.learn(ack)

    def _detach(self):
        # Caller holds _lock. Invalidate old confirmations and late model replies.
        client, self.client = self.client, None
        self._scene_memory = None
        self._input_client = None
        self._from_game = False
        self._epoch += 1
        self._pending = None
        self._scope = ""
        if client:
            client.close()

    def close(self):
        self._stop.set()
        with self._lock:
            self._closed = True
            self._detach()
            if self._probe:
                self._probe.close()

    def _request(self, type_, **fields):
        """Returns (ack, None) or (None, problem_text). Never raises."""
        client = self.client
        if client is None or not client.connected:
            return None, self.t("连不上游戏（mod 没在运行，或连接断了）。指令没有发出。")
        try:
            return client.request(type_, timeout=self.ack_timeout, **fields), None
        except NoAck:
            return None, self.t("指令已发出，但游戏没有回执（可能暂停了或开着地图）。我不确定它是否生效。")
        except GameConnectionError:
            return None, self.t("和游戏的连接断了，这条指令的结果未知。")

    def _game_state(self):
        ack, problem = self._request("get_state")
        if ack is None:
            return None, problem
        return ack.get("state") or {}, None

    def start_reconnect(self):
        with self._lock:
            if self._closed or self._retrying or not self.reconnect or self.client is not None:
                return
            self._retrying = True
            threading.Thread(target=self._reconnect_loop, name="agent-reconnect", daemon=True).start()

    def _reconnect_loop(self):
        delay = 1.0
        try:
            while not self._stop.wait(delay):
                if self._connect_once(probe=True):
                    return
                delay = min(delay * 2, 15.0)
        finally:
            with self._lock:
                self._retrying = False
                # A brand new session may disconnect before this worker returns.
                if not self._closed and self.client is None:
                    self.start_reconnect()

    def _mission_drift(self, state):
        if self.mission_id and state.get("mission_id") != self.mission_id and state.get("nav") != "idle":
            return self.t(" 注意：游戏里现在跑的不是我上次下发的行程，以游戏里的为准。")
        return ""

    # ------------------------------------------------------------------
    # user input
    # ------------------------------------------------------------------
    def submit(self, text, *, from_game=False):
        """Handle one user utterance. Returns immediately when the model is needed (async_llm)."""
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            self._from_game = from_game
            if not from_game:
                self._note(type="user_input", text=text)
            self._epoch += 1
            epoch = self._epoch
            if not self._lang_fixed and not self.gaz.is_name(text):     # "Maze Bank" does not tell the language
                self._speak(language(text, self.lang))
            ctx = self._context()
            # Rules first, under the lock: "停下" must never wait for a model.
            decision = local_rule(text, ctx)
            text = spell_out(text, ctx, self.gaz)   # later turns must still know what "2" was
            self._remember("user", text)
            if decision is not None:
                self._apply(decision, text)
                return
        if self.async_llm:
            threading.Thread(target=self._think, args=(text, ctx, epoch), name="agent-llm", daemon=True).start()
        else:
            self._think(text, ctx, epoch)

    def _think(self, text, ctx, epoch):
        def current():
            with self._lock:
                return not self._closed and self._epoch == epoch
        scene = SceneTurn(text, ctx, self.gaz, self.llm, self.vision, self._scene_memory, current,
                          self._surroundings)
        decision = interpret(text, ctx, self.gaz, self.llm, scene)
        with self._lock:
            if not current():
                return
            if scene.trigger or scene.early:
                self._note(type="look", trigger=scene.trigger or "unused", seen=bool(scene.observation),
                           measured=bool(scene.facts), early=bool(scene.early))
            if scene.observation:
                self._scene_memory = scene.observation
            self._apply(decision, text)
            if decision.source == "vision":
                # Close the turn without keeping the stale scene, or the model answers it again next time.
                self._remember("assistant", self.t("（这句已根据当时的画面处理完。）"))

    def _surroundings(self):
        """Measured traffic for a scene answer, or None. Read-only, and never worth failing a turn for."""
        client = self.client
        if client is None or not client.connected:
            return None
        try:
            text = describe(snapshot(client, timeout=1.0))
            return text + ("\n本车正停在红灯前。" if (client.last_state or {}).get("at_light") else "")
        except (GameConnectionError, NoAck, ValueError, KeyError, TypeError):
            return None     # older plugin, rate limit, paused game

    def _context(self):
        client = self.client
        state = client.last_state if client else None
        if state is None and client is not None and client.connected:
            state, _ = self._game_state()       # no heartbeat seen yet
        state = state or {}
        pending = self._pending or {}
        return Context(
            nav=state.get("nav", "idle"),
            drive_style=state.get("drive_style", "standard"),
            queue=list(state.get("queue") or []),
            history=list(self._history),
            pending=pending.get("kind"),
            # Stops of a plan the user is looking at are as settled as an answered question.
            pending_option_ids=list(pending.get("option_ids") or pending.get("plan", {}).get("new") or []),
            scope_text=self._scope,
            unavailable_ids={pid for pid in self.gaz.places if not self._can_drive_to(pid)},
            lang=self.lang,
        )

    def _can_drive_to(self, pid):
        """Placeholder coordinates are never used; reference ones only if the user allowed trial drives."""
        place = self.gaz.get(pid) or {}
        return bool(self.allow_unverified or place.get("verified") or (self.preview_places and place.get("approximate")))

    # ------------------------------------------------------------------
    # decisions
    # ------------------------------------------------------------------
    def _apply(self, d, text):
        self._answering = True
        try:
            self._apply_decision(d, text)
        finally:
            self._answering = False

    def _apply_decision(self, d, text):
        if d.kind.startswith("confirm_") and (self._pending or {}).get("kind") != "confirm":
            self._say(self.t("刚才的方案已经失效，请重新说一次。"))     # e.g. the game cancelled it meanwhile
            return
        if d.kind == "confirm_unsure":
            self._say(self.t("我不确定你是不是同意，方案还没有执行。回复「好」执行，「不」放弃，也可以直接说新的要求。"))
            return
        if d.kind == "confirm_yes":
            self._execute(self._pending["plan"])
            return
        if d.kind == "confirm_no":
            plan = self._pending["plan"]
            self._pending = None
            self._scope = ""
            # Answer what was turned down: talk of the trip is out of place after a question about speed.
            if plan["mode"] == "style":
                self._say(self.t("好，不换了，还是{style}。", style=self.t(STYLES[self._context().drive_style])))
            elif plan.get("old"):
                self._say(self.t("好，已放弃这次改动，原行程不变。"))
            else:
                self._say(self.t("好，那先不出发。"))
            return
        if d.kind == "language":
            self._speak(d.text)
            self._lang_fixed = True
            d = Decision("say", text=self.t("好，之后都用中文回答。"))

        waiting = self._pending or {}
        if d.kind in ("say", "failed") or d.kind == "control" and d.action in ("status", "pull_over", "protect", "unprotect"):
            # Small talk or a question in between. What was being arranged stays open, and the user is told so.
            if d.kind == "control":
                self._control(d.action)
            else:
                self._say(d.text, remember=d.source != "vision")
            if not waiting:
                self._scope = ""
            elif waiting["kind"] == "confirm":
                self._say(self.t("刚才的方案还没有执行。回复「好」执行，「不」放弃。"))
            else:
                self._say(self.t("刚才的问题还等你回答：") + "\n" + waiting["question"])
            return
        if d.kind == "style" and self._add_style(d, waiting):
            return

        # Anything else replaces a pending confirmation: an unconfirmed plan is never executed later.
        if waiting.get("kind") == "confirm":
            self._scope = ""
        self._pending = None
        style = d.drive_style or (waiting.get("drive_style") if d.kind in ("clarify", "route") else None)
        if d.kind == "clarify":
            # Another question of the same request. Name what the last answer settled, so it is not asked again.
            options = waiting.get("option_ids") or []
            settled = {*(d.stops or []), self.gaz.pick(text, options)} - {None}
            names = (self.gaz.name(pid, self.lang) for pid in settled)
            self._scope = "" if d.source == "vision" else "\n".join([self._scope, text, *names]).strip()
            question = d.question
            if d.option_ids:
                question += "\n" + "\n".join(f"  {i + 1}. {self.gaz.name(pid, self.lang)}"
                                             for i, pid in enumerate(d.option_ids))
            self._pending = {"kind": "clarify", "question": question, "option_ids": list(d.option_ids or []),
                             "drive_style": style}
            self._say(question, remember=d.source != "vision")
        elif d.kind == "control":
            self._scope = ""
            self._control(d.action)
        elif d.kind == "style":
            self._offer_style(d.drive_style, d.notes)
        elif d.kind == "route":
            d.drive_style = style
            self._propose(d)
        elif d.kind == "roam":
            self._scope = ""
            self._roam(d)
        elif d.kind == "survey":
            self._scope = ""
            self._start_survey()

    def _roam(self, d):
        """The user has no destination: pick stops at random and offer them like any other trip."""
        state, problem = self._game_state()
        t = self.t
        if state is None:
            self._say(problem + t(" 行程没有改动。"))
            return
        if not state.get("pos"):
            self._say(t(NO_POSITION))
            return
        stops = self._random_stops([state["pos"][k] for k in "xyz"], state.get("queue"), d.count)
        if not stops:
            self._say(t("附近没有我认识的路边点，暂时没法随机选站。行程没有改动。"))
            return
        note = t("我随机选了 {count} 站，到站后自动继续；开不到的站重试一次后跳过", count=len(stops))
        if d.minutes:
            if d.minutes >= ENDLESS:
                until = t("直到你说「停下」")
            else:
                hours = f"{d.minutes / 60:.1f}".removesuffix(".0")
                length = t("{hours} 小时", hours=hours) if d.minutes >= 60 else t("{minutes} 分钟", minutes=d.minutes)
                until = t("共约 {length}，说「停下」可以提前结束", length=length)
            note = t("先随机选 {count} 站，没去过的地方优先，快跑完时自动接着选，{until}；"
                     "开不到的站重试一次，再不行就把车挪回路上并跳过",
                     count=len(stops), until=until)
        self._propose(Decision("route", stops=stops, minutes=d.minutes, drive_style=d.drive_style, source="roam",
                               notes=[note]))

    def _start_survey(self):
        """Offer a trip to the places whose coordinates nobody has checked."""
        t = self.t
        if self.survey is None:
            self._say(t("检查地点要拍画面，要用 Start-Vision.cmd 启动助手再说一次（安装包里不带）。行程没有改动。"))
            return
        state, problem = self._game_state()
        if state is None:
            self._say(problem + t(" 行程没有改动。"))
            return
        if not state.get("pos"):
            self._say(t(NO_POSITION))
            return
        stops = self._unchecked([state["pos"][k] for k in "xyz"], (), ROAM_STOPS)
        if not stops:
            self._say(t("没有剩下要检查的地点了：都验证过，或者已经拍过图。行程没有改动。"))
            return
        left = len(self._unchecked((0, 0, 0), (), None))
        self._propose(Decision("route", stops=stops, minutes=ENDLESS, source="survey", notes=[
            t("还有 {count} 个地点的坐标没人检查过，我从近的开始去，到点后镜头转一圈拍四张图，只存本地。"
              "坐标可能不准；开不到的站重试一次，再不行就把车挪回路上并跳过。说「停下」可以提前结束", count=left)]))

    def _unchecked(self, here, queue, count):
        """Ids of the next places to photograph: always the nearest one to the last."""
        queued = {s.get("id") for s in queue}
        todo = {pid: xyz(p) for pid, p in self.gaz.places.items() if not p.get("verified")
                and pid not in queued and not self.survey.has(p)}
        stops, here = [], tuple(here)
        while todo and (count is None or len(stops) < count):
            stops.append(min(todo, key=lambda pid: math.dist(todo[pid][:2], here[:2])))
            here = todo.pop(stops[-1])
        return stops

    def _photograph(self, pid):
        """In the background: it takes some seconds, and "stop" must not wait for it."""
        client, place = self.client, self.gaz.get(pid)

        def work():
            count = self.survey.photograph(client, place)
            with self._lock:
                if not self._closed:
                    name = self.gaz.name(pid, self.lang)
                    self._say(self.t("已拍下{place}，{count} 张。", place=name, count=count) if count else
                              self.t("没能拍下{place}。", place=name))
        threading.Thread(target=work, name="agent-survey", daemon=True).start()

    def _random_stops(self, here, queue, count):
        """Ids of up to `count` stops, chosen by the road map. New points join the place table."""
        queued = {s.get("id") for s in queue or []}
        shops = {xyz(p): pid for pid, p in self.gaz.places.items()
                 if self._can_drive_to(pid) and pid not in queued and p.get("category") != "随机"}
        # Forget the points of earlier drives, except those the car is still heading for.
        places = {pid: p for pid, p in self.gaz.places.items() if p.get("category") != "随机" or pid in queued}
        stops = []
        for point in self.roads.choose(here, shops, count, random):
            pid = shops.get(point)
            if pid is None:
                self._roam_number += 1
                pid = f"roam{self._roam_number}"
                places[pid] = dict(zip("xyz", point), id=pid, name=f"随机点{self._roam_number}",
                                   en=f"Random stop {self._roam_number}", aliases=[], category="随机", verified=True)
            stops.append(pid)
        self.gaz.places = places        # replaced as a whole: a model call may be reading the old table
        return stops

    def _roam_on(self, last):
        """The last stop of a long random drive is coming up: add the next ones now, so the trip never ends."""
        if time.monotonic() >= self._roam_until:
            self._roam_until = None
            self._say(self.t("时间到了，这是最后一站。"))
            return
        here = [last[k] for k in "xyz"]
        stops = self._unchecked(here, [last], MORE_STOPS) if self._surveying else self._random_stops(here, [last], MORE_STOPS)
        if self._surveying and not stops:
            self._roam_until = None
            self._say(self.t("要检查的地点都安排完了，这是最后一站。"))
            return
        ack, problem = (None, self.t("附近没有我认识的路边点。")) if not stops else self._request(
            "set_route", mode="append", autostart=True, mission_id=self.mission_id,
            stops=[self.gaz.stop(s, self.lang) for s in stops])
        if ack and ack.get("ok"):
            self._optional |= set(stops)
            self._say(self.t("接着去下 {count} 个没检查过的地点。", count=len(stops)) if self._surveying else
                      self.t("接着随机选了 {count} 站。", count=len(stops))
                      + self.t("到现在跑过 {count} 格地图，每格 500 米见方。", count=len(self.roads.seen)))
        else:       # tried again at the next event of this last leg, if there is one
            self._say(self.t("没能接上下一批随机站。") + (problem or self._error(ack)))

    def _add_style(self, d, waiting):
        """"开快点" while a trip is still being arranged belongs to that trip. False if there is none."""
        notes = "".join(note + "\n" for note in d.notes)
        if waiting.get("kind") == "clarify":
            waiting["drive_style"] = d.drive_style
            self._say(notes + self.t("好，路线定下来后一起换成{style}。", style=self.t(STYLES[d.drive_style]))
                      + self.t("刚才的问题还等你回答：") + "\n" + waiting["question"])
            return True
        plan = waiting.get("plan") or {}
        if "summary" not in plan:
            return False
        self._ask(dict(plan, drive_style=d.drive_style), notes)
        return True

    def _ask(self, plan, notes=""):
        """Offer a trip. Nothing happens before the user agrees."""
        self._pending = {"kind": "confirm", "plan": plan}
        style, t = plan.get("drive_style"), self.t
        manner = ("\n" + t("驾驶风格：") + t(STYLES[style]) if style else
                  "\n" + t("沿用狂野模式（不等红灯）") if plan["wild_now"] else "")
        self._say(notes + plan["summary"] + manner + "\n" + t("确认吗？（好 / 不）"))

    def _offer_style(self, style, notes=None):
        self._scope = ""
        t, state = self.t, (self.client and self.client.last_state) or {}
        if state.get("drive_style") == style:       # "faster" at the top of what is offered without asking for it by name
            more = {"comfort": t("这是最慢的一档。"), "wild": t("这是最快的一档。"),
                    "sport": t("再快只有狂野 180 km/h，不等红灯，想要就说“狂野模式”。")}.get(style, "")
            self._say(t("现在已经是{style}。", style=t(STYLES[style])) + more)
            return
        self._pending = {"kind":"confirm", "plan":{"mode":"style", "drive_style":style}}
        question = (t("切换为{style}，保留原路线。确认吗？（好 / 不）", style=t(STYLES[style])) if state.get("queue") else
                    t("切换为{style}。确认吗？（好 / 不）", style=t(STYLES[style])))
        # Notes describe a past scene. Keep them out of the history, like other visual replies.
        self._say("\n".join([*(notes or []), question]), remember=not notes)

    def _propose(self, d):
        state, problem = self._game_state()
        t = self.t
        if state is None:
            self._say(problem + t(" 行程没有改动。"))
            return
        old = list(state.get("queue") or [])
        old_tokens = [queue_token(i, s) for i, s in enumerate(old)]
        new = list(d.stops)
        active = state.get("nav") != "idle"

        places = [p for p in dict.fromkeys(new) if not p.startswith("@")]
        refused = [p for p in places if not self._can_drive_to(p) and d.source != "survey"]
        if refused:
            self._say(not_measured(refused, self.gaz, t))
            self._scope = ""
            return
        preview = [p for p in places if d.source != "survey" and self.preview_places and not self.gaz.get(p).get("verified")
                   and self.gaz.get(p).get("approximate")]

        def label(token):
            if token.startswith("@"):
                idx = int(token[1:]) - 1
                return self._name(old[idx], token) if 0 <= idx < len(old) else token
            return self.gaz.name(token, self.lang)

        def labels(tokens):
            return t("、").join(label(token) for token in tokens)

        route_text = " → ".join(label(token) for token in new)
        if new == old_tokens and d.drive_style:
            return self._offer_style(d.drive_style)
        if new == old_tokens:
            self._say(t("行程本来就是：{route}，没有变化。", route=route_text))
            self._scope = ""
            return

        if old_tokens and new[:len(old_tokens)] == old_tokens:
            mode = "append"
            added = new[len(old_tokens):]
            summary = t("在末尾追加：{places}。\n行程变为：{route}", places=labels(added), route=route_text)
        else:
            mode = "replace"
            if any(token.startswith("@") for token in new):
                self._say(t("队列里有在地图上选的点，我没有它的坐标，没法在保留它的同时重排行程。"
                            "可以只在末尾追加，或者整体换一条新路线。行程没有改动。"))
                self._scope = ""
                return
            removed = [token for token in old_tokens if token not in new]
            added = [token for token in new if token not in old_tokens]
            if not old_tokens:
                summary = t("路线：{route}", route=route_text)
            else:
                parts = []
                if removed:
                    parts.append(t("去掉：{places}", places=labels(removed)))
                if added:
                    parts.append(t("新增：{places}", places=labels(added)))
                if not removed and not added:
                    parts.append(t("调整了顺序"))
                summary = t("行程改为：{route}\n（{changes}）", route=route_text, changes=t("；").join(parts))
                current = old_tokens[0]
                if active and state.get("nav") == "driving" and new[0] != current:
                    summary += "\n" + t("现在正开往{old}，确认后会立刻改道去{new}。", old=label(current), new=label(new[0]))

        for note in d.notes:
            summary += "\n" + t("注：") + note

        if preview:
            summary += "\n" + t("试导航：{places}。坐标未实测，可能只能到附近。", places=labels(preview))
        plan = {"mode": mode, "new": new, "old": old_tokens, "added": added if mode == "append" else None,
                "drive_style": d.drive_style, "summary": summary, "wild_now": state.get("drive_style") == "wild",
                "optional": set(new) if d.source in ("roam", "survey") else self._optional & set(new),
                "minutes": d.minutes, "survey": d.source == "survey"}
        if preview or self.confirm or d.source == "fallback" or d.drive_style:
            self._ask(plan)
        else:
            self._say(summary)
            self._execute(plan)

    def _execute(self, plan):
        """Send a confirmed plan. On any failure the pending confirmation is kept so the user can retry."""
        state, problem = self._game_state()
        if state is None:
            self._pending = {"kind": "confirm", "plan": plan}
            self._say(problem + self.t(" 这次改动没有生效，连上后回复「确认」可以重发。"))
            return
        style = plan.get("drive_style")
        if style and "drive_style" not in state:
            self._pending = None
            self._say(self.t("当前插件还不支持驾驶风格，请更新插件。行程没有改动。"))
            return
        if plan["mode"] == "style":
            self._pending = None
            ack, err = self._request("set_style", drive_style=style)
            if ack and ack.get("ok") and ack.get("drive_style") == style:
                self._say(self.t("已切换为{style}。", style=self.t(STYLES[style])))
            else:
                self._say(err or self.t("没有确认风格切换成功，请查询状态。"))
            return
        current = [queue_token(i, s) for i, s in enumerate(state.get("queue") or [])]

        if plan["mode"] == "append":
            # Stops may have been reached while the user was deciding; appending is still correct.
            stops = [self.gaz.stop(token, self.lang) for token in plan["added"]]
            fields = {"mode": "append", "autostart": True, "stops": stops}
            if state.get("mission_id"):
                fields["mission_id"] = state["mission_id"]
            sent_mission = state.get("mission_id")
        else:
            # Drop stops that were reached in the meantime, so they are not driven twice.
            visited = [token for token in plan["old"] if token not in current]
            new = [token for token in plan["new"] if token not in visited]
            if not new:
                self._pending = None
                self._say(self.t("这些站点在你确认之前都已经到过了，行程不需要再改。"))
                return
            self._mission_counter += 1
            sent_mission = f"a{int(time.time())}-{self._mission_counter}"
            fields = {"mode": "replace", "autostart": True, "mission_id": sent_mission,
                      "stops": [self.gaz.stop(token, self.lang) for token in new]}

        if style:
            fields["drive_style"] = style
        ack, problem = self._request("set_route", **fields)
        if ack is None:
            self._pending = {"kind": "confirm", "plan": plan}
            self._unconfirmed = sent_mission
            self._say(problem + self.t(" 说「状态」可以让我核对；需要的话回复「确认」重发。"))
            return
        if not ack.get("ok"):
            err = ack.get("error")
            if err in ("no_vehicle", "player_dead"):
                self._pending = {"kind": "confirm", "plan": plan, "agreed": True}
                self._say(self._error(ack) + self.t(" 行程没有改动。上车后回复「确认」，我再下发。"))
            else:
                self._pending = None
                self._scope = ""
                self._say(self.t("游戏拒绝了这次改动：{error}（{message}）行程没有改动。", error=self._error(ack),
                                 message=ack.get("message", "")))
            return

        self._pending = None
        self._scope = ""
        if plan["mode"] == "replace":
            self._optional = plan["optional"]
            self._surveying = plan["survey"]
            self._roam_until = time.monotonic() + plan["minutes"] * 60 if plan["minutes"] else None
        self._unconfirmed = None
        self.mission_id = ack.get("mission_id") or sent_mission
        self._say(self.t("好的，已下发。" if plan["mode"] == "replace" else "好的，已追加。"))

    def _stop_keys(self):
        """The keys that stop the car without the assistant."""
        return self.t(" {key} 或小键盘 2", key=self._stop_key) if self._stop_key else self.t("小键盘 2")

    def _control(self, action):
        if action == "status":
            state, problem = self._game_state()
            label = STYLES.get((state or {}).get("drive_style"))
            self._say(problem if state is None else self._describe_state(state) + self._mission_drift(state)
                      + (self.t(" 当前风格：") + self.t(label) if label else "")
                      + (self.t(" 测试保护开着。") if (state or {}).get("protection") else ""))
            return
        if action in ("protect", "unprotect"):
            self._protection(action == "protect")
            return
        if action == "stop":
            ack, problem = self._request("stop")
            if ack is None:
                self._say(problem + self.t(" 如果车还在走，请直接按{keys} 停车。", keys=self._stop_keys()))
            elif ack.get("ok"):
                self._hold = False
                self._say(self.t("已停止，行程已清空。"))
            else:
                self._say(self.t("停止指令被拒绝：{error}。请按{keys} 停车。", error=ack.get("error"), keys=self._stop_keys()))
            return

        ack, problem = self._request(action)
        if ack is None:
            self._say(problem)
            return
        if action == "pull_over":
            self._pulling_over(ack)
            return
        if ack.get("ok") and self._hold and action == "continue":
            self._hold = False
            self._say(self.t("好，继续走。"))
            return
        if ack.get("ok"):
            self._say(self.t({"continue": "好，继续前往下一站。", "retry": "好，再试一次。", "skip": "好，跳过这一站。"}[action]))
            return
        err = ack.get("error")
        if err == "invalid_state":
            hint = self.t({"continue": "现在没有停在中途站等待，所以没有可以「继续」的。",
                           "retry": "现在没有卡住，不需要重试。"}.get(action, ERROR_TEXT[err]))
            self._say(hint + self.t("（当前状态：{nav}）", nav=ack.get("nav")))
        else:
            self._say(self._error(ack))

    def _protection(self, on):
        ack, problem = self._request("set_protection", on=on)
        if ack and ack.get("ok"):
            self.protect = on
            self._say(self.t("测试保护已开：你和车不会受伤，不会被拉下车，车也不会撞坏，警察不追。只在自动驾驶时有效。" if on else "测试保护已关。"))
        elif ack and ack.get("error") == "unknown_type":
            self._say(self.t("当前插件还不能这样开关测试保护，请更新插件。"))
        else:
            self._say(self.t("测试保护没有设置成。") + (problem or self._error(ack)))

    def _pulling_over(self, ack):
        nav, t = ack.get("nav"), self.t
        if ack.get("ok"):
            self._hold = True
            self._say(t("好，先停在这里，行程保留。" if nav == "waiting" else "好，我在前面找地方靠边停，行程保留。想马上停车就按{keys}，行程会清空。",
                        keys=self._stop_keys()))
        elif ack.get("error") == "unknown_type":
            self._say(t("当前插件还不会靠边停车，请更新插件。行程没有改动。说「停下」可以马上停车，但会清空行程。"))
        elif ack.get("error") == "invalid_state":
            self._say(t("车已经靠边停着了。说「继续」接着走。" if nav == "parked" else
                        "现在没有在自动驾驶，不用靠边停。" if nav in ("idle", "driving") else
                        "车现在卡住停着，不用靠边停。可以说「重试」「跳过」或「停下」。"))
        else:
            self._say(self._error(ack))

    def _describe_state(self, state):
        nav, t = state.get("nav", "idle"), self.t
        names = [self._name(s) for s in state.get("queue") or []]
        cur = state.get("current") or {}
        stop, dist = self._name(cur), cur.get("dist_m")
        if state.get("blocked"):
            return self._blocked_text(state["blocked"])
        if nav == "idle":
            return t("当前没有在导航。") + (t("已装载但未出发的行程：{route}。", route=" → ".join(names)) if names else "")
        rest = t("之后：{route}。", route=" → ".join(names[1:])) if len(names) > 1 else t("这是最后一站。")
        left = t("，还有约 {metres} 米", metres=f"{dist:.0f}") if isinstance(dist, (int, float)) else ""
        if nav == "parked":
            return t("已靠边停着，目标是{stop}{left}。说「继续」接着走。", stop=stop, left=left) + rest
        if nav == "driving":
            return (t("正在找地方靠边停。") if state.get("pulling_over") else "") + t("正在前往{stop}{left}。" if state.get("autopilot", True) else
                     "导航被游戏内热键暂停了，目标是{stop}{left}。", stop=stop, left=left) + rest
        if nav == "waiting":
            return t("已停在中途站，下一站是{stop}。", stop=stop) + rest
        if nav == "stuck":
            return t("卡在去{stop}的路上{left}。", stop=stop, left=left) + t("可以说「重试」「跳过」或「停下」。")
        return t("状态：{nav}", nav=nav)

    def _blocked_text(self, reason):
        known = BLOCK_TEXT.get(reason)
        return self.t(known) if known else self.t("导航已暂停：{reason}", reason=reason)

    # ------------------------------------------------------------------
    # game events
    # ------------------------------------------------------------------
    def _event_loop(self, client):
        while not self._closed:
            ev = client.next_event(timeout=1.0)
            try:
                with self._lock:
                    if self._closed or client is not self.client:
                        return
                    if (self._num6_retry_at is not None and client.connected
                            and time.monotonic() >= self._num6_retry_at):
                        self._num6_retry_at = time.monotonic() + 5
                        try:
                            self._register(client)
                        except GameConnectionError:
                            pass    # the socket is closed now; handled as a disconnect below
                    if ev is None:
                        if client.connected:
                            self._check_heartbeat(client)
                            state = client.last_state or {}
                            if time.monotonic() - (client.last_state_at or 0) > SILENT_S:
                                self._halted_at = None      # an order now would wait in the game and come too late
                                continue
                            self.roads.learn(state)
                            self._keep_roaming(state)
                            self._leave_circle(state)
                            continue
                        ev = {"type": "event", "event": "disconnected"}
                    self._on_event(ev, client)
            except Exception as e:  # never let one bad event kill the loop
                self._say(self.t("（处理游戏事件时出错：{error}）", error=f"{type(e).__name__}: {e}"), remember=False)
            if ev and ev.get("event") == "disconnected":
                return

    def _keep_roaming(self, state):
        """Nobody watches a long drive, so a lost command or event must not end it."""
        halted = {"waiting": "continue", "stuck": "skip"}.get(state.get("nav"))
        if not (self._roam_until and halted and not self._hold and state.get("mission_id") == self.mission_id):
            self._halted_at = None
            return
        self._halted_at = self._halted_at or time.monotonic()
        if time.monotonic() - self._halted_at > self.dwell_s + 30:
            self._halted_at = None
            self._say(self.t("车停了一会儿没有继续，我再发一次指令。"))
            if halted == "skip":
                self._skip(state.get("current"), rescue=True)
            else:
                self._request(halted, mission_id=self.mission_id)

    def _leave_circle(self, state):
        """The plugin only notices a car that stands still, not one that drives round and round."""
        if state.get("mission_id") != self.mission_id or not self._laps.again(state):
            return
        if not state.get("gps_follow"):
            ack, _ = self._request("follow_gps", mission_id=self.mission_id)
            if ack and ack.get("ok"):
                self._led = state["current"]["id"]
                self._say(self.t("车在去{stop}的路上兜圈，我让它沿着地图上的紫色导航线开。", stop=self._name(state["current"])))
            # Only an older plugin cannot do it at all. No answer or a refusal means that something changed just now.
            if not ack or ack.get("error") != "unknown_type":
                return
        self._give_up(state["current"])

    def get_free(self, state, see):
        """The screen shows that something fixed blocks the way. Returns what the game does about it, or why nothing."""
        with self._lock:
            if self._closed:
                return "closed"
            ack, _ = self._request("get_free", mission_id=state.get("mission_id"), stop_id=(state.get("current") or {}).get("id"))
            if not ack or not ack.get("ok"):
                return ack.get("error") if ack else "no_answer"
            what = f"（{see}）" if see and self.lang == "zh" else ""     # the model answers in Chinese
            if ack["how"] == "reverse":
                self._say(self.t("前面过不去{what}。我倒点车，沿导航线换条路走。", what=what))
            elif ack["how"] == "line":
                self._say(self.t("前面过不去{what}，后面也没地方倒车。我让司机沿导航线换条路走。", what=what))
            return ack["how"]       # after "stuck", the event of that name says the rest

    def _give_up(self, stop):
        t = self.t
        if stop["id"] not in self._optional:
            self._say(t("车在去{stop}的路上一直兜圈，可能开不到。你可以说「跳过」或「停下」。", stop=self._name(stop)))
            return
        self._say(t("车在去{stop}的路上一直兜圈，开不到。这不是你点名的站，我跳过它。", stop=self._name(stop)))
        self._skip(stop)

    def _skip(self, stop, **fields):
        """Skip a stop without being asked to. The game refuses if the car is on its way to another one by now."""
        ack, problem = self._request("skip", mission_id=self.mission_id, stop_id=(stop or {}).get("id"), **fields)
        if ack is None or not ack.get("ok") and ack.get("error") not in ("stale_stop", "stale_mission"):
            self._say(self.t("没能跳过。") + (problem or self._error(ack)) + self.t(" 可以说「重试」「跳过」或「停下」。"))

    def _check_heartbeat(self, client):
        """Heartbeat silence with the socket still up means the script thread is not ticking."""
        last = client.last_state_at
        st = client.last_state or {}
        if last is None or st.get("nav") in (None, "idle"):
            return
        silent = time.monotonic() - last
        if silent > 8 and time.monotonic() - self._paused_notice_at > 60:
            self._paused_notice_at = time.monotonic()
            self._say(self.t("有一会儿没收到游戏的状态了：游戏可能暂停了或开着地图，期间导航不会推进。"), remember=False)

    def _on_num6_event(self, name, ev, client):
        if name == "_orphan_ack":
            ack = ev.get("ack") or {}
            if ack.get("id") == "num6":
                self._input_client = client if ack.get("ok") else None
                if not self._input_client and ack.get("error") == "agent_busy":
                    if self._num6_retry_at is None:
                        self._say(self.t("Num6 已被占用，请在旧助手终端输入「退出」。本窗口会自动重试。"), remember=False)
                    self._num6_retry_at = time.monotonic() + 5
                else:
                    self._num6_retry_at = None
                    key = ack.get("stop_key")
                    self._stop_key = key if isinstance(key, str) and 0 < len(key) <= 20 else None
                    self._say(self.t("Num6 已连接。" if self._input_client else
                                     "Num6 注册失败，请检查游戏插件版本。"), remember=False)
        elif client is self._input_client and name == "chat_closed":
            if self._from_game:
                self._epoch += 1
                # Closing drops a change nobody agreed to. One that only waits for a car stays: to get into the car, the
                # player has to close the window first.
                if not (self._pending or {}).get("agreed"):
                    self._pending = None
                    self._scope = ""
                self._from_game = False
        elif client is self._input_client:
            text = ev.get("text")
            if isinstance(text, str) and 0 < len(text.strip()) <= 400:
                self.submit(text, from_game=True)

    def _on_event(self, ev, client):
        if self._closed or client is not self.client:
            return
        name = ev.get("event")
        if self.game_input and name in ("_orphan_ack", "user_input", "chat_closed"):
            return self._on_num6_event(name, ev, client)
        mine = ev.get("mission_id") is not None and ev.get("mission_id") == self.mission_id
        stop, t = self._name(ev.get("stop")), self.t

        if name == "disconnected":
            self._detach()
            self._say(t("和游戏的连接断了。车如果正在自动驾驶，会按游戏里的任务继续，但我暂时收不到进展。")
                      + (t("我会自动重连。") if self.reconnect else ""))
            self.start_reconnect()
            return

        if self._unconfirmed and ev.get("mission_id") == self._unconfirmed:
            self.mission_id = self._unconfirmed
            self._unconfirmed = None
            self._pending = None
            mine = True
            self._say(t("刚才那条没收到回执的指令，游戏其实已经执行了。"))

        if name in ("leg_started", "resumed", "stuck", "cancelled", "pull_over_failed"):
            self._hold = False
        place = self.gaz.get((ev.get("stop") or {}).get("id"))
        if place and name in ("arrived", "skipped"):
            self.roads.done_with(place)
        if name == "leg_started":
            retry = ev.get("retry") or 0
            left = ev.get("remaining")
            self._say((t("第 {retry} 次重试，", retry=retry) if retry else "")
                      + (t("正在前往{stop}（包括这站还剩 {count} 站）。", stop=stop, count=left) if left else
                         t("正在前往{stop}{left}。", stop=stop, left="")))
            if mine and self._roam_until and left == 1 and place:
                self._roam_on(place)
        elif name == "arrived":
            here = (t("已到达{stop}附近（离目标点约 {metres} 米，车开不到更近的位置）。", stop=stop,
                      metres=f"{ev.get('dist_m', 0):.0f}") if ev.get("near") else t("已到达{stop}。", stop=stop))
            dwell = self.dwell_s
            if mine and self._surveying and place and not place.get("verified"):
                self._photograph(place["id"])
                dwell = max(dwell, self.survey.seconds)
            if ev.get("final"):
                self._say(here)
            else:
                nxt = self._name(ev.get("next"), t("下一站"))
                if self._hold:
                    self._say(here)         # "parked" follows
                elif self.auto_continue and mine:
                    self._say(here + t("{seconds} 秒后前往{stop}，说「停下」可以取消。", seconds=f"{dwell:g}", stop=nxt))
                    timer = threading.Timer(dwell, self._auto_continue, args=(ev.get("mission_id"), client))
                    timer.daemon = True
                    timer.start()
                else:
                    self._say(here + t("说「继续」前往{stop}。", stop=nxt))
        elif name == "stuck":
            retries = ev.get("retries") or 0
            if mine and self._surveying and place and not retries and ev.get("dist_m", 1e9) < IN_SIGHT_M:
                self._photograph(place["id"])       # this may be as close as the car gets
            if mine and retries < self.max_auto_retry:
                # The plugin has already tried to back up and to take the line.
                self._say(t("去{stop}的路上卡住了。", stop=stop) + t("我把车挪到附近空着的路上，沿导航线再试一次。"))
                ack, problem = self._request("retry", mission_id=ev.get("mission_id"), rescue=True)
                if ack is None or not ack.get("ok"):
                    self._say(t("自动重试没有成功。") + (problem or self._error(ack)) + t(" 可以说「重试」「跳过」或「停下」。"))
            elif mine and (ev.get("stop") or {}).get("id") in self._optional:
                self._say(t("还是开不到{stop}。这不是你点名的站，我把车挪回路上，跳过它。", stop=stop))
                self._skip(ev["stop"], rescue=True)
            else:
                self._say((t("去{stop}的路上又卡住了，已重试 {count} 次，我不再自动重试。", stop=stop, count=retries) if retries
                           else t("去{stop}的路上卡住了。", stop=stop))
                          + t("这一站还在行程里，没有算作到达。你来决定：「重试」「跳过」这一站，或「停下」。"))
        elif name == "gps_follow":
            # There is no line to follow. After an obstacle, the car simply drives on.
            if mine and ev.get("on") is False and self._led == ev["stop"]["id"]:
                self._led = None
                self._give_up(ev["stop"])
        elif name == "skipped":
            self._say(t("已跳过{stop}（没有到达）。", stop=stop))
        elif name == "blocked":
            self._say(self._blocked_text(ev.get("reason")))
        elif name == "unblocked":
            self._say(t("条件恢复了，继续导航。"))
        elif name == "paused":
            self._say(t("自动驾驶被游戏内热键关闭了，行程保留。按小键盘 0 或说「继续」恢复。"))
        elif name == "resumed":
            self._say(t("继续前往{stop}。", stop=stop) if ev.get("stop") else t("自动驾驶已恢复。"))
        elif name == "parked":
            self._hold = True
            self._say((t("车停在这一站不走。") if ev.get("at_stop") else t("已靠边停好。") if ev.get("at_side") else
                       t("车停下了，但没能靠到路边，可能会挡住后面的车。")) + t("行程保留，说「继续」接着前往{stop}。", stop=stop))
        elif name == "pull_over_failed":
            self._say(t("一直没找到能靠边停的地方，我继续往前开，行程没变。可以过一会儿再说一次。"))
        elif name == "rescued":
            self._say(t("车已经挪回路上。" if ev.get("ok") else "附近没找到空的路面，车留在原地。"))
        elif name == "mission_completed":
            last = (client.last_state or {}).get("pos")
            if mine and last and self._roam_until and not self._hold and time.monotonic() < self._roam_until:
                self._roam_on(last)     # the next batch did not get through earlier
                return
            if mine:
                self._roam_until = None
            self._hold = False
            skipped = ev.get("skipped") or 0
            self._say(t("全部行程结束。") + (t("其中有 {count} 站是跳过的，没有到达。", count=skipped) if skipped else
                                       t("所有站点都已到达。")))
        elif name == "cancelled":
            reason = ev.get("reason")
            if mine:
                self._roam_until = None
            if reason == "hotkey":
                self._say(t("行程在游戏里被热键取消了。"))
            # "replaced" / "stop" follow a request that was already answered in the conversation.
        elif name == "route_loaded":
            if ev.get("mode") == "map":
                self._say(t("你在地图上加了一个点，现在的行程：{route}。",
                            route=" → ".join(map(self._name, ev.get("queue") or []))))

    def _auto_continue(self, mission_id, client):
        with self._lock:
            if self._closed or client is not self.client or mission_id != self.mission_id or self._hold:
                return
            ack, problem = self._request("continue", mission_id=mission_id)
            if ack is None:
                self._say(self.t("自动前往下一站失败：") + problem + self.t(" 说「继续」可以再试。"))
            elif not ack.get("ok") and ack.get("error") not in ("invalid_state", "stale_mission"):
                # invalid_state / stale_mission: the user stopped or changed the route meanwhile. Stay quiet.
                self._say(self.t("没能自动前往下一站：") + self._error(ack) + self.t(" 说「继续」可以再试。"))
