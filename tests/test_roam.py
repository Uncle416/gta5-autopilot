"""Drives without a destination: the agent picks the stops and the car runs them one after another."""
import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.nlu import Context, local_rule  # noqa: E402
from agent.roam import CELL, FAR, NEAR, choose, road_points  # noqa: E402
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


class Phrases(unittest.TestCase):
    def test_plain_requests_need_no_model(self):
        for text, count in {"随便逛逛": 8, "随机跑10个点": 10, "随便跑五站": 5, "随机选几个点": 8, "随机跑99个点": 20,
                            "随机跑0个点": 1}.items():
            decision = local_rule(text, Context())
            self.assertEqual((decision.kind, decision.count), ("roam", count), text)
        for text in ("随便", "随便看看", "随便找个加油站", "随机点3", "先去机场再随便逛逛"):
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
        self.wait_said("我跳过它")
        self.assertIn("1 站是跳过的", self.wait_said("全部行程结束"))
        self.assertNeverSaid("你来决定")


if __name__ == "__main__":
    unittest.main()
