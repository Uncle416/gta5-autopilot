"""The picture evaluation: answers derived from measurements, and fair grading of a vision model."""
import base64
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.llm import LLMError  # noqa: E402
from autotest import sight  # noqa: E402
from agent.spatial import _model  # noqa: E402


def thing(right, ahead, z=0, screen=(.5, .5)):
    return {"pos": {"x": right, "y": ahead, "z": z}, "screen": screen and dict(zip("uv", screen)),
            "distance_m": (right ** 2 + ahead ** 2) ** .5}


def sample(cars=(), peds=(), speed=0, light=False, yaw=0, height=2, offset=0, in_vehicle=True, road=(0, 50)):
    """Our car at the origin, driving towards +y, with the camera 6 m behind."""
    return {"at_light": light, "frame_offset_s": offset, "spatial": {
        "ego": {"in_vehicle": in_vehicle, "pos": {"x": 0, "y": 0, "z": 0}, "forward": {"x": 0, "y": 1, "z": 0},
                "right": {"x": 1, "y": 0, "z": 0}, "speed_mps": speed},
        "camera": {"pos": {"x": 0, "y": -6, "z": height}, "rotation_deg": {"x": 0, "y": 0, "z": yaw},
                   "fov_deg": 50, "aspect": 16 / 9},
        "roads": [{"ahead_m": 20, "node": None}, {"ahead_m": 50, "node": road and thing(*road)}],
        "vehicles": list(cars), "peds": list(peds)}}


def answer(key, **kw):
    return sight.truth(sample(**kw)).get(key)


class Truth(unittest.TestCase):
    def test_red_light_only_when_clear_either_way(self):
        self.assertEqual(answer("red", light=True), "yes")
        self.assertEqual(answer("red", speed=6), "no")
        self.assertIsNone(answer("red", speed=3))
        self.assertIsNone(answer("red", speed=0))              # queue, junction or red light: unknown
        self.assertIsNone(answer("red", light=None))
        self.assertIsNone(answer("red", light=True, speed=3))  # the flag may be a second old

    def test_car_in_front(self):
        for ahead, expected in ((8, "near"), (11.5, "present"), (13, "far"), (30, "far")):
            self.assertEqual(answer("lead", cars=[thing(0, ahead)]), expected, ahead)
        self.assertEqual(answer("lead", cars=[thing(.5, 20), thing(-1, 7), thing(4, 5)]), "near")

    def test_no_car_in_front_must_be_certain(self):
        self.assertEqual(answer("lead"), "none")
        self.assertEqual(answer("lead", cars=[thing(5, 15), thing(0, -8)]), "none")
        self.assertEqual(answer("lead", cars=[thing(0, 15, z=8)]), "none")             # on a bridge above
        self.assertIsNone(answer("lead", cars=[thing(2.5, 15)]))                       # same lane on a bend?
        self.assertIsNone(answer("lead", cars=[thing(-5, 20)], road=(-10, 23)))        # the road bends away
        self.assertIsNone(answer("lead", road=None))
        self.assertEqual(answer("lead", cars=[thing(0, 20)], road=(-10, 23)), "far")
        self.assertIsNone(answer("lead", cars=[thing(0, 35)]))
        self.assertIsNone(answer("lead", cars=[thing(9, -y) for y in range(10, 20)]))  # ten cars, all close by
        self.assertEqual(answer("lead", cars=[thing(9, -y) for y in range(36, 46)]), "none")

    def test_a_car_hidden_by_our_own_is_not_asked_about(self):
        self.assertEqual(answer("lead", cars=[thing(0, 8)], height=2), "near")
        self.assertIsNone(answer("lead", cars=[thing(0, 8)], height=1))

    def test_walkers(self):
        self.assertEqual(answer("walker"), "no")
        self.assertEqual(answer("walker", peds=[thing(5, 15)]), "yes")
        for unclear in (thing(5, 25), thing(5, 15, screen=(.99, .5)), thing(1, 2, screen=(.5, .95)),
                        thing(5, 15, z=8), thing(5, -3)):
            self.assertIsNone(answer("walker", peds=[unclear]), unclear)
        self.assertEqual(answer("walker", peds=[thing(5, 15, screen=None)]), "no")
        self.assertIsNone(answer("walker", peds=[thing(5, -y, screen=None) for y in range(10, 20)]))
        self.assertEqual(answer("walker", cars=[thing(5, 15)], peds=[thing(5, 15)]), "no")     # sits in the car

    def test_an_animal_is_no_pedestrian(self):
        self.assertEqual(_model("a_c_rabbit_01"), -541762431)      # as recorded by the plugin
        rabbit = dict(thing(5, 15), model=_model("a_c_rabbit_01"))
        self.assertEqual(answer("walker", peds=[rabbit]), "no")
        self.assertEqual(answer("walker", peds=[rabbit, dict(thing(3, 12), model=1)]), "yes")

    def test_pictures_that_do_not_show_the_road_ahead_are_left_out(self):
        self.assertTrue(sight.truth(sample(speed=6)))
        for unusable in ({"yaw": 90}, {"yaw": 180}, {"offset": -.4}, {"in_vehicle": False}):
            self.assertEqual(sight.truth(sample(speed=6, **unusable)), {}, unusable)


class PreparedPicture(unittest.TestCase):
    def test_title_bar_and_subtitles_are_gone(self):
        try:
            cv2 = sight.image_library()
            import numpy as np
        except ImportError:
            self.skipTest("cv2 is not installed")
        img = np.full((740, 1280, 3), 128, np.uint8)
        img[:20] = img[-40:] = 255                  # white title bar above 16:9, white subtitles
        jpg = cv2.imencode(".jpg", img)[1].tobytes()
        out = cv2.imdecode(np.frombuffer(sight.prepare(jpg, 16 / 9), np.uint8), cv2.IMREAD_GRAYSCALE)
        self.assertEqual(out.shape, (720, 1280))
        self.assertLess(abs(int(out[2:660].min()) - 128), 12)
        self.assertLess(abs(int(out[2:660].max()) - 128), 12)
        self.assertLess(out[680:].max(), 12)


class FakeModel:
    """Finds the picture by its bytes and answers with `reply(answers)`."""
    model, base_url = "fake-vl", "https://example.invalid/v1"

    def __init__(self, truths, reply, calls):
        self.truths, self.reply, self.calls, self.last_usage = truths, reply, calls, {}

    def chat(self, messages):
        self.calls.append(messages)
        image, text = messages[1]["content"]
        name = base64.b64decode(image["image_url"]["url"].split(",")[1]).decode()
        self.last_usage = {"total_tokens": 100}
        asked = re.findall(r"^(\w+)：", text["text"], re.M)
        return {"content": self.reply({key: self.truths[name][key] for key in asked})}


SCENES = {"0001.jpg": sample(light=True, cars=[thing(0, 8)]),
          "0002.jpg": sample(speed=10, peds=[thing(5, 15)]),
          "0003.jpg": sample(speed=10, cars=[thing(0, 20)]),
          "0004.jpg": sample(speed=10, yaw=180)}


class Runs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        session = self.folder / "scenes" / "drive1"
        session.mkdir(parents=True)
        lines = [json.dumps({"image": name, **scene}) for name, scene in SCENES.items()]
        (session / "samples.jsonl").write_text("\n".join(lines) + '\n{"image": "00', encoding="utf-8")
        for name in SCENES:
            (session / name).write_bytes(name.encode())
        self.calls = []

    def run_sight(self, reply, *args, typed="YES"):
        """Returns (exit code, report or None)."""
        truths = {name: sight.truth(scene) for name, scene in SCENES.items()}
        out = self.folder / "out"
        with patch.object(sight, "SCENES", self.folder / "scenes"), patch.object(sight, "image_library"), \
                patch.object(sight, "prepare", lambda jpg, aspect: jpg), patch.object(sight, "WORKERS", 1), \
                patch.object(sight, "connect", lambda: lambda: FakeModel(truths, reply, self.calls)), \
                patch("builtins.input", lambda prompt: typed), contextlib.redirect_stdout(io.StringIO()):
            code = sight.main([*args, "--out", str(out)])
        report = out / "report.md"
        return code, report.read_text(encoding="utf-8") if report.exists() else None

    def rows(self, report):
        return {row[1].strip(): [cell.strip().split("（")[0] for cell in row[2:-1]]
                for row in (line.split("|") for line in report.splitlines()) if len(row) == 9}

    def test_a_perfect_model(self):
        code, report = self.run_sight(json.dumps, "--live")
        rows = self.rows(report)
        self.assertEqual(code, 0)
        self.assertEqual(rows["等红灯"], ["1/1", "2/2", "100%", "0", "0", "0"])
        self.assertEqual(rows["前方有车"], ["2/2", "1/1", "100%", "0", "0", "0"])
        self.assertEqual(rows["附近行人"], ["1/1", "2/2", "100%", "0", "0", "0"])
        self.assertIn("300 token", report)
        self.assertIn("答错的 0 处", report)
        self.assertEqual(len(self.calls), 3)            # the turned camera is not asked about

    def test_always_yes_is_worth_nothing(self):
        def yes(answers):
            return json.dumps({key: "near" if key == "lead" else "yes" for key in answers})
        _, report = self.run_sight(yes, "--live")
        rows = self.rows(report)
        self.assertEqual([rows[title][2] for title, *_ in sight.QUESTIONS.values()], ["50%"] * 3)
        self.assertIn("drive1/0002.jpg 等红灯：实测“否”，模型答“是”", report)
        self.assertIn("远近不对", report)

    def test_unsure_garbled_and_missing_answers_are_not_errors(self):
        for text, column in (('```json\n{"red": "unsure", "lead": "Unsure", "walker": "unsure"}\n```', 3),
                             ("好的，我看到一辆车", 4), ('{"red": "maybe", "lead": 3}', 4), ("{broken}", 4)):
            code, report = self.run_sight(lambda answers: text, "--live")
            self.assertEqual(code, 0)
            self.assertEqual(self.rows(report)["等红灯"][column], "3", text)
            self.assertIn("答错的 0 处", report)

    def test_unreachable_model_is_tried_twice_and_reported_as_outage(self):
        def fail(answers):
            raise LLMError("timeout", "vision no answer")
        code, report = self.run_sight(fail, "--live")
        self.assertEqual((code, len(self.calls)), (1, 6))
        self.assertEqual(self.rows(report)["等红灯"], ["—", "—", "—", "0", "0", "3"])

    def test_a_wrong_key_stops_early(self):
        def refuse(answers):
            raise LLMError("http", "vision HTTP 401 invalid key")
        self.assertEqual(self.run_sight(refuse, "--live")[0], 1)
        self.assertEqual(len(self.calls), 1)

    def test_nothing_is_sent_without_yes(self):
        self.assertEqual(self.run_sight(json.dumps, "--live", typed="y"), (1, None))
        self.assertEqual(self.run_sight(json.dumps), (0, None))         # offline overview
        self.assertEqual(self.calls, [])

    def test_saved_replies_give_the_same_report(self):
        live = self.run_sight(lambda answers: json.dumps(dict(answers, red="yes")), "--live")
        self.assertEqual(self.run_sight(None, "--replies", str(self.folder / "out" / "replies.jsonl")), live)
        self.assertEqual(len(self.calls), 3)

    def test_two_wordings_are_compared_on_the_same_pictures(self):
        def learns(answers):                    # wrong about cars ahead until the lanes are explained
            clear = "车道线" in self.calls[-1][1]["content"][1]["text"]
            return json.dumps(dict(answers, lead=answers["lead"] if clear else "far"))
        code, report = self.run_sight(learns, "--live", "--wording", "both")
        self.assertEqual((code, len(self.calls)), (0, 6))
        self.assertIn("3 张图", report)
        self.assertIn("| 前方有车 | 3 | 1 | 0 | 100% |", report)
        self.assertIn("| 等红灯 | 3 | 0 | 0 | — |", report)
        self.assertIn("## 旧问法答错的 2 处", report)       # one wrong, one right with the wrong distance
        self.assertIn("## 新问法答错的 0 处", report)
        again = self.run_sight(None, "--replies", str(self.folder / "out" / "replies.jsonl"))
        self.assertEqual(again, (code, report))

    def test_the_question_does_not_give_the_answer_away(self):
        self.run_sight(json.dumps, "--live")
        texts = {json.dumps([m[0]["content"], m[1]["content"][1]["text"]]) for m in self.calls}
        self.assertEqual(len(texts), 1)                 # three pictures with different answers, one text


class Mix(unittest.TestCase):
    """Choosing by place and light, then asking about exactly that choice."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.calls = Path(folder.name), []
        session = self.folder / "scenes" / "drive1"
        session.mkdir(parents=True)
        lines = []
        for name, y in ((n, y) for y in (0, 700, 2000) for n in "abcd"):
            scene = json.loads(json.dumps(sample(speed=10)))
            data = scene["spatial"]
            for pos in (data["ego"]["pos"], data["camera"]["pos"], data["roads"][1]["node"]["pos"]):
                pos["y"] += y
            image = f"{name}{y}.jpg"
            lines.append(json.dumps({"image": image, **scene}))
            (session / image).write_bytes(image.encode())
        (session / "samples.jsonl").write_text("\n".join(lines), encoding="utf-8")

    def choose(self, *args):
        with patch.object(sight, "SCENES", self.folder / "scenes"), patch.object(sight, "LOGS", self.folder / "logs"), \
                patch.object(sight, "_brightness", lambda p: 20 if p.path.name[0] in "ab" else 120), \
                contextlib.redirect_stdout(io.StringIO()):
            code = sight.main(list(args))
        return code, json.loads((self.folder / "scenes" / sight.CHOSEN).read_text(encoding="utf-8"))

    def test_places_and_light_are_balanced(self):
        code, chosen = self.choose("--mix", "4")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(chosen.values()), sorted([["城里", "亮"], ["城里", "暗"], ["城外", "亮"], ["城外", "暗"]]))

    def test_pictures_asked_about_before_are_left_out(self):
        old = self.folder / "logs" / "sight-1"
        old.mkdir(parents=True)
        (old / "replies.jsonl").write_text(json.dumps({"image": "drive1/a0.jpg"}), encoding="utf-8")
        _, chosen = self.choose("--mix", "8")
        self.assertNotIn("drive1/a0.jpg", chosen)
        self.assertEqual(len(chosen), 7)

    def test_only_the_chosen_ones_are_asked_and_reported_by_scene(self):
        self.choose("--mix", "4")
        truths = {f"{n}{y}.jpg": sight.truth(sample(speed=10)) for n in "abcd" for y in (0, 700, 2000)}
        out = self.folder / "out"
        with patch.object(sight, "SCENES", self.folder / "scenes"), patch.object(sight, "image_library"), \
                patch.object(sight, "prepare", lambda jpg, aspect: jpg), patch.object(sight, "WORKERS", 1), \
                patch.object(sight, "connect", lambda: lambda: FakeModel(truths, json.dumps, self.calls)), \
                patch("builtins.input", lambda prompt: "YES"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sight.main(["--live", "--chosen", "--out", str(out)]), 0)
        self.assertEqual(len(self.calls), 4)
        report = (out / "report.md").read_text(encoding="utf-8")
        for scene in ("城里", "城外", "亮", "暗"):
            self.assertIn(f"| 等红灯 | {scene} | — | 2/2", report)


class Choice(unittest.TestCase):
    def test_a_small_run_still_has_both_answers_of_every_question(self):
        pictures = [sight.Picture(str(i), None, 1, {"red": "yes" if i == 50 else "no",
                                                    "lead": "far" if i % 9 == 0 else "none",
                                                    "walker": "yes" if i in (30, 31) else "no"}) for i in range(70)]
        chosen = sight.pick(pictures, 6)
        self.assertEqual(len(chosen), 6)
        for key in sight.QUESTIONS:
            self.assertEqual({sight.positive(p.answers[key]) for p in chosen}, {True, False}, key)
        self.assertEqual(sight.pick(pictures, 500), pictures)

    def test_interval_is_wide_for_few_pictures(self):
        low, high = sight.wilson(7, 9)
        self.assertAlmostEqual(low, .453, places=2)
        self.assertAlmostEqual(high, .937, places=2)
        self.assertLessEqual(sight.wilson(3, 3)[1], 1)

    def test_a_small_difference_may_be_chance(self):
        self.assertEqual(sight.chance(1, 1), 1)
        self.assertAlmostEqual(sight.chance(0, 5), .0625)
        self.assertAlmostEqual(sight.chance(8, 1), .039, places=3)


if __name__ == "__main__":
    unittest.main()
