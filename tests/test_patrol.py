"""The patrol report: finds what went wrong in the logs, and does not call ordinary waiting a fault."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from autotest import patrol  # noqa: E402

START = 1_798_000_000
NAME = "20261225-120000"


class Log:
    """A session log, written second by second."""

    def __init__(self, **always):
        self.t, self.x, self.y, self.lines = START, 0.0, 0.0, []
        self.always = {"nav": "driving", "autopilot": True, "in_vehicle": True, "blocked": None, "mission_id": "m1",
                       "at_light": False, "queuing": False, "drive_style": "standard",
                       "current": {"id": "a", "name": "机场", "dist_m": 900.0}, **always}

    def add(self, message, direction="recv"):
        self.lines.append(json.dumps({"t": self.t, "dir": direction, "line": json.dumps(message, ensure_ascii=False)}))

    def event(self, name, **data):
        self.add({"type": "event", "event": name, "mission_id": "m1", **data})
        return self

    def drive(self, seconds, dx=10.0, dy=0.0, **changed):
        for _ in range(seconds):
            self.t += 1
            self.x, self.y = self.x + dx, self.y + dy
            self.add({"type": "state", "speed_mps": abs(dx) + abs(dy), "pos": {"x": self.x, "y": self.y, "z": 0.0},
                      **self.always, **changed})
        return self

    def stand(self, seconds, **changed):
        return self.drive(seconds, 0, **changed)

    def read(self, folder):
        path = Path(folder) / f"agent-{NAME}.jsonl"
        path.write_text("\n".join(self.lines) + '\n{"t": 1, "dir', encoding="utf-8")      # cut off at the end
        return patrol.read_drive(path)


class Findings(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name

    def stalls(self, log):
        return patrol.stalls(log.read(self.folder))

    def test_standing_without_a_reason(self):
        stop, = self.stalls(Log().drive(20).stand(40).drive(20))
        self.assertAlmostEqual(stop.seconds, 41, delta=2)
        self.assertEqual((stop.goal, stop.goal_m, round(stop.at[0])), ("机场", 900, 200))
        self.assertEqual(patrol.ending(stop)[0], "alone")

    def test_ordinary_waiting_is_no_fault(self):
        for reason in ({"at_light": True}, {"queuing": True}, {"blocked": "no_vehicle"}, {"autopilot": False}, {"nav": "parked"}):
            self.assertEqual(self.stalls(Log().drive(20).stand(60, **reason).drive(20)), [], reason)
        self.assertEqual(self.stalls(Log().drive(20).stand(10).drive(20)), [])
        # The light is only recognised after a while, and the car needs a moment to set off.
        self.assertEqual(self.stalls(Log().drive(20).stand(8).stand(60, at_light=True).stand(9).drive(20)), [])

    def test_jolting_on_the_spot_is_still_standing(self):
        log = Log().drive(20).stand(12)
        for _ in range(3):
            log.drive(2, 2).drive(2, -2).stand(12)
        stop, = self.stalls(log.drive(20))
        self.assertGreater(stop.seconds, 55)        # also the seconds spent moving

    def test_two_stops_nearby_are_one_finding(self):
        self.assertEqual(len(self.stalls(Log().stand(20).drive(4).stand(20).drive(20))), 1)
        self.assertEqual(len(self.stalls(Log().stand(40).drive(4).event("arrived", near=False, stop={"name": "机场"}).stand(40).drive(20))), 2)
        self.assertEqual(len(self.stalls(Log().stand(20).drive(40).stand(20).drive(20))), 2)

    def test_waiting_to_be_near_enough_is_an_arrival(self):
        arrived = {"near": True, "dist_m": 30.0, "stop": {"name": "机场"}}
        self.assertEqual(self.stalls(Log().drive(20).stand(20).event("arrived", **arrived).drive(20)), [])
        stop, = self.stalls(Log().drive(20).stand(50).event("arrived", **arrived).drive(20))
        self.assertEqual(patrol.ending(stop)[0], "arrived")

    def test_how_it_went_on(self):
        stop = {"stop": {"name": "机场"}}
        steps = [("recovery", {"action": "replan"}), ("recovery", {"action": "reverse"}), ("stuck", stop), ("paused", {}), ("skipped", stop)]
        log, seen = Log().drive(20).stand(20), []
        for name, data in steps:        # each one weighs more than those before it
            log.event(name, **data).stand(5)
            found, = self.stalls(log)
            seen.append(patrol.ending(found)[0])
        self.assertEqual(seen, ["order", "reverse", "retry", "user", "skipped"])

    def test_a_gap_in_the_log_is_not_standing(self):
        log = Log().drive(20).stand(8)
        log.t += 600
        self.assertEqual(self.stalls(log.stand(8).drive(20)), [])

    def test_circles(self):
        log = Log().drive(30)
        for _ in range(4):
            log.drive(12).drive(12, 0, 10).drive(12, -10).drive(12, 0, -10)
        loop, = patrol.loops(log.drive(60).event("skipped", stop={"name": "机场"}).read(self.folder))
        self.assertGreaterEqual(loop.rounds, 4)
        self.assertTrue(loop.skipped)
        self.assertGreater(loop.metres, 1400)

    def test_crawling(self):
        log = Log().drive(20).drive(90, 3).drive(20)
        crawl, = patrol.crawls(log.read(self.folder))
        self.assertAlmostEqual(crawl.end - crawl.start, 89, delta=1)
        self.assertEqual((round(crawl.metres), crawl.goal), (267, "机场"))
        self.assertEqual(patrol.stalls(log.read(self.folder)), [])
        self.assertEqual(patrol.crawls(Log().drive(40, 3).drive(5).drive(40, 3).read(self.folder)), [])
        for ordinary in (Log().drive(50, 3).drive(20), Log().drive(90, 3, queuing=True), Log().drive(90, 3, at_light=True),
                         Log().drive(90, 8), Log().stand(90), Log().drive(90, 3, autopilot=False)):
            self.assertEqual(patrol.crawls(ordinary.read(self.folder)), [])

    def test_there_and_back_is_no_circle(self):
        log = Log()
        for _ in range(3):          # the same road in both directions, once for each stop
            log.drive(60).drive(60, -10)
            log.always["current"] = {"id": "b", "name": f"站{_}", "dist_m": 900.0}
        self.assertEqual(patrol.loops(log.read(self.folder)), [])


def picture(second, x=200.0, ahead=1.0, vehicles=()):
    """A saved picture with what the game measured, `ahead` = 1 if the camera looks where the car is heading (north)."""
    return {"time": patrol.datetime.fromtimestamp(START + second).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"), "spatial": {
        "ego": {"in_vehicle": True, "pos": {"x": x, "y": 0.0, "z": 0.0}, "forward": {"x": 0.0, "y": 1.0}, "right": {"x": 1.0, "y": 0.0}},
        "camera": {"rotation_deg": {"x": 0.0, "y": 0.0, "z": 0.0 if ahead == 1 else 90.0}}, "peds": [],
        "vehicles": [{"pos": {"x": x + right, "y": forward, "z": 0.0}} for forward, right in vehicles]}}


class Report(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.logs, self.scenes = Path(temp.name) / "logs", Path(temp.name) / "scenes"
        self.logs.mkdir()
        (self.scenes / NAME).mkdir(parents=True)

    def run_it(self, log, pictures=(), causes=None):
        log.read(self.logs)
        lines = []
        for number, sample in enumerate(pictures, 1):
            sample["image"] = f"{number:04}.jpg"
            (self.scenes / NAME / sample["image"]).write_bytes(b"\xff\xd8 picture " + str(number).encode())
            lines.append(json.dumps(sample))
        if lines:
            (self.scenes / NAME / "samples.jsonl").write_text("\n".join(lines), encoding="utf-8")
        if causes:
            (self.scenes / patrol.ANSWERS).write_text(json.dumps(causes), encoding="utf-8")
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = patrol.main(["--logs", str(self.logs), "--scenes", str(self.scenes), "--out", str(self.logs / "out")])
        if code:
            return said.getvalue(), None, None
        return (said.getvalue(), (self.logs / "out" / "report.html").read_text(encoding="utf-8"),
                json.loads((self.logs / "out" / "findings.json").read_text(encoding="utf-8")))

    def test_the_picture_shows_the_stop_and_nothing_else(self):
        log = Log().drive(20).stand(60).event("skipped", stop={"name": "机场"}).drive(1, 900).drive(20)
        taken = [picture(10, 100.0), picture(30), picture(50, vehicles=[(7, 0), (0, 3), (9, 9)]), picture(70, ahead=0), picture(81, 1100.0)]
        said, page, found = self.run_it(log, taken)
        stall, = found["stalls"]
        self.assertEqual(stall["picture"], f"{NAME}/0003.jpg")          # looks ahead, the latest that does
        self.assertEqual(stall["measured"], "正前方 7 米有车，右侧 3 米有车")
        self.assertEqual((stall["ending"], stall["cause"]), ("skipped", None))
        self.assertIn(f"{NAME}/0003.jpg", said)                         # nobody has looked at it yet
        self.assertIn("还没看", page)

    def test_what_was_seen_in_the_picture(self):
        said, page, found = self.run_it(Log().drive(20).stand(60).drive(20), [picture(40)],
                                        {f"{NAME}/0001.jpg": ["barrier", "栏杆 <放着>"]})
        self.assertEqual(found["stalls"][0]["cause"], "barrier")
        self.assertIn("关着的门或栏杆：栏杆 &lt;放着&gt;", page)
        self.assertIn("1 次是被门、栏杆、护栏、墙或树挡住", said)
        self.assertNotIn("还没看图", said)

    def test_a_drive_without_trouble_or_pictures(self):
        said, page, found = self.run_it(Log().drive(120))
        self.assertEqual(found, {"stalls": [], "loops": [], "crawls": []})
        self.assertIn("停住 0 次", said)
        self.assertNotIn("<h2>兜圈</h2>", page)

    def test_old_logs_cannot_be_judged(self):
        log = Log().drive(20).stand(60)
        for key in ("at_light", "queuing"):
            del log.always[key]
        log.lines = []
        said, page, _ = self.run_it(log.drive(20).stand(60).drive(20))
        self.assertIsNone(page)
        self.assertIn("没有可用的驾驶日志", said)


if __name__ == "__main__":
    unittest.main()
