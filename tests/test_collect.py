"""Saving test pictures during play, against the simulated game. No pixels: a frame is any bytes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from agent import windows
from agent.collect import Album, SceneCollector
from agent.core import GameClient
from agent.llm import LLMChain
from agent.spatial import describe
from agent.vision import Vision
from autotest.world import SimGame

JAM = {"speed_mps": 0, "at_light": True, "view": "",
       "vehicles": [{"ahead": 9, "right": 0}, {"ahead": 16, "right": 0}, {"ahead": -8, "right": 0}],
       "peds": [{"ahead": 12, "right": 5}]}


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.game = SimGame()
        self.game.start()
        self.addCleanup(self.game.stop)
        self.game.scene = JAM
        self.client = GameClient(port=self.game.port).connect()
        self.addCleanup(self.client.close)
        self.wait(lambda: self.client.last_state)
        self.vision = Vision(Mock())
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "scenes"
        self.collector = SceneCollector(self.vision, lambda: self.client, Album(self.folder), interval=.05)
        self.addCleanup(self.collector.stop)

    def wait(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(condition())

    def frame(self, jpg=b"jpg", age=0.0):
        self.vision.frames.append((time.monotonic() - age, jpg))

    def samples(self):
        return [json.loads(l) for l in (self.folder / "samples.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_picture_is_stored_with_usable_measurements(self):
        self.frame(b"old", age=3)
        self.frame(b"now")
        self.assertIsNone(self.collector.collect(self.client))
        [sample] = self.samples()
        self.assertEqual((self.folder / sample["image"]).read_bytes(), b"now")
        self.assertLess(abs(sample["frame_offset_s"]), .6)
        self.assertIn("“前面”：2 辆车，1 名行人", describe(sample["spatial"]))
        self.assertIsNone(sample["at_light"])       # not driving, so the plugin did not check the light

    def test_light_is_recorded_while_the_plugin_drives(self):
        state = dict(self.client.last_state, nav="driving", autopilot=True, at_light=True)
        client = Mock(connected=True, last_state=state, last_state_at=time.monotonic())
        self.frame()
        with patch("agent.collect.snapshot", return_value={}):
            self.assertIsNone(self.collector.collect(client))
        self.assertIs(self.samples()[0]["at_light"], True)

    def test_takes_the_frame_closest_to_the_measurement(self):
        now = time.monotonic()
        self.vision.frames.extend([(now - .5, b"before"), (now + .1, b"closest"), (now + .5, b"after")])
        self.assertEqual(self.vision.nearest(now)[1], b"closest")
        self.assertIsNone(self.vision.nearest(now - 5))

    def test_waits_for_the_next_frame_but_not_forever(self):
        self.frame(b"stale", age=2)
        started = time.monotonic()
        self.assertEqual(self.collector.collect(self.client), "no_frame")
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertFalse(self.folder.exists())

    def test_useless_moments_are_skipped(self):
        self.frame()
        self.assertEqual(self.collector.collect(None), "not_connected")
        self.assertIsNone(self.collector.collect(self.client))
        self.assertEqual(self.collector.collect(self.client), "same_place")
        state = dict(self.client.last_state, in_vehicle=False)
        on_foot = Mock(connected=True, last_state=state, last_state_at=time.monotonic())
        self.assertEqual(self.collector.collect(on_foot), "on_foot")
        paused = Mock(connected=True, last_state=state, last_state_at=time.monotonic() - 9)
        self.assertEqual(self.collector.collect(paused), "game_paused")
        paused.request.assert_not_called()
        self.assertEqual(self.collector.saved, 1)

    def test_no_answer_from_the_game_is_not_an_error(self):
        self.game.mute_acks = True
        self.frame()
        self.assertEqual(self.collector.collect(self.client), "no_measurement")

    def test_measurement_taken_just_before_is_asked_again(self):
        real, calls = self.client.request, []

        def request(kind, **options):
            calls.append(kind)
            return {"ok": False, "error": "rate_limit"} if len(calls) == 1 else real(kind, **options)
        self.vision.frames.append((time.monotonic() + .3, b"jpg"))
        with patch.object(self.client, "request", side_effect=request):
            self.assertIsNone(self.collector.collect(self.client))
        self.assertEqual(calls, ["get_spatial"] * 2)

    def test_runs_by_itself_up_to_the_limit(self):
        self.collector.limit = 3
        with patch.object(self.vision, "nearest", return_value=(0.0, b"jpg")), \
                patch("agent.collect.math.dist", return_value=100):
            self.collector.start()
            self.wait(lambda: self.collector.saved == 3)
            time.sleep(.2)
        self.assertEqual([s["image"] for s in self.samples()], ["0001.jpg", "0002.jpg", "0003.jpg"])

    def test_full_disk_stops_saving_only(self):
        self.frame()
        with patch.object(Path, "write_bytes", side_effect=OSError("disk full")), patch("builtins.print") as out:
            self.collector._run()       # returns instead of trying again
        self.assertIn("disk full", str(out.call_args))
        self.assertTrue(self.client.connected)


class LauncherTests(unittest.TestCase):
    def launch(self, answer, watch="", protect=""):
        with TemporaryDirectory() as tmp, patch.dict("os.environ", {"GTA_VISION_START": "1"}), \
                patch.object(windows, "TOOLS", Path(tmp)), patch.object(windows, "Agent") as agent, \
                patch.object(windows, "select_models", return_value=LLMChain([])), \
                patch("agent.vision.start", return_value=Mock()), patch("builtins.print"), \
                patch("agent.collect.SceneCollector") as collector, patch("agent.standing.StandWatch") as self.watch, \
                patch("builtins.input", side_effect=[protect, answer, watch, "退出"]):
            for helper in (collector, self.watch):
                helper.return_value.start.return_value = helper.return_value
            windows.main()
            return agent, collector

    def test_enter_saves_and_n_does_not(self):
        agent, collector = self.launch("")
        self.assertIs(collector.call_args.args[1](), agent.return_value.client)
        collector.return_value.stop.assert_called_once()
        self.assertFalse(self.launch("n")[1].called)

    def test_test_drives_are_protected_unless_declined(self):
        for typed, expected in (("", True), ("YES", True), ("n", False), (" N ", False)):
            self.assertIs(self.launch("n", protect=typed)[0].call_args.kwargs["protect"], expected)

    def test_pictures_of_stops_are_sent_only_after_yes(self):
        for typed in ("", "y", "yes", "是"):
            self.launch("", typed)
            self.watch.assert_not_called()
        _, collector = self.launch("", "YES")
        self.watch.return_value.stop.assert_called_once()
        self.assertIs(self.watch.call_args.args[2], collector.call_args.args[2])        # one folder, numbered together
        self.assertTrue(self.launch("n", "YES")[0].called)
        self.watch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
