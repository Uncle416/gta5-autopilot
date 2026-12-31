"""The assistant names the stop key the plugin tells it, for keyboards without a number pad."""
import unittest
from unittest.mock import Mock

from agent.core import Agent
from agent.gazetteer import Gazetteer


class StopKeyTests(unittest.TestCase):
    def stop_without_answer(self, lang="zh", **ack):
        said = []
        agent = Agent(Gazetteer(), None, said.append, reconnect=False, lang=lang)
        self.addCleanup(agent.close)
        agent._on_num6_event("_orphan_ack", {"ack": {"id": "num6", "ok": True, **ack}}, Mock())
        agent._request = lambda action: (None, "")
        agent._control("stop")
        return said[-1].strip()

    def test_the_key_from_the_settings(self):
        self.assertEqual(self.stop_without_answer(stop_key="F11"), "如果车还在走，请直接按 F11 或小键盘 2 停车。")
        self.assertEqual(self.stop_without_answer("en", stop_key="K"),
                         "If the car is still moving, press K or numpad 2 to stop it.")

    def test_an_older_plugin_does_not_say(self):
        for ack in ({}, {"stop_key": None}, {"stop_key": 5}, {"stop_key": ""}, {"stop_key": "x" * 21}):
            self.assertEqual(self.stop_without_answer(**ack), "如果车还在走，请直接按小键盘 2 停车。")


if __name__ == "__main__":
    unittest.main()
