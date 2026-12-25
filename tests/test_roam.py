"""Drives without a destination: the agent picks the stops and the car runs them one after another."""
import json
import math
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.nlu import Context, ENDLESS, local_rule  # noqa: E402
from agent.roam import CELL, FAR, NEAR, choose, closed, road_points  # noqa: E402
from tests.test_agent import AgentTest, tool  # noqa: E402

GRID = [(x * 300.0, y * 300.0, 30.0) for x in range(-5, 6) for y in range(-5, 6)]


class Points(unittest.TestCase):
    def test_every_stop_is_a_short_drive_from_the_last_and_none_repeats(self):
        for seed in range(50):
            here, stops = (0, 0, 0), choose((0, 0, 0), GRID, 10, random.Random(seed))
            self.assertEqual((len(stops), len(set(stops))), (10, 10))
            for a, b in zip([here, *stops], stops):
                self.assertTrue(NEAR <= math.dist(a[:2], b[:2]) <= FAR)

    def test_nothing_in_reach_gives_fewer_stops(self):
        self.assertEqual(choose((0, 0, 0), [(10, 0, 0), (9000, 0, 0)], 5, random), [])
        self.assertEqual(choose((0, 0, 0), [(500, 0, 0)], 5, random), [(500, 0, 0)])

    def test_only_positions_the_autopilot_drove_through_are_used(self):
        def state(x, nav="driving", speed=10):
            return json.dumps({"type": "state", "nav": nav, "speed_mps": speed, "pos": {"x": x, "y": 0, "z": 5}})
        lines = [state(0), state(CELL * 0.2), state(CELL * 3), state(CELL * 6, nav="idle"),
                 state(CELL * 9, speed=0), "not json speed_mps", '["speed_mps"]']
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "agent-1.jsonl").write_text(
                "\n".join(json.dumps({"t": 1, "line": line}) for line in lines) + '\n{"t": 2, "line": "speed_mps',
                encoding="utf-8")
            self.assertEqual(sorted(p[0] for p in road_points(Path(folder))), [CELL * 0.2, CELL * 3])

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
            self.assertEqual(road_points(Path(folder)), [(-1056.0, -2692.0, 14.0)])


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


class Drive(AgentTest):
    agent_kwargs = {"road_points": GRID, "allow_unverified": False}

    def test_all_stops_are_driven_after_one_confirmation(self):
        a = self.make()
        a.submit("随机跑4个点")
        self.assertIn("随机选了 4 站", self.wait_said("确认吗"))
        self.assertEqual(self.game.queue, [])
        a.submit("好")
        self.wait_said("所有站点都已到达")
        self.assertEqual(len([s for s in self.said if s.startswith("已到达")]), 4)
        a.submit("随便逛逛")                                     # and again from there
        self.assertEqual(len([p for p in self.gaz.places if p.startswith("roam")]), 8)

    def test_the_model_can_choose_it_too(self):
        a = self.make(tool("roam", count=3, drive_style="comfort"))
        a.submit("我没想好去哪，你看着办，慢一点")
        line = self.wait_said("确认吗")
        self.assertIn("随机选了 3 站", line)
        self.assertIn("舒适", line)


class LongDrive(AgentTest):
    agent_kwargs = {"road_points": GRID, "allow_unverified": False}

    def start(self, text="一直跑"):
        a = self.make()
        a.submit(text)
        self.wait_said("确认吗")
        a.submit("好")
        return a

    def batches(self):
        return len([s for s in self.said if s.startswith("接着随机选了")])

    def wait_until(self, condition, seconds=6):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(condition(), "\n".join(self.said[-12:]))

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


class FarFromEverything(AgentTest):
    game_kwargs = {"start_pos": (90000.0, 0.0, 30.0)}
    agent_kwargs = {"road_points": GRID}

    def test_without_known_roads_nothing_changes(self):
        a = self.make()
        a.submit("随便逛逛")
        self.wait_said("没法随机选站")
        self.assertIsNone(a._pending)


class StuckOnTheWay(AgentTest):
    game_kwargs = {"stuck_legs": (1,)}
    agent_kwargs = {"road_points": GRID, "allow_unverified": False, "max_auto_retry": 0}

    def test_a_random_stop_out_of_reach_is_skipped_without_asking(self):
        a = self.make()
        a.submit("随机跑3个点")
        a.submit("好")
        self.wait_said("跳过它")
        self.wait_said("车已经挪回路上")
        self.assertIn("1 站是跳过的", self.wait_said("全部行程结束"))
        self.assertNeverSaid("你来决定")


if __name__ == "__main__":
    unittest.main()
