"""Looks when the car stands, asks what the exam asked, writes the answer down, and gets the car free if something blocks the way."""
import contextlib
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent import standing
from agent.collect import Album
from agent.core import Agent, GameClient
from agent.gazetteer import Gazetteer
from agent.llm import LLMError
from agent.standing import Standing, StandWatch
from autotest import patrol, shadow
from autotest.world import SimGame
from tests.test_patrol import Log

STATE = {"nav": "driving", "autopilot": True, "in_vehicle": True, "blocked": None, "speed_mps": 0, "at_light": False, "queuing": False,
         "pos": {"x": 0, "y": 0, "z": 0}, "current": {"dist_m": 900}}


class When(unittest.TestCase):
    def looks(self, *stretches):
        """[(second, reason)] for stretches of (seconds, changes to the state)."""
        watch, now, found = Standing(), 0, []
        for seconds, changes in stretches:
            for _ in range(seconds):
                now += 1
                reason = watch.feed(now, {**STATE, **changes})
                if reason:
                    found.append((now, reason))
        return found

    def test_once_per_stop_after_eight_seconds(self):
        moving, elsewhere = {"speed_mps": 9}, {"pos": {"x": 50, "y": 0, "z": 0}}
        self.assertEqual(self.looks((60, {})), [(9, "unknown")])
        self.assertEqual(self.looks((8, {}), (3, moving), (8, {})), [])
        self.assertEqual(self.looks((20, {}), (3, moving), (20, {})), [(9, "unknown")])         # still the same place
        self.assertEqual(self.looks((20, {}), (3, moving), (20, elsewhere)), [(9, "unknown"), (32, "unknown")])

    def test_only_while_the_autopilot_drives(self):
        for changes in ({"nav": "waiting"}, {"nav": "parked"}, {"autopilot": False}, {"in_vehicle": False}, {"blocked": "no_vehicle"},
                        {"pulling_over": True}, {"current": {"dist_m": 30}}, {"current": None}, {"pos": None}):
            self.assertEqual(self.looks((60, changes)), [], changes)

    def test_known_waits_are_a_sample(self):
        light, queue = {"at_light": True}, {"queuing": True}
        self.assertEqual(self.looks((60, light)), [(9, "light")])
        self.assertEqual(self.looks((20, light), (20, queue)), [(9, "light")])
        self.assertEqual(self.looks((20, light), (20, {})), [(9, "light"), (29, "unknown")])    # the plugin lost sight of the light
        far = [(20, {**light, "pos": {"x": 100 * i, "y": 0, "z": 0}}) for i in range(8)]
        self.assertEqual([t for t, _ in self.looks(*far)], [9, 129])          # at most one in two minutes

    def test_a_pause_is_not_standing(self):
        watch = Standing()
        self.assertEqual([watch.feed(t, STATE) for t in (1, 5, 300, 304, 307)], [None] * 5)
        self.assertEqual(watch.feed(309, STATE), "unknown")


class Watching(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.game = SimGame(speed_mps=0)
        self.game.start()
        self.addCleanup(self.game.stop)
        self.game.scene = {"speed_mps": 0, "at_light": False, "view": "", "vehicles": [{"ahead": 6, "right": 0}], "peds": []}
        self.log = self.folder / "agent-drive.jsonl"
        self.client = GameClient(port=self.game.port, log_path=self.log).connect()
        self.addCleanup(self.client.close)
        self.client.request("set_route", mode="replace", autostart=True, mission_id="m",
                            stops=[{"id": "a", "name": "机场", "x": 900, "y": 0, "z": 30}])
        self.model = Mock(last_usage={"total_tokens": 1200})
        self.model.chat.return_value = {"content": '{"see": "放下的栏杆", "cause": "barrier"}'}
        eyes = Mock(model=Mock(base_url="https://dashscope-intl.example/v1", api_key="k", model="m"))
        eyes.nearest.return_value = (.1, b"jpg")
        self.album = Album(self.folder / "scenes" / "drive")
        self.watch = StandWatch(eyes, lambda: self.client, self.album)
        self.watch.model = self.model
        self.addCleanup(self.watch.stop)
        for change in (patch.object(standing, "STILL_S", .3), patch.object(standing, "game_only", lambda jpg, aspect, covered: jpg)):
            change.start()
            self.addCleanup(change.stop)

    def wait(self, condition):
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(condition())

    def lines(self, direction):
        return [json.loads(r["line"]) for r in map(json.loads, self.log.read_text(encoding="utf-8").splitlines()) if r["dir"] == direction]

    def notes(self):
        return [n for n in self.lines("local") if n["type"] == "standing"]

    def test_from_the_stop_to_the_report(self):
        self.watch.start()
        self.wait(self.notes)
        time.sleep(.5)
        self.game.pos[0] += 200         # the car got away
        self.wait(lambda: self.client.last_state["pos"]["x"] > 100)
        time.sleep(.2)
        note = self.notes()[0]
        self.assertEqual({k: note[k] for k in ("reason", "image", "cause", "see", "tokens", "still_there")},
                         {"reason": "unknown", "image": "0001.jpg", "cause": "barrier", "see": "放下的栏杆", "tokens": 1200, "still_there": True})
        self.assertIn("正前方 6 米有车", self.model.chat.call_args.args[0][1]["content"][1]["text"])
        # Nobody was told to get the car free, so it is left alone: apart from the route of this test, only questions went to the game.
        self.assertEqual({m["type"] for m in self.lines("send")}, {"set_route", "get_spatial"})

        self.client.close()
        (self.folder / "scenes" / patrol.ANSWERS).write_text(json.dumps({"drive/0001.jpg": ["barrier", "真有栏杆"]}), encoding="utf-8")
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            self.assertEqual(shadow.main(["--logs", str(self.folder), "--scenes", str(self.folder / "scenes"), "--out", str(self.folder / "out")]), 0)
        self.assertIn("模型有 1 次说被挡住，看图核实 1 次是真的", text.getvalue())
        page = (self.folder / "out" / "report.html").read_text(encoding="utf-8")
        self.assertIn("门或栏杆：放下的栏杆", page)
        self.assertIn("正前方 6 米有车", page)

    def test_only_something_fixed_gets_the_car_free(self):
        self.watch.get_free = Mock(return_value="reverse")
        state = {**STATE, "drive_style": "standard"}
        for reason, cause, there, asked in (("unknown", "barrier", True, 1), ("unknown", "obstacle", True, 1), ("unknown", "car", True, 0),
                                            ("unknown", "light", True, 0), ("unknown", "free", True, 0), ("unknown", "unsure", True, 0),
                                            ("light", "barrier", True, 0), ("queue", "obstacle", True, 0), ("unknown", "barrier", False, 0)):
            with self.subTest(reason=reason, cause=cause, there=there):
                self.watch.get_free.reset_mock()
                self.watch.standing.at = (0, 0)

                def answer(*_, **__):
                    if not there:
                        self.watch.standing.at = (50, 0)        # it drove on while the model was thinking
                    return {"content": json.dumps({"see": "铁门", "cause": cause})}
                self.model.chat.side_effect = answer
                self.watch._note(self.client, state, reason)
                self.assertEqual(self.watch.get_free.call_count, asked)
                self.assertEqual(self.notes()[-1].get("did"), "reverse" if asked else None)
                time.sleep(.01)
        self.watch.standing.at = (0, 0)
        self.model.chat.side_effect = None
        self.watch._note(self.client, state, "unknown")
        self.watch.get_free.assert_called_with(state, "放下的栏杆")

    def test_no_picture_no_question(self):
        self.watch.vision.nearest.return_value = None
        self.watch.start()
        self.wait(self.notes)
        self.assertEqual(self.notes(), [{"type": "standing", "reason": "unknown", "skipped": "no_frame"}])
        self.model.chat.assert_not_called()

    def test_trouble_is_written_down_and_a_refused_key_ends_it(self):
        state = {**STATE, "drive_style": "standard"}
        for error, noted in ((LLMError("network", "gone"), "network"), (LLMError("http", "vision HTTP 401 sk-secret"), "HTTP 401"),
                             (LLMError("http", "vision HTTP 401 sk-secret"), "HTTP 401"), (RuntimeError("x"), "RuntimeError")):
            self.model.chat.side_effect = error
            self.watch._note(self.client, state, "unknown")
            self.assertEqual(self.notes()[-1]["error"], noted)
            time.sleep(.01)
        self.assertFalse(self.watch._stop.is_set())
        self.model.chat.side_effect = LLMError("http", "vision HTTP 401 sk-secret")
        with patch("builtins.print") as said:
            self.watch._note(self.client, state, "unknown")
        self.assertTrue(self.watch._stop.is_set())
        self.assertIn("本次不再看", said.call_args.args[0])
        self.assertNotIn("sk-secret", self.log.read_text(encoding="utf-8"))

    def test_the_limit_holds(self):
        self.watch.limit = 0
        self.watch.start()
        time.sleep(.8)
        self.model.chat.assert_not_called()


class Blocked(unittest.TestCase):
    """The whole way: the car stands in front of a gate, the picture shows it, and the car takes the line to the same stop."""
    def drive(self, answer="barrier", lang="zh", mission="m", stops=1, **options):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.game = SimGame(blocked_legs=(1,), speedup=40, **options)
        self.game.start()
        self.addCleanup(self.game.stop)
        self.said = []
        self.agent = Agent(Gazetteer(), None, self.said.append, port=self.game.port, async_llm=False, reconnect=False, lang=lang,
                           log_path=str(Path(temp.name) / "agent-x.jsonl"))
        self.addCleanup(self.agent.close)
        self.assertTrue(self.agent.connect())
        self.agent.mission_id = mission
        self.agent.client.request("set_route", mode="replace", autostart=True, mission_id="m", stops=[
            {"id": f"s{i}", "name": f"第{i}站", "x": 900 * i, "y": 0, "z": 30} for i in range(1, stops + 1)])
        eyes = Mock(model=Mock(base_url="https://dashscope-intl.example/v1", api_key="k", model="m"))
        eyes.nearest.return_value = (.1, b"jpg")
        watch = StandWatch(eyes, lambda: self.agent.client, Album(Path(temp.name) / "scenes"), self.agent.get_free)
        watch.model = Mock(last_usage={})
        watch.model.chat.return_value = {"content": json.dumps({"see": "关着的铁门", "cause": answer})}
        self.addCleanup(watch.stop)
        for change in (patch.object(standing, "STILL_S", .3), patch.object(standing, "game_only", lambda jpg, aspect, covered: jpg)):
            change.start()
            self.addCleanup(change.stop)
        watch.start()

    def wait_said(self, words, timeout=6):
        deadline = time.monotonic() + timeout
        while not any(words in s for s in self.said) and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertTrue(any(words in s for s in self.said), self.said)

    def test_backs_up_and_goes_round_to_the_same_stop(self):
        self.drive()
        self.wait_said("前面过不去（关着的铁门）。我倒点车，沿导航线换条路走。")
        self.wait_said("已到达第1站")
        self.assertFalse([s for s in self.said if "跳过" in s or "卡住" in s])

    def test_no_room_behind_or_no_line_is_no_reason_to_skip(self):
        self.drive(get_free="line", gps_line=False)
        self.wait_said("后面也没地方倒车")
        time.sleep(.5)
        self.assertEqual([s["id"] for s in self.game.queue], ["s1"])
        self.assertFalse([s for s in self.said if "跳过" in s])

    def test_tried_often_enough_it_is_put_on_a_free_road_and_tries_again(self):
        self.drive(get_free="stuck")
        self.wait_said("我把车挪到附近空着的路上，沿导航线再试一次")
        self.wait_said("已到达第1站")
        self.assertFalse([s for s in self.said if "跳过" in s or "前面过不去" in s])

    def test_a_trip_set_on_the_map_gets_help_too(self):
        self.drive(lang="en", mission=None)
        self.wait_said("Something blocks the way. I am backing up a little")
        self.wait_said("Arrived at")

    def test_an_answer_for_the_last_stop_or_an_older_plugin_does_nothing(self):
        self.drive(answer="car", stops=2)
        deadline = time.monotonic() + 4
        while not (self.game.standing and self.agent.client.last_state) and time.monotonic() < deadline:
            time.sleep(.02)
        state = dict(self.agent.client.last_state, current={"id": "s0"})
        self.assertEqual(self.agent.get_free(state, "门"), "stale_stop")
        self.assertEqual(self.agent.get_free({**state, "mission_id": "old"}, "门"), "stale_mission")
        self.game.get_free = None
        state["current"] = {"id": "s1"}
        self.assertEqual(self.agent.get_free(state, "门"), "unknown_type")
        self.assertTrue(self.game.standing)
        self.assertFalse([s for s in self.said if "前面过不去" in s])


class Grading(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def looks(self, log, judged=()):
        """Reads a log in which every look has a picture."""
        drive = log.read(self.folder)
        scenes = self.folder / "scenes" / drive.name
        scenes.mkdir(parents=True, exist_ok=True)
        for i in range(1, 100):
            (scenes / f"{i:04}.jpg").write_bytes(b"jpg")
        (scenes.parent / patrol.ANSWERS).write_text(json.dumps({f"{drive.name}/{k}": v for k, v in dict(judged).items()}), encoding="utf-8")
        return shadow.looks(drive, scenes.parent)

    @staticmethod
    def look(log, number, cause, reason="unknown", **more):
        log.add({"type": "standing", "reason": reason, "image": f"{number:04}.jpg", "cause": cause, "see": "墙", "seconds": 2.0,
                 "still_there": True, **more}, "local")
        return log

    def test_what_happened_afterwards(self):
        log = self.look(Log().drive(20).stand(10), 1, "obstacle").stand(14).event("recovery", action="reverse").stand(6).drive(20)
        look, = self.looks(log, {"0001.jpg": ["obstacle", "顶着墙"]})
        self.assertEqual(patrol.ending(look.stop)[0], "reverse")
        self.assertAlmostEqual(look.longer, 20, delta=2)
        self.assertAlmostEqual(look.stop.seconds, 31, delta=2)
        self.assertEqual((look.fixed, look.said_fixed, look.stop.goal), (True, True, "机场"))

    def test_only_what_is_known_counts(self):
        log = Log().drive(20)
        for number, reason in enumerate(("light", "queue", "unknown", "unknown", "unknown"), 1):
            self.look(log.stand(10), number, "free", reason).drive(20)
        found = self.looks(log, {"0003.jpg": ["car", ""], "0004.jpg": ["unclear", ""]})
        self.assertEqual([k.fixed for k in found], [False, False, False, None, None])
        self.assertIn("还有 1 张没有看图核实", " ".join(shadow.summary(found)))

    def verdict(self, fixed, waits):
        """fixed and waits: what the model said, for stops with and without something in the way."""
        def look(cause, true):
            return shadow.Look(Mock(cause=true), "unknown", 0, cause)
        return shadow.verdict([look(c, "obstacle") for c in fixed] + [look(c, "light") for c in waits])[1]

    def test_the_bar_is_fixed_and_needs_enough_pictures(self):
        good, waits = ["barrier"] * 8 + ["free"] * 2, ["obstacle"] * 3 + ["light"] * 57
        self.assertIn("两项都过线", self.verdict(good, waits))
        self.assertIn("不能让看图决定", self.verdict(good, ["obstacle"] + waits))
        self.assertIn("不能让看图决定", self.verdict(good + ["car"], waits))
        self.assertIn("再攒 1 张被挡住的", self.verdict(good[1:], waits))
        self.assertIn("再攒 10 张被挡住的、58 张不用管的", self.verdict([], ["light"] * 2))

    def test_the_report_says_what_was_done(self):
        log = self.look(Log().drive(20).stand(10), 1, "barrier", did="reverse").event("recovery", action="reverse").drive(30)
        log = self.look(log.stand(10), 2, "obstacle", did="not_stuck").drive(20)
        found = self.looks(log)
        self.assertIn("看图之后让车脱困 1 次：倒车换路 1 次。", shadow.summary(found))
        page = shadow.report(found, self.folder / "scenes", patrol.Gazetteer())
        self.assertIn("门或栏杆：墙，2.0 秒。倒车换路", page)
        self.assertIn("插件没有照做（not_stuck）", page)
        self.assertNotIn("没有让车做任何动作", page)

    def test_no_answer_is_reported_but_not_graded(self):
        log = Log().drive(20).stand(10)
        log.add({"type": "standing", "reason": "light", "skipped": "no_frame"}, "local")
        found = self.looks(log.stand(5).drive(5))
        page = shadow.report(found, self.folder / "scenes", patrol.Gazetteer())
        self.assertIn("no_frame", page)
        self.assertIn("图还不够", page)
        self.assertEqual(shadow.main(["--logs", str(self.folder / "nothing")]), 1)


if __name__ == "__main__":
    unittest.main()
