"""Driving to places nobody has checked and photographing them, against the simulated game. A frame is any bytes."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock

from agent.nlu import Context, local_rule
from agent.survey import Survey
from agent.vision import Vision
from tests.test_agent import AgentTest, tool


class Phrases(unittest.TestCase):
    def test_what_starts_it(self):
        for text in ("检查地点", "验证标点", "帮我验证一下没验证过的地点", "去检查所有没有验证过的坐标", "核对剩下的地点", "自动检查标点",
                     "check the places", "verify all unverified places", "Please check the remaining locations."):
            self.assertEqual(local_rule(text, Context()).kind, "survey", text)
        for text in ("检查一下车", "去机场", "地点", "验证码", "check the airport", "which places do you know"):
            self.assertIsNone(local_rule(text, Context()), text)


class SurveyTest(AgentTest):
    agent_kwargs = {"allow_unverified": False, "preview_places": True}
    left = 5            # places nobody has checked; the others count as verified

    def setUp(self):
        super().setUp()
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        unverified = [pid for pid, p in self.gaz.places.items() if not p.get("verified")]
        self.todo = unverified[:self.left]
        self.gaz.places = {pid: dict(p, verified=pid not in self.todo) for pid, p in self.gaz.places.items()}
        vision = Vision(Mock())
        vision.nearest = lambda moment: (0.0, b"jpg")
        self.vision = vision

    def begin(self, session="s1", **kw):
        a = self.make(survey=Survey(self.vision, self.root / session / "places", pause=.01, spare=.08), **kw)
        a.submit("检查地点")
        return a

    def pictures(self, session="s1"):
        path = self.root / session / "places" / "places.jsonl"
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class Checks(SurveyTest):
    def test_every_place_is_photographed_all_around(self):
        a = self.begin()
        self.assertIn("还有 5 个地点", self.wait_said("确认吗"))
        self.assertEqual(self.game.queue, [])
        a.submit("好")
        self.wait_until(lambda: len(self.pictures()) == 20, 12)
        self.wait_said("全部行程结束")
        self.assertEqual({p["place"] for p in self.pictures()}, set(self.todo))
        self.assertEqual([p["turn"] for p in self.pictures()][:4], [0, 90, 180, 270])
        first = self.pictures()[0]
        self.assertEqual((first["street"], first["target"]["x"]), ("Mock Street", self.gaz.get(first["place"])["x"]))
        self.assertEqual((self.root / "s1/places" / first["image"]).read_bytes(), b"jpg")
        self.assertEqual({(x, y) for x, y, _ in self.game.looked}, {(self.gaz.get(p)["x"], self.gaz.get(p)["y"]) for p in self.todo})
        self.assertFalse([p for p in self.todo if self.gaz.get(p).get("verified")])     # only a look at the pictures does that
        self.said.clear()
        a.submit("检查地点")
        self.wait_said("没有剩下要检查的地点了")

    def test_the_next_session_does_not_repeat_them(self):
        folder = self.root / "old" / "places"
        folder.mkdir(parents=True)
        (folder / "places.jsonl").write_text("".join(
            json.dumps({"place": pid, "target": {"x": self.gaz.get(pid)["x"] + off, "y": self.gaz.get(pid)["y"]}}) + "\nbroken\n"
            for pid, off in ((self.todo[0], 0), (self.todo[1], 40))), encoding="utf-8")    # the second has been corrected since
        a = self.begin()
        self.assertIn("还有 4 个地点", self.wait_said("确认吗"))
        self.assertNotIn(self.todo[0], a._pending["plan"]["new"])
        self.assertIn(self.todo[1], a._pending["plan"]["new"])

    def test_nearest_first(self):
        a = self.begin()
        self.wait_said("确认吗")
        order, here = a._pending["plan"]["new"], (0, 0)
        for n, pid in enumerate(order):
            p = self.gaz.get(pid)
            rest = [self.gaz.get(q) for q in order[n:]]
            self.assertEqual(min(math.dist(here, (q["x"], q["y"])) for q in rest), math.dist(here, (p["x"], p["y"])))
            here = p["x"], p["y"]

    def test_an_older_plugin_gives_one_picture_each(self):
        self.game.roadside = None
        a = self.begin()
        a.submit("好")
        self.wait_until(lambda: len(self.pictures()) >= 2)
        self.assertEqual({p["turn"] for p in self.pictures()}, {None})

    def test_without_pictures_it_says_so(self):
        a = self.make()
        a.submit("检查地点")
        self.wait_said("Start-Vision.cmd")
        self.assertIsNone(a._pending)

    def test_another_trip_takes_no_pictures(self):
        a = self.begin()
        self.wait_said("确认吗")
        a.submit("不")
        a.llm.replies.append(tool("propose_route", stops=["fuel_seoul"]))
        self.gaz.places["fuel_seoul"] = dict(self.gaz.places["fuel_seoul"], verified=False, approximate=True)
        a.submit("去小首尔加油站")
        a.submit("好")
        self.wait_said("全部行程结束")
        time.sleep(.2)
        self.assertEqual(self.game.looked, [])

    def test_a_frame_that_never_comes_is_admitted(self):
        self.vision.nearest = lambda moment: None
        a = self.begin()
        a.submit("好")
        self.wait_said("没能拍下")
        self.assertEqual(self.pictures(), [])


class ManyChecks(SurveyTest):
    """More than fit into one batch: the trip goes on by itself."""
    left = 11

    def test_the_trip_goes_on_until_all_are_done(self):
        a = self.begin()
        a.submit("好")
        self.wait_said("接着去下 3 个没检查过的地点", 12)
        self.wait_said("要检查的地点都安排完了", 12)
        self.wait_said("全部行程结束", 12)
        self.wait_until(lambda: len(self.pictures()) == 4 * len(self.todo))     # the last ones are still being taken
        self.assertEqual({p["place"] for p in self.pictures()}, set(self.todo))


class StuckNearby(SurveyTest):
    """A place the car cannot reach is photographed from where it stands, then skipped."""
    left = 1

    def setUp(self):
        super().setUp()
        p = self.gaz.get(self.todo[0])
        self.game.pos[:2] = [p["x"] - 120, p["y"]]
        self.game.stuck_legs, self.game.stuck_after_m = {1}, 0

    def test_a_picture_from_where_it_got_stuck(self):
        a = self.begin(max_auto_retry=0)
        a.submit("好")
        self.wait_said("还是开不到")
        self.wait_until(lambda: len(self.pictures()) == 4)


if __name__ == "__main__":
    unittest.main()
