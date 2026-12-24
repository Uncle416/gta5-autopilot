"""The test agent must pass on good code, and must notice the bugs it was written for."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.llm import LLMError
from agent.perception import SceneTurn
from autotest.__main__ import CASES, ScriptedModel, judge, main, new_rewordings, run_and_confirm, run_case, write_report
from autotest.phrasing import suggest
from autotest.world import OPEN_ROAD


class AutotestTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        data = json.loads(CASES.read_text(encoding="utf-8"))
        self.cases = {c["id"]: c for c in data["cases"]}
        self.scenes = {k: dict(OPEN_ROAD, **v) for k, v in data["scenes"].items()}

    def run_one(self, name, model=None):
        return run_case(self.cases[name], self.scenes, model or ScriptedModel(), self.folder / "wire.jsonl", timeout=5)

    def test_all_cases_pass_and_write_a_report(self):
        with patch("builtins.print"):
            self.assertEqual(main(["--out", str(self.folder)]), 0)
        report = (self.folder / "report.md").read_text(encoding="utf-8")
        self.assertIn("失败 0，无法判定 0", report)
        self.assertIn("没有运行 GTA", report)

    def test_notices_the_lost_destination_bug(self):
        with patch.object(SceneTurn, "names_destination", return_value=False):
            result = self.run_one("redirect-after-scene")
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["steps"][-1]["say"], "改去机场")

    def test_outage_is_not_reported_as_a_bug(self):
        model = Mock()
        model.chat.side_effect = LLMError("network", "down")
        self.assertEqual(self.run_one("crazy-mode", model)["status"], "inconclusive")

    def test_model_rewordings_are_filtered(self):
        step = self.cases["crazy-mode"]["steps"][0]
        def call(field, values):
            name = {"phrasings": "write_phrasings", "numbers": "accept"}[field]
            return {"tool_calls": [{"function": {"name": name, "arguments": json.dumps({field: values})}}]}
        model = Mock()
        model.chat.side_effect = [
            call("phrasings", ["来个疯狂模式呗", "改成疯狂模式", "不要疯狂模式", "开快点", 7, "狂野模式拉满", "疯狂模式是什么"]),
            call("numbers", ["1", 2]), call("phrasings", ["疯狂模式安排上"]), call("numbers", [1])]
        kept, rejected = suggest(model, step, 3)
        self.assertEqual(kept, ["来个疯狂模式呗", "狂野模式拉满", "疯狂模式安排上"])
        self.assertEqual(sorted(rejected), sorted(["不要疯狂模式", "开快点", "疯狂模式是什么"]))

    def test_missing_rewordings_are_reported(self):
        chain = Mock()
        chain.chat.side_effect = LLMError("timeout", "slow")
        with patch("builtins.print"):
            found, coverage = new_rewordings([self.cases["count-ahead"]], chain, 4)
        self.assertEqual(found, {"count-ahead": []})
        write_report(self.folder, [], "live", "x", coverage, [0.3])
        self.assertIn("0/4（出错：timeout）", (self.folder / "report.md").read_text(encoding="utf-8"))

    def test_live_failure_is_repeated(self):
        outcomes = [{"status": s, "steps": [], "title": "", "why": ""} for s in ("fail", "pass", "fail")]
        with patch("autotest.__main__.run_case", side_effect=outcomes):
            result = run_and_confirm(self.cases["crazy-mode"], self.scenes, Mock(), self.folder, 1)
        self.assertEqual((result["status"], result["failed_runs"]), ("fail", "通过 1 次，失败 2 次"))

    def test_live_reply_is_only_judged_live(self):
        state = {"drive_style": "sport", "nav": "driving", "current": None}
        for live, count in ((False, 0), (True, 1)):
            self.assertEqual(len(judge({"live_reply": "4 辆"}, "done", "有 10 辆", state, "", live)), count)


if __name__ == "__main__":
    unittest.main()
