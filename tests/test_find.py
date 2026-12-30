"""The "can it point at the place" evaluation: fair grading, and nothing sent without a yes."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.llm import LLMError  # noqa: E402
from autotest import find, sight  # noqa: E402

BOX = [600, 200, 800, 400]
RIGHT, NOTHING = {"found": "yes", "box": [650, 250, 750, 350]}, {"found": "no", "box": None}


class Reading(unittest.TestCase):
    def test_answers(self):
        self.assertEqual(find.read('好的 {"found": "Yes", "box": [1, 2, 3, 4]}'), ("yes", [1, 2, 3, 4]))
        self.assertEqual(find.read(json.dumps(NOTHING)), ("no", None))
        for reply in ("", "看不到", "{", '{"found": true}', '{"found": "maybe", "box": null}'):
            self.assertEqual(find.read(reply)[0], "unreadable", reply)
        for box in ([1, 2, 3], ["1", 2, 3, 4], {"x": 1}, [True, 2, 3, 4]):
            self.assertIsNone(find.read(json.dumps({"found": "yes", "box": box}))[1], box)

    def test_the_middle_of_the_box_decides(self):
        self.assertTrue(find.points_at([600, 200, 800, 400], BOX))
        self.assertTrue(find.points_at([400, 300, 1000, 300], BOX))         # larger, but in the same place
        self.assertTrue(find.points_at([820, 300, 838, 300], BOX))          # just beside it
        self.assertFalse(find.points_at([840, 300, 860, 300], BOX))
        self.assertFalse(find.points_at([650, 440, 750, 480], BOX))         # below
        self.assertFalse(find.points_at([100, 300, 200, 300], BOX))
        self.assertFalse(find.points_at([300, 300, 1100, 300], BOX))        # pixels
        self.assertFalse(find.points_at(None, BOX))


class FakeModel:
    base_url, model, last_usage = "https://dashscope-intl.example/v1", "fake-vl", {"total_tokens": 900}

    def __init__(self, reply, calls):
        self.reply, self.calls = reply, calls

    def chat(self, messages):
        picture, text = messages[1]["content"]
        self.calls.append((picture["image_url"]["url"], text["text"]))
        reply = self.reply(text["text"], len(self.calls))
        if isinstance(reply, Exception):
            raise reply
        return {"content": reply if isinstance(reply, str) else json.dumps(reply)}


def run_exam(module, folder, reply, calls, *more, typed="YES", prepare=lambda jpg, aspect, covered: jpg):
    """(exit code, report, what was printed) of an exam on made-up pictures and a made-up model"""
    text = io.StringIO()
    with patch.object(sight, "SCENES", folder / "scenes"), patch.object(sight, "image_library"), \
            patch.object(sight, "prepare", prepare), patch.object(sight, "WORKERS", 1), \
            patch.object(sight, "connect", lambda: lambda name=None: FakeModel(reply, calls)), \
            patch("builtins.input", lambda prompt: typed), contextlib.redirect_stdout(text):
        code = module.main([*(["--live"] if reply else []), "--out", str(folder / "out"), *more])
    file = folder / "out" / "report.md"
    return code, file.read_text(encoding="utf-8") if file.exists() else "", text.getvalue()


class Run(unittest.TestCase):
    """Ten pictures with a petrol station, ten without, one of the first ten also asked about a gun shop."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder, self.calls, self.sizes = Path(temp.name), [], []
        drive = self.folder / "scenes" / "drive"
        drive.mkdir(parents=True)
        items = [{"image": f"drive/{i:04}.jpg", "target": "加油站", "kind": "clear" if i < 9 else "hard" if i == 9 else "trap" if i < 13 else "none",
                  "box": BOX if i < 10 else None} for i in range(20)]
        items.append({"image": "drive/0000.jpg", "target": "武器店", "kind": "trap", "box": None})
        lines = []
        for i in range(20):
            (drive / f"{i:04}.jpg").write_bytes(b"%d" % i)
            lines.append(json.dumps({"image": f"{i:04}.jpg", "spatial": {"camera": {"aspect": 1.78}}}))
        (drive / "samples.jsonl").write_text("\n".join(lines) + '\n{"image": "00', encoding="utf-8")
        self.answers = self.folder / "scenes" / "find.json"
        self.answers.write_text(json.dumps(items), encoding="utf-8")
        self.items = items

    def run_main(self, reply=None, *more, typed="YES"):
        def prepare(jpg, aspect, covered):
            self.sizes.append((aspect, covered))
            return jpg
        return run_exam(find, self.folder, reply, self.calls, *more, typed=typed, prepare=prepare)

    def perfect(self, question, call):
        return RIGHT if "加油站" in question and call <= 10 else NOTHING

    def test_a_perfect_model_passes(self):
        code, report, _ = self.run_main(self.perfect)
        self.assertEqual((code, len(self.calls)), (0, 21))
        self.assertIn("| 看得清的地点，找到了 | 9/9", report)
        self.assertIn("| 画面里没有，却说有 | 0/11", report)
        self.assertIn("四项都合格", report)
        self.assertIn("找到 1/1", report)                                    # the hard one is reported on its own
        self.assertEqual(set(self.sizes), {(1.78, find.COVERED)})

    def test_always_yes_fails(self):
        _, report, _ = self.run_main(lambda question, call: RIGHT)
        self.assertIn("| 画面里没有，却说有 | 11/11", report)
        self.assertIn("有不合格的项", report)
        self.assertIn("- drive/0000.jpg 武器店：画面里没有，却指了 [650, 250, 750, 350]", report)

    def test_pointing_elsewhere_or_in_pixels_is_no_hit(self):
        for box, note in (([100, 200, 150, 300], False), ([1200, 500, 1400, 700], True), (None, False)):
            _, report, _ = self.run_main(lambda question, call: {"found": "yes", "box": box} if call <= 10 else NOTHING)
            self.calls.clear()
            self.assertIn("| 找到的，指对了位置 | 0/9", report)
            self.assertEqual("像素坐标" in report, note)

    def test_unsure_and_garbled_count_as_not_found_and_not_as_a_false_alarm(self):
        _, report, _ = self.run_main(lambda question, call: "嗯" if call % 2 else {"found": "unsure", "box": None})
        self.assertIn("| 看得清的地点，找到了 | 0/9", report)
        self.assertIn("| 画面里没有，却说有 | 0/11", report)
        self.assertIn("| 找到的，指对了位置 | — | 至少 90% | 没有数据 |", report)
        self.assertIn("答“看不清” 10 次，读不出 11 次", report)

    def test_missing_answers_give_no_verdict(self):
        code, report, shown = self.run_main(
            lambda question, call: LLMError("http", "HTTP 401 no") if call > 3 else RIGHT)
        self.assertEqual(code, 0)
        self.assertIn("只有 3/21 题有回答", report)
        self.assertNotIn("四项都合格", report)
        self.assertIn("提前停止：HTTP 401", shown)

    def test_nothing_is_sent_without_yes(self):
        code, report, shown = self.run_main(self.perfect, typed="y")
        self.assertEqual((code, self.calls, report), (1, [], ""))
        self.assertIn("将把 20 张游戏画面", shown)
        self.assertIn("共 21 次调用", shown)
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.calls, [])

    def test_saved_replies_give_the_same_report(self):
        _, first, _ = self.run_main(self.perfect)
        _, second, _ = self.run_main(None, "--replies", str(self.folder / "out" / "replies.jsonl"))
        self.assertEqual((first, len(self.calls)), (second, 21))

    def test_the_question_does_not_give_the_answer_away(self):
        self.run_main(self.perfect)
        texts = {text for _, text in self.calls}
        self.assertEqual(len(texts), 2)                                     # only the target differs
        self.assertFalse(any(word in text for text in texts for word in ("clear", "trap", "600", "drive")))

    def test_missing_pictures_are_skipped_and_no_exam_is_said(self):
        (self.folder / "scenes" / "drive" / "0003.jpg").unlink()
        self.assertIn("另有 1 题的图片找不到", self.run_main()[2])
        self.answers.unlink()
        code, _, shown = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("没有考题", shown)


class Covered(unittest.TestCase):
    def test_both_lines_of_subtitles_are_gone(self):
        try:
            cv2 = sight.image_library()
            import numpy as np
        except ImportError:
            self.skipTest("cv2 is not installed")
        ok, jpg = cv2.imencode(".jpg", np.full((900, 1600, 3), 200, np.uint8))
        img = cv2.imdecode(np.frombuffer(sight.prepare(jpg.tobytes(), 16 / 9, find.COVERED), np.uint8), 0)
        self.assertLess(img[int(900 * .905):].max(), 30)
        self.assertGreater(img[:int(900 * .89)].min(), 170)


if __name__ == "__main__":
    unittest.main()
