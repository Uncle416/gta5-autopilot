"""Drives without a destination: the agent picks the stops and the car runs them one after another."""
import json
import math
import random
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.core import NoAck  # noqa: E402
from agent.gazetteer import Gazetteer  # noqa: E402
from agent.nlu import Context, ENDLESS, local_rule  # noqa: E402
from agent.roam import AREA, CELL, FAR, NEAR, Laps, RoadMap, closed, from_logs, square  # noqa: E402
from tests.test_agent import AgentTest, tool  # noqa: E402

GRID = [(x * 300.0, y * 300.0, 30.0) for x in range(-5, 6) for y in range(-5, 6)]


def answer(x, y, road=True):
    """The game's reply about the area around x, y."""
    return {"place": {"x": x, "y": y}, "road": {"x": x + 40.0, "y": y - 30.0, "z": 20.0} if road else None}


class Points(unittest.TestCase):
    def test_every_stop_is_a_short_drive_from_the_last_and_none_repeats(self):
        for seed in range(50):
            here, stops = (0, 0, 0), RoadMap(GRID).choose((0, 0, 0), [], 10, random.Random(seed))
            self.assertEqual((len(stops), len(set(stops))), (10, 10))
            for a, b in zip([here, *stops], stops):
                self.assertTrue(NEAR <= math.dist(a[:2], b[:2]) <= FAR)

    def test_too_few_roads_give_fewer_stops(self):
        self.assertEqual(RoadMap([(10, 0, 0)]).choose((0, 0, 0), [], 5, random), [])
        self.assertEqual(RoadMap().choose((0, 0, 0), [(500, 0, 0)], 5, random), [(500, 0, 0)])

    def test_new_parts_of_the_map_come_first_however_far(self):
        for seed in range(30):
            roads = RoadMap(GRID)
            roads.learn({"roads": [answer(2000, 0), answer(2500, 0), answer(9000, 0), answer(-6000, 0)]})
            stops = roads.choose((0, 0, 0), [], 5, random.Random(seed))
            self.assertEqual([s[0] for s in stops[2:4]], [9040, -5960])     # nothing new was left in reach
            self.assertEqual({s[0] for s in stops[:2]}, {2040, 2540})
            self.assertIn(stops[4], GRID)                                   # and now the whole map is known

    def test_a_road_named_by_the_game_replaces_driven_positions(self):
        roads = RoadMap([(0, 0, 50), (100, 0, 50), (500, 0, 50)])           # perhaps a motorway bridge
        roads.here = (0, 0, 0)
        roads.learn({"roads": [answer(0, 0), answer(500, 0, road=False)]})
        self.assertEqual(roads.choose((0, 900, 0), [], 9, random), [(40, -30, 20)])

    def test_the_area_around_the_car_is_asked_about_once(self):
        roads = RoadMap()
        roads.here = (2000, 4000, 0)
        places = roads.unknown()
        self.assertEqual((places[0], len(places)), ((2000, 4000), 29))
        self.assertEqual(places, sorted(places, key=lambda p: math.dist((2000, 4000), p)))
        roads.learn({"roads": [answer(*places[0]), answer(*places[1], road=False)]})
        self.assertEqual(roads.unknown(), places[2:])

    def test_new_parts_are_visited_without_going_to_and_fro(self):
        roads = RoadMap([(x, 0, 0) for x in range(0, 8000, 500)])
        roads.seen.clear()
        stops = roads.choose((0, 0, 0), [], 9, random)
        self.assertEqual([p[0] for p in stops], list(range(500, 5000, 500)))

    def test_seen_parts_are_chosen_at_random(self):
        points = [(x, 0, 0) for x in range(0, 8000, 500)]
        firsts = set()
        for seed in range(30):
            roads = RoadMap(points)
            firsts.add(roads.choose((0, 0, 0), [], 1, random.Random(seed))[0])
        self.assertEqual({p[0] for p in firsts}, {500, 1000, 1500, 2000, 2500})

    def test_no_road_far_away_means_nothing(self):
        """Seen in the game: roads that are not loaded are reported as missing."""
        roads = RoadMap()
        roads.learn({"type": "state", "nav": "idle", "speed_mps": 0, "pos": {"x": 0, "y": 0, "z": 0}})
        roads.learn({"roads": [answer(1000, 0, road=False), answer(3000, 0, road=False), answer(4000, 0)]})
        self.assertEqual(set(roads.named), {(2, 0), (8, 0)})

    def test_only_positions_the_autopilot_drove_through_are_used(self):
        def state(x, nav="driving", speed=10):
            return json.dumps({"type": "state", "nav": nav, "speed_mps": speed, "pos": {"x": x, "y": 0, "z": 5}})
        lines = [state(0), state(CELL * 0.2), state(CELL * 3), state(CELL * 6, nav="idle"),
                 state(CELL * 9, speed=0), "not json speed_mps", '["speed_mps"]']
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "agent-1.jsonl").write_text(
                "\n".join(json.dumps({"t": 1, "line": line}) for line in lines) + '\n{"t": 2, "line": "speed_mps',
                encoding="utf-8")
            self.assertEqual(sorted(p[0] for p in from_logs(Path(folder)).driven.values()), [CELL * 0.2, CELL * 3])

    def test_answers_of_the_game_are_kept_in_the_logs(self):
        base = answer(-2000, 3000)      # Fort Zancudo
        lines = [{"type": "find_roads", "places": [{"x": 0, "y": 0}]}, {"type": "ack", "roads": [answer(0, 0), base]}]
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "agent-1.jsonl").write_text("\n".join(json.dumps({"line": json.dumps(m)}) for m in lines))
            roads = from_logs(Path(folder))
        self.assertEqual((roads.named, roads.seen), ({(0, 0): (40.0, -30.0, 20.0), (-4, 6): None}, set()))

    def test_the_airfield_is_left_out_but_not_the_terminal_road(self):
        for x, y in ((-1164, -2607), (-1033, -2413), (-1063, -2457), (-1259, -2639), (-1334, -2761)):
            self.assertTrue(closed((x, y, 14)), (x, y))
        for x, y in ((-983, -2453), (-1016, -2510), (-1080, -2636), (-1056, -2692), (-1037.8, -2728.4), (-1150, -2005)):
            self.assertFalse(closed((x, y, 14)), (x, y))
        with tempfile.TemporaryDirectory() as folder:
            states = [{"type": "state", "nav": "driving", "speed_mps": 9, "pos": {"x": x, "y": y, "z": 14}}
                      for x, y in ((-1164, -2607), (-1056, -2692))]
            Path(folder, "agent-1.jsonl").write_text(
                "\n".join(json.dumps({"line": json.dumps(s)}) for s in states), encoding="utf-8")
            self.assertEqual(list(from_logs(Path(folder)).driven.values()), [(-1056.0, -2692.0, 14.0)])

    def test_of_the_known_places_only_the_army_base_is_closed(self):
        places = {(p["x"], p["y"], p["z"]): p["name"] for p in Gazetteer().places.values()}
        base = [p for p, name in places.items() if name == "桑库多堡垒"]
        self.assertEqual([p for p in places if closed(p)], base)
        self.assertEqual(RoadMap().choose((base[0][0], 0, 0), base, 1, random), [])


class Phrases(unittest.TestCase):
    def test_plain_requests_need_no_model(self):
        for text, count in {"随便逛逛": 8, "随机跑10个点": 10, "随便跑五站": 5, "随机选几个点": 8, "随机跑99个点": 20,
                            "随机跑0个点": 1}.items():
            decision = local_rule(text, Context())
            self.assertEqual((decision.kind, decision.count), ("roam", count), text)
        for text in ("随便", "随便看看", "随便找个加油站", "随机点3", "先去机场再随便逛逛"):
            self.assertIsNone(local_rule(text, Context()), text)

    def test_long_drives(self):
        for text, minutes in {"一直跑": ENDLESS, "不停地跑": ENDLESS, "随机跑3个小时": 180, "跑一个半小时": 90,
                              "自动跑半小时": 30, "随机跑30分钟": 30, "随便逛逛": None}.items():
            decision = local_rule(text, Context())
            self.assertEqual((decision.kind, decision.minutes), ("roam", minutes), text)
        for text in ("跑", "自动开", "一直开快点", "跑两个"):
            self.assertIsNone(local_rule(text, Context()), text)

    def test_the_whole_map(self):
        for text in ("跑全图", "把全图跑一遍", "跑遍整个地图", "去没去过的地方", "全图随机跑", "explore the whole map", "Explore!",
                     "drive around the entire map", "please go to places I haven't been to", "visit new areas"):
            decision = local_rule(text, Context())
            self.assertEqual((decision.kind, decision.minutes), ("roam", ENDLESS), text)
        for text in ("全图", "能跑全图吗", "没去过的地方", "打开地图", "show me the map", "explore the airport"):
            self.assertIsNone(local_rule(text, Context()), text)


class OnGrid(AgentTest):
    agent_kwargs = {"allow_unverified": False}

    def make(self, *replies, **kw):
        return super().make(*replies, roads=RoadMap(GRID), **kw)


class Drive(OnGrid):

    def test_all_stops_are_driven_after_one_confirmation(self):
        a = self.make()
        a.submit("随机跑4个点")
        self.assertIn("随机选了 4 站", self.wait_said("确认吗"))
        self.assertEqual(self.game.queue, [])
        a.submit("好")
        self.wait_said("所有站点都已到达")
        self.assertEqual(len([s for s in self.said if s.startswith("已到达")]), 4)
        a.submit("随便逛逛")                                     # and again from there
        self.wait_until(lambda: len([s for s in self.said if "确认吗" in s]) == 2)
        self.assertIn("随机选了 8 站", self.said[-1])           # known places among them do not count as random points

    def test_the_model_can_choose_it_too(self):
        a = self.make(tool("roam", count=3, drive_style="comfort"))
        a.submit("我没想好去哪，你看着办，慢一点")
        line = self.wait_said("确认吗")
        self.assertIn("随机选了 3 站", line)
        self.assertIn("舒适", line)


class LongDrive(OnGrid):
    def start(self, text="一直跑"):
        a = self.make()
        a.submit(text)
        self.wait_said("确认吗")
        a.submit("好")
        return a

    def batches(self):
        return len([s for s in self.said if s.startswith("接着随机选了")])

    def test_goes_on_until_the_user_stops_it(self):
        a = self.start()
        self.wait_until(lambda: self.batches() >= 3)
        self.assertNeverSaid("全部行程结束")
        self.assertLess(len(a.gaz.places), 81 + 30)     # points of finished batches are forgotten
        a.submit("停下")
        self.wait_said("已停止")
        time.sleep(.3)
        done = len(self.said)
        time.sleep(.3)
        self.assertEqual((len(self.said), self.game.nav, a._roam_until), (done, "idle", None))

    def test_ends_with_the_last_stop_when_the_time_is_up(self):
        a = self.start("随机跑2个小时")
        self.assertIn("共约 2 小时", self.wait_said("确认吗"))
        self.wait_until(lambda: self.batches() >= 1)
        a._roam_until = time.monotonic()
        self.wait_said("时间到了")
        self.wait_said("全部行程结束")

    def test_another_route_ends_it(self):
        a = self.start()
        self.wait_until(lambda: self.batches() >= 1)
        a.llm.replies.append(tool("propose_route", stops=["lsia"]))
        a.submit("改去机场")
        a.submit("好")
        self.assertIsNone(a._roam_until)

    def test_a_batch_that_got_lost_is_added_after_the_last_stop(self):
        a = self.start()
        request, lost = a._request, []
        def lossy(type_, **fields):
            if fields.get("mode") == "append" and not lost:
                lost.append(fields)
                return None, "没有回执。"
            return request(type_, **fields)
        a._request = lossy
        self.wait_said("没能接上下一批")
        self.wait_until(lambda: self.batches() >= 2)

    def test_a_car_left_standing_is_sent_on(self):
        self.agent_kwargs = dict(self.agent_kwargs, auto_continue=False)
        a = self.start()
        self.wait_said("说「继续」前往")
        a._halted_at = time.monotonic() - 60
        self.wait_said("我再发一次指令")
        self.wait_until(lambda: len([s for s in self.said if s.startswith("正在前往")]) >= 2)

    def test_the_model_can_set_the_time(self):
        a = self.make(tool("roam", minutes=100000))
        a.submit("我去睡觉了，你自己开到天亮")
        self.assertIn("直到你说「停下」", self.wait_said("确认吗"))
        self.assertIsNone(a._roam_until)                # nothing starts before the confirmation


class WholeMap(AgentTest):
    """The car has never been anywhere, and this island has a lake in the middle."""
    agent_kwargs = {"allow_unverified": False}
    speedup = 400.0             # slow enough to look around on the way
    game_kwargs = {"roads": lambda x, y: {"x": x + 40, "y": y - 30, "z": 20}
                   if max(abs(x), abs(y)) == 2000 and x % 1000 == y % 1000 == 0 or (x, y) == (0, 3000) else None,
                   "start_pos": (1500.0, 1500.0, 20.0)}

    def setUp(self):
        super().setUp()
        looking = patch("agent.core.SURVEY_S", .02)
        looking.start()
        self.addCleanup(looking.stop)

    def test_every_part_with_a_road_is_visited(self):
        a = self.make()
        a.gaz.places = {}
        self.wait_until(lambda: a.roads.named and not a.roads.unknown())
        self.assertLess(sum(map(bool, a.roads.named.values())), 8)      # the rest is out of sight
        a.submit("跑全图")
        self.assertIn("没去过的地方优先", self.wait_said("确认吗"))
        a.submit("好")
        roads = {(x, y) for x in range(-4, 5, 2) for y in range(-4, 5, 2) if 4 in (abs(x), abs(y))} | {(0, 6)}
        self.wait_until(lambda: roads <= a.roads.seen, 25)
        self.assertRegex(self.wait_said("接着随机选了"), r"跑过 \d+ 格地图")

    def test_an_older_plugin_cannot_tell(self):
        self.game.roads = None
        a = self.make(roads=RoadMap(GRID))
        a.submit("跑全图")
        a.submit("好")
        self.wait_said("接着随机选了")
        self.assertEqual(a.roads.named, {})

    def test_a_paused_game_is_asked_again(self):
        a, asked = self.make(), []
        a.client.close()
        a.roads = RoadMap()

        class Paused:
            connected, last_state = True, {"type": "state", "nav": "idle", "speed_mps": 0, "pos": {"x": 0, "y": 0, "z": 0}}

            def request(self, type_, timeout, places):
                asked.append(places)
                if len(asked) == 1:
                    raise NoAck()
                self.connected = False
                return {"ok": True, "roads": [answer(p["x"], p["y"], road=False) for p in places]}
        a._survey(Paused())
        self.assertEqual(asked[0], asked[1])
        self.assertEqual(len(a.roads.named), 20)


class NothingKnown(AgentTest):
    def test_without_known_roads_nothing_changes(self):
        a = self.make()
        a.gaz.places = {}
        a.submit("随便逛逛")
        self.wait_said("没法随机选站")
        self.assertIsNone(a._pending)


class StuckOnTheWay(OnGrid):
    game_kwargs = {"stuck_legs": (1,)}
    agent_kwargs = {"allow_unverified": False, "max_auto_retry": 0}

    def test_a_random_stop_out_of_reach_is_skipped_without_asking(self):
        a = self.make()
        a.roads.seen.clear()
        a.submit("随机跑3个点")
        a.submit("好")
        self.wait_said("跳过它")
        self.wait_said("车已经挪回路上")
        first = a.gaz.places["roam1"]
        self.assertIn(square((first["x"], first["y"]), AREA), a.roads.seen)      # not tried again
        self.assertIn("1 站是跳过的", self.wait_said("全部行程结束"))
        self.assertNeverSaid("你来决定")


def lap(second, stop, mission="m"):
    """One state of a car going up and down 400 m of road at 20 m/s, a round in 40 s."""
    along = second * 20 % 800
    return {"type": "state", "nav": "driving", "mission_id": mission, "clock_ms": second * 1000, "speed_mps": 20,
            "current": {"id": stop, "name": stop, "dist_m": 1500},
            "pos": {"x": 0 if along < 400 else 15, "y": min(along, 800 - along), "z": 20}}


class Circles(OnGrid):
    def test_only_the_fourth_round_counts(self):
        laps = Laps()
        told = [s for s in range(0, 200) if laps.again(lap(s, "roam1"))]
        self.assertEqual(len(told), 1)
        self.assertTrue(120 <= told[0] <= 135, told)
        self.assertFalse(any(laps.again(lap(s, "roam2")) for s in range(200, 315)))     # a new leg starts afresh
        away = [dict(lap(s, "roam3"), pos={"x": s * 20, "y": 0, "z": 0}) for s in range(500, 1500)]
        self.assertFalse(any(map(laps.again, away)))

    def circling(self, optional, answer=({"ok": True}, ""), **state):
        a, sent = self.make(), []
        a.mission_id, a._optional = "m", {"roam1"} if optional else set()
        a._request = lambda *args, **kw: sent.append((args, kw)) or answer
        for s in range(0, 300):
            a._leave_circle(dict(lap(s, "roam1"), gps_follow=bool(sent) and answer[0] is not None, **state))
        for args, kw in sent:
            self.assertEqual(kw, {"mission_id": "m", **({"stop_id": "roam1"} if args[0] == "skip" else {})})
        return [args[0] for args, kw in sent]

    def test_first_the_gps_line_then_a_random_stop_is_skipped(self):
        self.assertEqual(self.circling(True)[:2], ["follow_gps", "skip"])
        self.wait_said("紫色导航线")
        self.wait_said("我跳过它")

    def test_a_stop_named_by_the_user_is_left_to_them(self):
        self.assertEqual(self.circling(False), ["follow_gps"])
        self.wait_said("你可以说「跳过」")

    def test_no_answer_is_no_reason_to_skip(self):
        self.assertEqual(set(self.circling(True, (None, "没有回执"))), {"follow_gps"})
        self.assertNeverSaid("我跳过它")

    def test_somebody_else_at_the_wheel_may_go_round_in_circles(self):
        self.assertEqual(self.circling(True, autopilot=False), [])


class LateOrders(OnGrid):
    """An automatic skip must never hit the stop after the one it was meant for."""
    speedup = 1.0

    def under_way(self):
        a = self.make()
        a.submit("随机跑3个点")
        a.submit("好")
        self.wait_said("正在前往")
        first = self.game.queue[0]["id"]
        self.assertTrue(a._request("skip", mission_id=a.mission_id)[0]["ok"])
        self.wait_until(lambda: self.game.queue[0]["id"] != first)
        return a, first, [s["id"] for s in self.game.queue]

    def test_news_about_the_last_stop_does_not_skip_this_one(self):
        a, first, left = self.under_way()
        a._led = first
        with a._lock:
            a._on_event({"type": "event", "event": "gps_follow", "on": False, "stop": {"id": first}, "mission_id": a.mission_id}, a.client)
            a._on_event({"type": "event", "event": "stuck", "retries": 9, "stop": {"id": first}, "mission_id": a.mission_id}, a.client)
        self.assertEqual([s["id"] for s in self.game.queue], left)
        self.assertNeverSaid("没能跳过")
        a._skip({"id": left[0]})                                # and the right one still goes
        self.assertEqual([s["id"] for s in self.game.queue], left[1:])

    def test_nothing_is_decided_while_the_game_is_paused(self):
        for age, orders in ((60, []), (0, ["skip"])):
            with self.subTest(age=age):
                a, sent = self.make(), []
                a.mission_id, a._roam_until, a.dwell_s = "m", time.monotonic() + 999, -31      # overdue at the second look
                state = {"type": "state", "nav": "stuck", "mission_id": "m", "current": {"id": "roam1"}, "queue": []}
                a._request = lambda *args, **kw: (sent.append((args[0], kw["stop_id"])) or {"ok": True}, "")
                client = Mock(connected=True, last_state=state, last_state_at=time.monotonic() - age)
                looks = iter([None] * 3)
                client.next_event.side_effect = lambda timeout: next(looks, {"event": "disconnected"})
                a._detach()
                a.client, a.reconnect = client, False
                a._event_loop(client)
                self.assertEqual([o for o, _ in sent][:1], orders)
                self.assertTrue(all(stop == "roam1" for _, stop in sent))


class NoPosition(OnGrid):
    """While the game loads or changes the character, it does not say where the player is."""
    LOADING = {"type": "state", "nav": "driving", "pos": None, "speed_mps": 0, "clock_ms": 0, "mission_id": "m", "current": {"id": "x"}}

    def test_exploring_goes_on(self):
        roads = RoadMap()
        roads.learn(self.LOADING)
        self.assertEqual(roads.unknown(), [])
        roads.learn(dict(self.LOADING, pos={"x": 0, "y": 0, "z": 20}))
        near = roads.unknown()
        roads.learn(self.LOADING)
        self.assertTrue(near)
        self.assertEqual(roads.unknown(), near)
        self.assertFalse(Laps().again(self.LOADING))

    def test_the_thread_lives_on(self):
        a = self.make()
        client = Mock(connected=True, last_state=self.LOADING)
        client.request.return_value = {"ok": True, "roads": []}
        with patch("agent.core.SURVEY_S", .01):
            thread = threading.Thread(target=a._survey, args=(client,), daemon=True)
            thread.start()
            time.sleep(.1)
            self.assertTrue(thread.is_alive())
            client.last_state = dict(self.LOADING, pos={"x": 0, "y": 0, "z": 20})
            self.wait_until(lambda: client.request.called)
            client.connected = False
            thread.join(2)

    def test_a_random_drive_has_to_wait(self):
        a = self.make()
        a._game_state = lambda: (self.LOADING, None)
        a.submit("随机跑3个点")
        self.wait_said("过一会儿再说一次")


class LedAlong(OnGrid):
    """The same with the simulated game: on the first leg the car goes to and fro."""
    speedup = 40.0
    game_kwargs = {"circling_legs": (1,)}

    def drive(self, line):
        self.game.gps_line = line
        a = self.make()
        a.submit("随机跑2个点")
        self.wait_said("确认吗")
        a.submit("好")

        def told():
            with a._lock:       # the agent looks once a second, but here a second is a whole round
                a._leave_circle(a.client.last_state or {})
            return any("兜圈" in s for s in self.said)
        self.wait_until(told, 10)

    def test_the_line_leads_out_of_the_circle(self):
        self.drive(True)
        self.wait_said("紫色导航线")
        self.wait_said("所有站点都已到达", 10)
        self.assertNeverSaid("跳过它")

    def test_without_a_line_the_stop_is_skipped(self):
        self.drive(False)
        self.wait_said("我跳过它")
        self.assertIn("1 站是跳过的", self.wait_said("全部行程结束", 10))

    def test_an_older_plugin_cannot_follow_the_line(self):
        self.drive(None)
        self.wait_said("我跳过它")
        self.assertNeverSaid("紫色导航线")


if __name__ == "__main__":
    unittest.main()
