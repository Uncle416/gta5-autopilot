"""The agent: dialogue state, plan confirmation, execution over the TCP protocol, and
reactions to game events. See docs/AGENT.md for the behaviour this implements.

Threads: user input (submit), one worker per model call, the game event loop, timers.
All shared state is guarded by self._lock. Model calls run outside the lock, and their
results are applied only if no newer user input arrived in the meantime (self._epoch).
"""
import json
import os
import random
import sys
import threading
import time

from .perception import SceneTurn
from .roam import choose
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
    "invalid_stop": "有站点的坐标不合法，游戏拒绝了这条路线。",
    "invalid_route": "游戏拒绝了这条路线。",
}
BLOCK_TEXT = {
    "no_vehicle": "你下车了，导航已暂停，行程保留。回到车上会自动继续。",
    "vehicle_destroyed": "车辆已损毁，导航已暂停，行程保留。换一辆车上车后会自动继续。",
    "player_dead": "角色死亡，导航已暂停，行程保留。",
}

REGISTER_NUM6 = '{"type":"register_agent","id":"num6"}'


class Agent:
    def __init__(self, gazetteer, llm, say, host="127.0.0.1", port=21556, log_path=None,
                 allow_unverified=False, confirm=True, auto_continue=True, dwell_s=3.0,
                 max_auto_retry=1, async_llm=True, reconnect=True, ack_timeout=3.0, game_input=False,
                 preview_places=False, vision=None, road_points=()):
        self.vision = vision
        self.road_points = list(road_points)    # known good places to stop, for drives without a destination
        self._roam_number = 0
        self._optional = set()          # stops the agent chose itself; one that cannot be reached is skipped
        self._roam_until = None         # a long random drive: keep adding stops until this time
        self._halted_at = None          # since when that drive has been standing at a stop or stuck
        self._scene_memory = None
        self._num6_retry_at = None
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
    def _say(self, text, remember=True):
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
                client.send_raw(json.dumps({"type": "agent_reply", "text": text, "phase": phase}, ensure_ascii=False))
        except Exception:
            pass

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
                        candidate.send_raw(REGISTER_NUM6)
                    self._num6_retry_at = None
                    self.client = candidate
                    self._probe = None
                    installed = True
                    threading.Thread(target=self._event_loop, args=(candidate,),
                                     name="agent-events", daemon=True).start()
                    if probe:
                        self._say("已重新连上游戏。" + self._describe_state(state) + self._mission_drift(state))
                    return True
            except (GameConnectionError, NoAck):
                return False
            finally:
                if not installed:
                    with self._lock:
                        self._probe = None
                    candidate.close()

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
            return None, "连不上游戏（mod 没在运行，或连接断了）。指令没有发出。"
        try:
            return client.request(type_, timeout=self.ack_timeout, **fields), None
        except NoAck:
            return None, "指令已发出，但游戏没有回执（可能暂停了或开着地图）。我不确定它是否生效。"
        except GameConnectionError:
            return None, "和游戏的连接断了，这条指令的结果未知。"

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
            return " 注意：游戏里现在跑的不是我上次下发的行程，以游戏里的为准。"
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
            if scene.trigger:
                self._note(type="look", trigger=scene.trigger, seen=bool(scene.observation),
                           measured=bool(scene.facts))
            if scene.observation:
                self._scene_memory = scene.observation
            self._apply(decision, text)
            if decision.source == "vision":
                # Close the turn without keeping the stale scene, or the model answers it again next time.
                self._remember("assistant", "（这句已根据当时的画面处理完。）")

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
            self._say("刚才的方案已经失效，请重新说一次。")     # e.g. the game cancelled it meanwhile
            return
        if d.kind == "confirm_unsure":
            self._say("我不确定你是不是同意，方案还没有执行。回复「好」执行，「不」放弃，也可以直接说新的要求。")
            return
        if d.kind == "confirm_yes":
            self._execute(self._pending["plan"])
            return
        if d.kind == "confirm_no":
            self._pending = None
            self._scope = ""
            self._say("好，已放弃这次改动，原行程不变。")
            return

        waiting = self._pending or {}
        if d.kind in ("say", "failed") or d.kind == "control" and d.action == "status":
            # Small talk or a question in between. What was being arranged stays open, and the user is told so.
            if d.kind == "control":
                self._control(d.action)
            else:
                self._say(d.text, remember=d.source != "vision")
            if not waiting:
                self._scope = ""
            elif waiting["kind"] == "confirm":
                self._say("刚才的方案还没有执行。回复「好」执行，「不」放弃。")
            else:
                self._say("刚才的问题还等你回答：\n" + waiting["question"])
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
            self._scope = "" if d.source == "vision" else " ".join([self._scope, text, *map(self.gaz.name, settled)]).strip()
            question = d.question
            if d.option_ids:
                question += "\n" + "\n".join(f"  {i + 1}. {self.gaz.name(pid)}" for i, pid in enumerate(d.option_ids))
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

    def _roam(self, d):
        """The user has no destination: pick stops at random and offer them like any other trip."""
        state, problem = self._game_state()
        if state is None:
            self._say(problem + " 行程没有改动。")
            return
        stops = self._random_stops([state["pos"][k] for k in "xyz"], state.get("queue"), d.count)
        if not stops:
            self._say("附近没有我认识的路边点，暂时没法随机选站。行程没有改动。")
            return
        note = f"我随机选了 {len(stops)} 站，到站后自动继续；开不到的站重试一次后跳过"
        if d.minutes:
            hours = f"{d.minutes / 60:.1f}".removesuffix(".0")
            note = (f"先随机选 {len(stops)} 站，快跑完时自动接着选，"
                    + ("直到你说「停下」" if d.minutes >= ENDLESS else
                       f"共约 {hours + ' 小时' if d.minutes >= 60 else str(d.minutes) + ' 分钟'}，说「停下」可以提前结束")
                    + "；开不到的站重试一次，再不行就把车挪回路上并跳过")
        self._propose(Decision("route", stops=stops, minutes=d.minutes, drive_style=d.drive_style, source="roam",
                               notes=[note]))

    def _random_stops(self, here, queue, count):
        """Ids of up to `count` stops, each a short drive from the one before. New points join the place table."""
        queued = {s.get("id") for s in queue or []}
        shops = {(p["x"], p["y"], p["z"]): pid for pid, p in self.gaz.places.items()
                 if self._can_drive_to(pid) and pid not in queued and p.get("category") != "随机"}
        # Forget the points of earlier drives, except those the car is still heading for.
        places = {pid: p for pid, p in self.gaz.places.items() if p.get("category") != "随机" or pid in queued}
        stops = []
        for point in choose(here, [*self.road_points, *shops], count, random):
            pid = shops.get(point)
            if pid is None:
                self._roam_number += 1
                pid = f"roam{self._roam_number}"
                places[pid] = dict(zip("xyz", point), id=pid, name=f"随机点{self._roam_number}", aliases=[],
                                   category="随机", verified=True)
            stops.append(pid)
        self.gaz.places = places        # replaced as a whole: a model call may be reading the old table
        return stops

    def _roam_on(self, last):
        """The last stop of a long random drive is coming up: add the next ones now, so the trip never ends."""
        if time.monotonic() >= self._roam_until:
            self._roam_until = None
            self._say("时间到了，这是最后一站。")
            return
        stops = self._random_stops([last[k] for k in "xyz"], [last], ROAM_STOPS)
        ack, problem = (None, "附近没有我认识的路边点。") if not stops else self._request(
            "set_route", mode="append", autostart=True, mission_id=self.mission_id,
            stops=[self.gaz.stop(s) for s in stops])
        if ack and ack.get("ok"):
            self._optional |= set(stops)
            self._say(f"接着随机选了 {len(stops)} 站。")
        else:       # tried again at the next event of this last leg, if there is one
            self._say("没能接上下一批随机站。" + (problem or str(ack.get("error"))))

    def _add_style(self, d, waiting):
        """"开快点" while a trip is still being arranged belongs to that trip. False if there is none."""
        notes = "".join(note + "\n" for note in d.notes)
        if waiting.get("kind") == "clarify":
            waiting["drive_style"] = d.drive_style
            self._say(f"{notes}好，路线定下来后一起换成{STYLES[d.drive_style]}。刚才的问题还等你回答：\n{waiting['question']}")
            return True
        plan = waiting.get("plan") or {}
        if "summary" not in plan:
            return False
        self._ask(dict(plan, drive_style=d.drive_style), notes)
        return True

    def _ask(self, plan, notes=""):
        """Offer a trip. Nothing happens before the user agrees."""
        self._pending = {"kind": "confirm", "plan": plan}
        style = plan.get("drive_style")
        manner = "\n驾驶风格：" + STYLES[style] if style else "\n沿用狂野模式（不等红灯）" if plan["wild_now"] else ""
        self._say(notes + plan["summary"] + manner + "\n确认吗？（好 / 不）")

    def _offer_style(self, style, notes=None):
        self._scope = ""
        self._pending = {"kind":"confirm", "plan":{"mode":"style", "drive_style":style}}
        question = f"切换为{STYLES[style]}，保留原路线。确认吗？（好 / 不）"
        # Notes describe a past scene. Keep them out of the history, like other visual replies.
        self._say("\n".join([*(notes or []), question]), remember=not notes)

    def _propose(self, d):
        state, problem = self._game_state()
        if state is None:
            self._say(problem + " 行程没有改动。")
            return
        old = list(state.get("queue") or [])
        old_tokens = [queue_token(i, s) for i, s in enumerate(old)]
        new = list(d.stops)
        active = state.get("nav") != "idle"

        places = [p for p in dict.fromkeys(new) if not p.startswith("@")]
        refused = [p for p in places if not self._can_drive_to(p)]
        if refused:
            self._say(not_measured(f"{self.gaz.name(p)}({p})" for p in refused))
            self._scope = ""
            return
        preview = [p for p in places if self.preview_places and not self.gaz.get(p).get("verified")
                   and self.gaz.get(p).get("approximate")]

        def label(token):
            if token.startswith("@"):
                idx = int(token[1:]) - 1
                return old[idx].get("name", token) if 0 <= idx < len(old) else token
            return self.gaz.name(token)

        route_text = " → ".join(label(t) for t in new)
        if new == old_tokens and d.drive_style:
            return self._offer_style(d.drive_style)
        if new == old_tokens:
            self._say(f"行程本来就是：{route_text}，没有变化。")
            self._scope = ""
            return

        if old_tokens and new[:len(old_tokens)] == old_tokens:
            mode = "append"
            added = new[len(old_tokens):]
            summary = f"在末尾追加：{'、'.join(label(t) for t in added)}。\n行程变为：{route_text}"
        else:
            mode = "replace"
            if any(t.startswith("@") for t in new):
                self._say("队列里有在地图上选的点，我没有它的坐标，没法在保留它的同时重排行程。"
                          "可以只在末尾追加，或者整体换一条新路线。行程没有改动。")
                self._scope = ""
                return
            removed = [t for t in old_tokens if t not in new]
            added = [t for t in new if t not in old_tokens]
            if not old_tokens:
                summary = f"路线：{route_text}"
            else:
                parts = []
                if removed:
                    parts.append("去掉：" + "、".join(label(t) for t in removed))
                if added:
                    parts.append("新增：" + "、".join(label(t) for t in added))
                if not removed and not added:
                    parts.append("调整了顺序")
                summary = f"行程改为：{route_text}\n（{'；'.join(parts)}）"
                current = old_tokens[0]
                if active and state.get("nav") == "driving" and new[0] != current:
                    summary += f"\n现在正开往{label(current)}，确认后会立刻改道去{label(new[0])}。"

        for note in d.notes:
            summary += "\n注：" + note

        if preview:
            summary += "\n试导航：" + "、".join(label(p) for p in preview) + "。坐标未实测，可能只能到附近。"
        plan = {"mode": mode, "new": new, "old": old_tokens, "added": added if mode == "append" else None,
                "drive_style": d.drive_style, "summary": summary, "wild_now": state.get("drive_style") == "wild",
                "optional": set(new) if d.source == "roam" else self._optional & set(new), "minutes": d.minutes}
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
            self._say(problem + " 这次改动没有生效，连上后回复「确认」可以重发。")
            return
        style = plan.get("drive_style")
        if style and "drive_style" not in state:
            self._pending = None
            self._say("当前插件还不支持驾驶风格，请更新插件。行程未改动。")
            return
        if plan["mode"] == "style":
            self._pending = None
            ack, err = self._request("set_style", drive_style=style)
            if ack and ack.get("ok") and ack.get("drive_style") == style:
                self._say("已切换为" + STYLES[style] + "。")
            else:
                self._say(err or "没有确认风格切换成功，请查询状态。")
            return
        current = [queue_token(i, s) for i, s in enumerate(state.get("queue") or [])]

        if plan["mode"] == "append":
            # Stops may have been reached while the user was deciding; appending is still correct.
            stops = [self.gaz.stop(t) for t in plan["added"]]
            fields = {"mode": "append", "autostart": True, "stops": stops}
            if state.get("mission_id"):
                fields["mission_id"] = state["mission_id"]
            sent_mission = state.get("mission_id")
        else:
            # Drop stops that were reached in the meantime, so they are not driven twice.
            visited = [t for t in plan["old"] if t not in current]
            new = [t for t in plan["new"] if t not in visited]
            if not new:
                self._pending = None
                self._say("这些站点在你确认之前都已经到过了，行程不需要再改。")
                return
            self._mission_counter += 1
            sent_mission = f"a{int(time.time())}-{self._mission_counter}"
            fields = {"mode": "replace", "autostart": True, "mission_id": sent_mission,
                      "stops": [self.gaz.stop(t) for t in new]}

        if style:
            fields["drive_style"] = style
        ack, problem = self._request("set_route", **fields)
        if ack is None:
            self._pending = {"kind": "confirm", "plan": plan}
            self._unconfirmed = sent_mission
            self._say(problem + " 说「状态」可以让我核对；需要的话回复「确认」重发。")
            return
        if not ack.get("ok"):
            err = ack.get("error")
            if err in ("no_vehicle", "player_dead"):
                self._pending = {"kind": "confirm", "plan": plan}
                self._say(ERROR_TEXT[err] + "行程没有改动。上车后回复「确认」，我再下发。")
            else:
                self._pending = None
                self._scope = ""
                self._say(f"游戏拒绝了这次改动：{ERROR_TEXT.get(err, err)}（{ack.get('message', '')}）行程没有改动。")
            return

        self._pending = None
        self._scope = ""
        if plan["mode"] == "replace":
            self._optional = plan["optional"]
            self._roam_until = time.monotonic() + plan["minutes"] * 60 if plan["minutes"] else None
        self._unconfirmed = None
        self.mission_id = ack.get("mission_id") or sent_mission
        self._say("好的，已下发。" if plan["mode"] == "replace" else "好的，已追加。")

    def _control(self, action):
        if action == "status":
            state, problem = self._game_state()
            label = STYLES.get((state or {}).get("drive_style"))
            self._say(problem if state is None else self._describe_state(state) + self._mission_drift(state)
                      + (" 当前风格：" + label if label else ""))
            return
        if action == "stop":
            ack, problem = self._request("stop")
            if ack is None:
                self._say(problem + " 如果车还在走，请直接按小键盘 2 或小数点键停车。")
            elif ack.get("ok"):
                self._say("已停止，行程已清空。")
            else:
                self._say("停止指令被拒绝：" + str(ack.get("error")) + "。请按小键盘 2 停车。")
            return

        ack, problem = self._request(action)
        if ack is None:
            self._say(problem)
            return
        if ack.get("ok"):
            self._say({"continue": "好，继续前往下一站。", "retry": "好，再试一次。", "skip": "好，跳过这一站。"}[action])
            return
        err = ack.get("error")
        if err == "invalid_state":
            nav = ack.get("nav")
            hint = {"continue": "现在没有停在中途站等待，所以没有可以「继续」的。",
                    "retry": "现在没有卡住，不需要重试。"}.get(action, ERROR_TEXT[err])
            self._say(f"{hint}（当前状态：{nav}）")
        else:
            self._say(ERROR_TEXT.get(err, str(err)))

    def _describe_state(self, state):
        nav = state.get("nav", "idle")
        queue = state.get("queue") or []
        names = [s.get("name", "?") for s in queue]
        cur = state.get("current") or {}
        if state.get("blocked"):
            return BLOCK_TEXT.get(state["blocked"], "导航已暂停：" + str(state["blocked"]))
        if nav == "idle":
            return "当前没有在导航。" + (f"已装载但未出发的行程：{' → '.join(names)}。" if names else "")
        rest = f"之后：{' → '.join(names[1:])}。" if len(names) > 1 else "这是最后一站。"
        dist = cur.get("dist_m")
        dist_text = f"，还有约 {dist:.0f} 米" if isinstance(dist, (int, float)) else ""
        if nav == "driving":
            if not state.get("autopilot", True):
                return f"导航被游戏内热键暂停了，目标是{cur.get('name', '?')}{dist_text}。{rest}"
            return f"正在前往{cur.get('name', '?')}{dist_text}。{rest}"
        if nav == "waiting":
            return f"已停在中途站，下一站是{cur.get('name', '?')}。{rest}"
        if nav == "stuck":
            return f"卡在去{cur.get('name', '?')}的路上{dist_text}。可以说「重试」「跳过」或「停下」。"
        return f"状态：{nav}"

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
                            client.send_raw(REGISTER_NUM6)
                        except GameConnectionError:
                            pass    # the socket is closed now; handled as a disconnect below
                    if ev is None:
                        if client.connected:
                            self._check_heartbeat(client)
                            self._keep_roaming(client.last_state or {})
                            continue
                        ev = {"type": "event", "event": "disconnected"}
                    self._on_event(ev, client)
            except Exception as e:  # never let one bad event kill the loop
                self._say(f"（处理游戏事件时出错：{type(e).__name__}: {e}）", remember=False)
            if ev and ev.get("event") == "disconnected":
                return

    def _keep_roaming(self, state):
        """Nobody watches a long drive, so a lost command or event must not end it."""
        halted = {"waiting": "continue", "stuck": "skip"}.get(state.get("nav"))
        if not (self._roam_until and halted and state.get("mission_id") == self.mission_id):
            self._halted_at = None
            return
        self._halted_at = self._halted_at or time.monotonic()
        if time.monotonic() - self._halted_at > self.dwell_s + 30:
            self._halted_at = None
            self._say("车停了一会儿没有继续，我再发一次指令。")
            self._request(halted, mission_id=self.mission_id, **({"rescue": True} if halted == "skip" else {}))

    def _check_heartbeat(self, client):
        """Heartbeat silence with the socket still up means the script thread is not ticking."""
        last = client.last_state_at
        st = client.last_state or {}
        if last is None or st.get("nav") in (None, "idle"):
            return
        silent = time.monotonic() - last
        if silent > 8 and time.monotonic() - self._paused_notice_at > 60:
            self._paused_notice_at = time.monotonic()
            self._say("有一会儿没收到游戏的状态了：游戏可能暂停了或开着地图，期间导航不会推进。", remember=False)

    def _on_num6_event(self, name, ev, client):
        if name == "_orphan_ack":
            ack = ev.get("ack") or {}
            if ack.get("id") == "num6":
                self._input_client = client if ack.get("ok") else None
                if not self._input_client and ack.get("error") == "agent_busy":
                    if self._num6_retry_at is None:
                        self._say("Num6 已被占用，请在旧助手终端输入「退出」。本窗口会自动重试。", remember=False)
                    self._num6_retry_at = time.monotonic() + 5
                else:
                    self._num6_retry_at = None
                    self._say("Num6 已连接。" if self._input_client else
                              "Num6 注册失败，请检查游戏插件版本。", remember=False)
        elif client is self._input_client and name == "chat_closed":
            if self._from_game:
                self._epoch += 1
                self._pending = None
                self._scope = ""
                self._from_game = False
        elif client is self._input_client:
            text = ev.get("text")
            if isinstance(text, str) and 0 < len(text.strip()) <= 200:
                self.submit(text, from_game=True)

    def _on_event(self, ev, client):
        if self._closed or client is not self.client:
            return
        name = ev.get("event")
        if self.game_input and name in ("_orphan_ack", "user_input", "chat_closed"):
            return self._on_num6_event(name, ev, client)
        mine = ev.get("mission_id") is not None and ev.get("mission_id") == self.mission_id
        stop = (ev.get("stop") or {}).get("name", "?")

        if name == "disconnected":
            self._detach()
            self._say("和游戏的连接断了。车如果正在自动驾驶，会按游戏里的任务继续，但我暂时收不到进展。"
                      + ("我会自动重连。" if self.reconnect else ""))
            self.start_reconnect()
            return

        if self._unconfirmed and ev.get("mission_id") == self._unconfirmed:
            self.mission_id = self._unconfirmed
            self._unconfirmed = None
            self._pending = None
            mine = True
            self._say("刚才那条没收到回执的指令，游戏其实已经执行了。")

        if name == "leg_started":
            retry = ev.get("retry") or 0
            left = ev.get("remaining")
            self._say(f"{'第 ' + str(retry) + ' 次重试，' if retry else ''}正在前往{stop}"
                      + (f"（包括这站还剩 {left} 站）。" if left else "。"))
            target = self.gaz.get((ev.get("stop") or {}).get("id"))
            if mine and self._roam_until and left == 1 and target:
                self._roam_on(target)
        elif name == "arrived":
            near = f"附近（离目标点约 {ev.get('dist_m', 0):.0f} 米，车开不到更近的位置）" if ev.get("near") else ""
            if ev.get("final"):
                self._say(f"已到达{stop}{near}。")
            else:
                nxt = (ev.get("next") or {}).get("name", "下一站")
                if self.auto_continue and mine:
                    self._say(f"已到达{stop}{near}。{self.dwell_s:g} 秒后前往{nxt}，说「停下」可以取消。")
                    timer = threading.Timer(self.dwell_s, self._auto_continue, args=(ev.get("mission_id"), client))
                    timer.daemon = True
                    timer.start()
                else:
                    self._say(f"已到达{stop}{near}。说「继续」前往{nxt}。")
        elif name == "stuck":
            retries = ev.get("retries") or 0
            if mine and retries < self.max_auto_retry:
                self._say(f"去{stop}的路上卡住了（很久没有移动）。我先自动重试一次。")
                ack, problem = self._request("retry", mission_id=ev.get("mission_id"))
                if ack is None or not ack.get("ok"):
                    self._say("自动重试没有成功。" + (problem or ERROR_TEXT.get(ack.get("error"), str(ack.get("error"))))
                              + " 可以说「重试」「跳过」或「停下」。")
            elif mine and (ev.get("stop") or {}).get("id") in self._optional:
                self._say(f"还是开不到{stop}。这是随机选的站，我把车挪回路上，跳过它。")
                ack, problem = self._request("skip", mission_id=ev.get("mission_id"), rescue=True)
                if ack is None or not ack.get("ok"):
                    self._say("没能跳过。" + (problem or "") + " 可以说「重试」「跳过」或「停下」。")
            else:
                tried = f"又卡住了，已重试 {retries} 次，我不再自动重试" if retries else "卡住了（很久没有移动）"
                self._say(f"去{stop}的路上{tried}。"
                          f"这一站还在行程里，没有算作到达。你来决定：「重试」「跳过」这一站，或「停下」。")
        elif name == "skipped":
            self._say(f"已跳过{stop}（没有到达）。")
        elif name == "blocked":
            self._say(BLOCK_TEXT.get(ev.get("reason"), "导航已暂停：" + str(ev.get("reason"))))
        elif name == "unblocked":
            self._say("条件恢复了，继续导航。")
        elif name == "paused":
            self._say("自动驾驶被游戏内热键关闭了，行程保留。按小键盘 0 或说「继续」恢复。")
        elif name == "resumed":
            self._say("自动驾驶已恢复。")
        elif name == "rescued":
            self._say("车已经挪回路上。" if ev.get("ok") else "附近没找到空的路面，车留在原地。")
        elif name == "mission_completed":
            last = (client.last_state or {}).get("pos")
            if mine and last and self._roam_until and time.monotonic() < self._roam_until:
                self._roam_on(last)     # the next batch did not get through earlier
                return
            if mine:
                self._roam_until = None
            skipped = ev.get("skipped") or 0
            self._say("全部行程结束。" + (f"其中有 {skipped} 站是跳过的，没有到达。" if skipped else "所有站点都已到达。"))
        elif name == "cancelled":
            reason = ev.get("reason")
            if mine:
                self._roam_until = None
            if reason == "hotkey":
                self._say("行程在游戏里被热键取消了。")
            # "replaced" / "stop" follow a request that was already answered in the conversation.
        elif name == "route_loaded":
            if ev.get("mode") == "map":
                names = [s.get("name", "?") for s in ev.get("queue") or []]
                self._say(f"你在地图上加了一个点，现在的行程：{' → '.join(names)}。")

    def _auto_continue(self, mission_id, client):
        with self._lock:
            if self._closed or client is not self.client or mission_id != self.mission_id:
                return
            ack, problem = self._request("continue", mission_id=mission_id)
            if ack is None:
                self._say("自动前往下一站失败：" + problem + " 说「继续」可以再试。")
            elif not ack.get("ok") and ack.get("error") not in ("invalid_state", "stale_mission"):
                # invalid_state / stale_mission: the user stopped or changed the route meanwhile. Stay quiet.
                self._say("没能自动前往下一站：" + ERROR_TEXT.get(ack.get("error"), str(ack.get("error"))) + " 说「继续」可以再试。")
