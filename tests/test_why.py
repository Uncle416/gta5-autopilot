"""The "why is the car standing" evaluation: fair grading, no hints in the question, and nothing sent without a yes."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.llm import LLMError  # noqa: E402
from autotest import sight, why  # noqa: E402
from tests.test_find import run_exam  # noqa: E402

# Ten pictures with something fixed in the way (one of them hard), twenty without (five of them traps).
KINDS = [("clear", ["obstacle"])] * 7 + [("clear", ["barrier"])] * 2 + [("hard", ["obstacle"])] \
    + [("clear", ["light"])] * 5 + [("clear", ["car", "light"])] * 5 + [("clear", ["free"])] * 5 + [("trap", ["free"])] * 5


def say(cause, see="路"):
    return {"see": see, "cause": cause}


class Reading(unittest.TestCase):
    def test_answers(self):
        self.assertEqual(why.read('好的 {"see": " 花坛 ", "cause": "Obstacle"}'), ("obstacle", "花坛"))
        self.assertEqual(why.read('{"cause": "unsure"}'), ("unsure", ""))
        for reply in ("", "墙", "{", '{"cause": null}', '{"cause": "wall"}', '{"cause": ["car"], "see": 3}'):
            self.assertEqual(why.read(reply), ("unreadable", ""), reply)


class Run(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder, self.calls = Path(temp.name), []
        drive = self.folder / "scenes" / "drive"
        drive.mkdir(parents=True)
        lines, items = [], []
        ego = {"pos": {"x": 0, "y": 0, "z": 0}, "forward": {"x": 0, "y": 1, "z": 0}, "right": {"x": 1, "y": 0, "z": 0},
               "speed_mps": 0, "in_vehicle": True}
        for i, (kind, answers) in enumerate(KINDS):
            (drive / f"{i:04}.jpg").write_bytes(b"%d" % i)
            cars = [{"handle": 1, "pos": {"x": 0, "y": 6, "z": 0}, "distance_m": 6}] if answers[0] == "car" else []
            lines.append(json.dumps({"image": f"{i:04}.jpg", "at_light": answers[0] == "light", "queuing": False,
                                     "spatial": {"camera": {"aspect": 1.78}, "ego": ego, "vehicles": cars, "peds": []}}))
            items.append({"image": f"drive/{i:04}.jpg", "kind": kind, "answers": answers, "note": f"备注{i}"})
        (drive / "samples.jsonl").write_text("\n".join(lines), encoding="utf-8")
        (self.folder / "scenes" / "why.json").write_text(json.dumps(items), encoding="utf-8")

    def run_main(self, reply=None, *more, **options):
        return run_exam(why, self.folder, reply, self.calls, *more, **options)

    def number(self, call):
        return (call - 1) // 2          # each picture is asked about twice in a row

    def perfect(self, question, call):
        return say(KINDS[self.number(call)][1][-1])         # any accepted cause will do

    def test_a_perfect_model_passes(self):
        code, report, _ = self.run_main(self.perfect)
        self.assertEqual((code, len(self.calls)), (0, 60))
        for way in ("只看图", "加实测"):
            part = report.split(f"## {way}，")[1].split("\n## ")[0]
            self.assertIn("| 被固定的东西挡住，看得清，认出来了 | 9/9", part)
            self.assertIn("| 只是在等或前面是空的，却说被挡住 | 0/20", part)
            self.assertIn("两项都合格", part)
            self.assertIn("不计入合格线）：认出 1/1", part)
            self.assertIn("具体原因也说对：30/30", part)
        self.assertIn("没有差别", report)

    def test_calling_everything_blocked_fails(self):
        _, report, _ = self.run_main(lambda question, call: say("barrier", "栏杆"))
        self.assertIn("却说被挡住 | 20/20", report)
        self.assertNotIn("两项都合格", report)
        self.assertIn("旁边有栏杆、柱子、护栏的 5/5", report)
        self.assertIn("会让车做错的 20 题：", report)
        self.assertIn("- drive/0010.jpg 备注10：答“门或栏杆”，写的是“栏杆”", report)

    def test_the_wrong_fixed_thing_still_counts_as_blocked(self):
        def reply(question, call):
            fixed = KINDS[self.number(call)][1][0] in why.FIXED
            return say("barrier") if fixed else self.perfect(question, call)
        _, report, _ = self.run_main(reply)
        self.assertIn("两项都合格", report)
        self.assertIn("具体原因也说对：22/30", report)
        self.assertIn("只是原因说得不对的 8 题：", report)

    def test_unsure_and_garbled_neither_find_nor_alarm(self):
        _, report, _ = self.run_main(lambda question, call: "嗯" if self.number(call) % 2 else say("unsure"))
        self.assertIn("认出来了 | 0/9", report)
        self.assertIn("却说被挡住 | 0/20", report)
        self.assertIn("有不合格的项", report)

    def test_what_the_measurement_adds(self):
        def reply(question, call):
            if self.number(call) == 19:                     # a free road: the measurement helps
                return say("car" if "游戏实测" in question else "obstacle")
            if self.number(call) == 0:                      # and here it misleads
                return say("free" if "游戏实测" in question else "obstacle")
            return self.perfect(question, call)
        _, report, _ = self.run_main(reply)
        self.assertIn("改对 1 题，改错 1 题", report)

    def test_the_question_holds_what_the_car_can_measure_and_no_hint(self):
        self.run_main(self.perfect)
        plain, measured = ([text for _, text in self.calls[k::2]] for k in (0, 1))
        self.assertEqual(len(set(plain)), 1)
        self.assertEqual(len(set(measured)), 2)             # only the car ahead makes a difference
        self.assertIn("游戏实测：正前方 6 米有车。", measured[15])
        self.assertIn("游戏实测：正前方 12 米内没有车和人。", measured[10])
        self.assertFalse(any(word in text for text in plain + measured
                             for word in ("clear", "trap", "备注", "at_light", "queuing", "drive", "等灯")))

    def test_a_second_model_gets_the_question_that_decides(self):
        self.run_main(lambda question, call: say("free"), "--model", "a,b")
        self.assertEqual(len(self.calls), 90)
        self.assertEqual(sum("游戏实测" in text for _, text in self.calls), 60)

    def test_missing_answers_give_no_verdict(self):
        _, report, shown = self.run_main(lambda question, call: LLMError("http", "HTTP 401 no") if call > 4 else say("car"))
        self.assertIn("只有 2/30 题有回答", report)
        self.assertNotIn("两项都合格", report)
        self.assertIn("提前停止：HTTP 401", shown)

    def test_nothing_is_sent_without_yes(self):
        code, report, shown = self.run_main(self.perfect, typed="y")
        self.assertEqual((code, self.calls, report), (1, [], ""))
        self.assertIn("将把 30 张游戏画面", shown)
        self.assertIn("共 60 次调用", shown)
        code, _, shown = self.run_main()
        self.assertEqual((code, self.calls), (0, []))
        self.assertIn("被固定的东西挡住 10 张：看得清 9，难 1；其中门或栏杆 2 张", shown)

    def test_saved_replies_give_the_same_report(self):
        _, first, _ = self.run_main(self.perfect)
        _, second, _ = self.run_main(None, "--replies", str(self.folder / "out" / "replies.jsonl"))
        self.assertEqual((first, len(self.calls)), (second, 60))

    def test_the_subtitles_are_covered(self):
        sizes = []
        self.run_main(self.perfect, prepare=lambda jpg, aspect, covered: sizes.append((aspect, covered)) or jpg)
        self.assertEqual(set(sizes), {(1.78, .1)})


class Answers(unittest.TestCase):
    def test_the_real_list_makes_sense(self):
        file = sight.SCENES / "why.json"
        if not file.exists():
            self.skipTest("the pictures are only on the computer where they were taken")
        items = json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual(len({i["image"] for i in items}), len(items))
        for item in items:
            fixed = {cause in why.FIXED for cause in item["answers"]}
            self.assertEqual(len(fixed), 1, item)           # never "blocked" and "not blocked" at once
            self.assertLessEqual(set(item["answers"]), set(why.CAUSES) - {"unsure", "unreadable"}, item)
            self.assertIn(item["kind"], ("clear", "hard") if fixed == {True} else ("clear", "trap"), item)


if __name__ == "__main__":
    unittest.main()
