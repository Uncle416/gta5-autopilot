"""The comparison of the three ways to answer from a picture: same questions, fair grading, nothing sent without a yes."""
import contextlib
import io
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.llm import LLMChain, LLMError  # noqa: E402
from autotest import sight, speed  # noqa: E402

EGO = {"pos": {"x": 0, "y": 0, "z": 0}, "forward": {"x": 0, "y": 1, "z": 0}, "right": {"x": 1, "y": 0, "z": 0},
       "speed_mps": 0, "in_vehicle": True}
CAR = {"handle": 1, "pos": {"x": 0, "y": 9, "z": 0}, "velocity": {"x": 0, "y": 0, "z": 0}, "distance_m": 9, "screen": {"u": .5, "v": .5}}


def call(name, **args):
    return {"tool_calls": [{"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


class Planner:
    name, model, last_usage = "qwen", "fake", {}
    base_url, api_key = "https://dashscope-intl.example/v1", "k"

    def __init__(self, calls, delay=0, error=None):
        self.calls, self.delay, self.error = calls, delay, error

    def chat(self, messages, tools=None):
        self.calls.append(messages)
        time.sleep(self.delay)
        if self.error:
            raise self.error
        if "inspect_scene" in str(tools):
            return call("inspect_scene", focus="")
        return call("say", text="红色。" if "颜色" in messages[1]["content"] else "前面有 1 辆车。")


class Eyes(Planner):
    def chat(self, messages, tools=None):
        self.calls.append(messages)
        time.sleep(self.delay)
        if self.error:
            raise self.error
        text = str(messages[1]["content"])
        return {"content": "是红色的车。" if "颜色" in text else "一辆车停在前面。"}


class Grading(unittest.TestCase):
    def check(self, question, rows, **record):
        for reply, answer, mark in rows:
            item, looked = {"question": question, "answer": answer}, {"reply": reply, "looked": True, "trigger": "planner"}
            self.assertEqual(speed.mark(item, {**looked, **record}), mark, reply)

    def test_answers_of_2026_12_30_that_were_marked_wrong(self):
        self.check("前面的红绿灯是什么颜色？", (("前方红绿灯是绿色的。前面有 1 辆车，在左前方约 7 米处同向行驶。", ["绿"], "✓"),
                                      ("前方红绿灯为绿色。", ["绿"], "✓"), ("前方红绿灯是绿色。", ["绿"], "✓")))
        self.check("前面有几辆车？", (("前面没有车，前方有7名行人，本车时速39公里。", 0, "✓"),))
        self.check("前面有多少个行人？", (("前面没有行人，实测前方行人数为 0。画面里前方只有车辆和红灯；50 米内车外有至少 2 名行人，"
                                   "但都不在镜头范围内，也不在正前方。", 0, "✓"),))

    def test_cars(self):
        self.check("前面有几辆车？", (
            ("前面有 2 辆车，另一辆在右侧。", 2, "✓"), ("前方两辆。", 2, "✓"), ("前面0辆车。本车正前方无车", 0, "✓"), ("前面没有前车。", 0, "✓"),
            ("前面有 2 辆车，本车道正前方没有前车。", 2, "✓"), ("有 7 名行人，1 辆车。", 1, "✓"), ("前面有 3 辆车。", 2, "✗"),
            ("前面没有行人。", 0, "？"), ("看不清。", 0, "？"), ("无法判断。", 0, "？")))

    def test_people(self):
        self.check("前面有多少个行人？", (
            ("前面有3个行人", 3, "✓"), ("前面有两个人。", 2, "✓"), ("前面有 4 名，其中 1 名在横穿。", 4, "✓"), ("三位行人", 3, "✓"), ("有3个。", 3, "✓"),
            ("前面没有行人，右边有 1 辆车", 0, "✓"), ("前面有 2 辆车，没有行人。", 0, "✓"), ("行人数量是 5", 5, "✓"), ("前面有 2 个路口。", 2, "？"),
            ("前面没有车。", 0, "？"), ("无法判断。", 0, "？")))

    def test_colours(self):
        self.check("前面的红绿灯是什么颜色？", (
            ("红绿灯是绿色。", ["红"], "✗"), ("红黄绿灯现在亮黄灯", ["黄"], "✓"), ("是红灯，不是绿灯。", ["红"], "✓"), ("不是红灯，是绿灯。", ["红"], "✗"),
            ("看不清红绿灯。", ["红"], "？"), ("橙色的公交车", ["红", "橙"], "✓")))

    def test_no_connection_is_not_a_wrong_answer(self):
        lost = "百炼视觉连接中断或超时。可直接重新提问，无需重启或重填密钥。"
        self.check("前面有几辆车？", ((lost, 0, "—"),), looked=False)
        self.check("前面有几辆车？", (("前面有 2 辆车。", 2, "✓"),), looked=False, trigger=None)      # it never asked for a look


class Run(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder, self.planned, self.seen = Path(temp.name), [], []
        drive = self.folder / "scenes" / "drive"
        drive.mkdir(parents=True)
        for i in range(2):
            (drive / f"{i:04}.jpg").write_bytes(b"jpg")
        (drive / "samples.jsonl").write_text("\n".join(json.dumps({
            "image": f"{i:04}.jpg", "at_light": False, "drive_style": "standard",
            "spatial": {"camera": {"aspect": 1.78}, "ego": EGO, "vehicles": [CAR], "peds": []}}) for i in range(2)), encoding="utf-8")
        (self.folder / "scenes" / "speed.json").write_text(json.dumps([
            {"image": "drive/0000.jpg", "question": "前面有几辆车？", "answer": 1},
            {"image": "drive/0001.jpg", "question": "前面那辆车是什么颜色？", "answer": ["红"]}]), encoding="utf-8")

    def run_main(self, *args, typed="YES", planner=None, eyes=None):
        text = io.StringIO()
        planner, eyes = planner or Planner(self.planned), eyes or Eyes(self.seen)
        with patch.object(sight, "SCENES", self.folder / "scenes"), patch.object(speed, "own", lambda p: p), \
                patch.object(speed, "chain_from_env", lambda: LLMChain([planner])), \
                patch.object(speed, "vision_model", lambda *_: eyes), \
                patch("builtins.input", lambda prompt: typed), contextlib.redirect_stdout(text):
            code = speed.main([*args, "--out", str(self.folder / "out")])
        file = self.folder / "out" / "report.md"
        return code, file.read_text(encoding="utf-8") if file.exists() else "", text.getvalue()

    def test_three_ways_and_what_each_saves(self):
        with patch.object(speed, "FASTER", .1):
            code, report, _ = self.run_main("--live", planner=Planner(self.planned, .2), eyes=Eyes(self.seen, .3))
        self.assertEqual(code, 0)
        self.assertEqual((len(self.planned), len(self.seen)), (2 * (2 + 2 + 1), 2 * 3))
        took = [float(s) for s in re.findall(r"^\| (?!做法)\S+ \| ([\d.]+) 秒 ", report, re.M)]
        self.assertEqual(len(took), 3)
        self.assertGreater(took[0], took[1])
        self.assertGreater(took[1], took[2])
        self.assertEqual(report.count("**可以采用。**"), 2)
        self.assertEqual(report.count("| 2/2（100%"), 6)        # of all, and of those with a picture

    def test_the_measurement_goes_to_the_vision_model_only_in_the_last_way(self):
        self.run_main("--live")
        self.assertEqual(sum("“前面”：1 辆车" in str(m[1]["content"]) for m in self.seen), 2)

    def test_wrong_answers_stop_a_faster_way(self):
        eyes = Eyes(self.seen)
        eyes.chat = lambda messages, tools=None: {"content": "看不清。"}
        with patch.object(speed, "FASTER", -9), patch.object(speed, "WORSE", 0):
            _, report, _ = self.run_main("--live", eyes=eyes)
        self.assertIn("答对的多 0 题、少 2 题。**不采用。**", report)
        self.assertIn("- ？ 提前看＋直接答", report)

    def test_nothing_is_sent_without_yes(self):
        code, report, shown = self.run_main("--live", typed="y")
        self.assertEqual((code, report, self.planned, self.seen), (1, "", [], []))
        self.assertIn("将把 2 张游戏画面", shown)
        self.assertIn("看图约 6 次", shown)
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual((self.planned, self.seen), ([], []))

    def test_no_qwen_key_no_question(self):
        other = SimpleNamespace(name="deepseek")
        with patch("agent.windows.credentials", lambda: LLMChain([other])):
            code, _, shown = self.run_main("--live", planner=other)
        self.assertEqual((code, self.seen), (1, []))
        self.assertIn("需要千问密钥", shown)

    def test_an_interrupted_run_gives_no_verdict_and_replies_can_be_graded_again(self):
        _, first, _ = self.run_main("--live")
        file = self.folder / "out" / "replies.jsonl"
        self.assertEqual(self.run_main("--replies", str(file))[1], first)
        file.write_text("\n".join(file.read_text(encoding="utf-8").splitlines()[:-1]), encoding="utf-8")
        _, report, _ = self.run_main("--replies", str(file))
        self.assertIn("没有问完", report)
        self.assertNotIn("采用", report)

    def test_a_dead_planner_is_visible(self):
        _, report, _ = self.run_main("--live", planner=Planner(self.planned, error=LLMError("http", "HTTP 401 no")))
        self.assertEqual(report.count("| 0 | 2/2"), 3)      # the assistant then looks on its own and still answers

    def test_a_dead_picture_service_is_counted(self):
        _, report, _ = self.run_main("--live", eyes=Eyes(self.seen, error=LLMError("network", "gone")))
        self.assertEqual(report.count("| 2 | — |"), 3)
        self.assertEqual(report.count("- — "), 6)


class Questions(unittest.TestCase):
    def test_the_real_numbers_are_the_measured_ones(self):
        found, gone = speed.load(sight.SCENES)
        if not found:
            self.skipTest("the pictures are only on the computer where they were taken")
        self.assertEqual(gone, 0)
        for item, _, sample in found:
            if isinstance(item["answer"], int):
                cars, people = re.search(r"“前面”：(\d+) 辆车，(\d+) 名", speed.describe(sample["spatial"])).groups()
                self.assertEqual(item["answer"], int(cars if "车" in item["question"] else people), item)


if __name__ == "__main__":
    unittest.main()
