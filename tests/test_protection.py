"""Test drives without damage: chosen at the start or by saying so, and kept when the game restarts."""
import time
import unittest

from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent.nlu import Context, local_rule
from mock_game import MockGame


class Phrases(unittest.TestCase):
    def test_only_plain_words_switch_it(self):
        for text, action in (("开无敌", "protect"), ("打开保护", "protect"), ("帮我开一下无敌模式吧", "protect"), ("把无敌打开", "protect"),
                             ("turn on protection", "protect"), ("God mode on, please", "protect"), ("关无敌", "unprotect"),
                             ("取消测试保护", "unprotect"), ("保护关掉", "unprotect"), ("Turn the god mode off", "unprotect")):
            decision = local_rule(text, Context())
            self.assertEqual((decision.kind, decision.action), ("control", action), text)
        for text in ("无敌是什么", "开车保护自己", "去保护区", "开慢点，保护一下车", "is protection on", "what is god mode"):
            self.assertIsNone(local_rule(text, Context()), text)


class Switching(unittest.TestCase):
    def start(self, protect=None, plugin=False):
        self.game = MockGame(port=0, heartbeat_s=.05, protection=plugin).start()
        self.addCleanup(self.game.stop)
        self.said = []
        self.agent = Agent(Gazetteer(), None, self.said.append, port=self.game.port, confirm=True, protect=protect, async_llm=False)
        self.addCleanup(self.agent.close)
        self.assertTrue(self.agent.connect())

    def wait(self, condition, seconds=4):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            time.sleep(.01)
        self.assertTrue(condition(), self.said)

    def heard(self, words):
        return any(words in s for s in self.said)

    def test_chosen_at_the_start_and_after_a_restart_of_the_game(self):
        self.start(protect=True)
        self.wait(lambda: self.heard("测试保护已开"))
        self.assertIs(self.game.protection, True)
        self.said.clear()
        self.game.protection = False        # what a fresh game has from its settings
        self.game._drop_clients()
        self.wait(lambda: self.heard("测试保护已开"), 6)
        self.assertIs(self.game.protection, True)

    def test_declined(self):
        self.start(protect=False, plugin=True)
        self.wait(lambda: self.game.protection is False and self.heard("测试保护已关"))

    def test_nothing_happens_unasked(self):
        for protect, plugin in ((None, True), (None, False), (False, False)):
            self.start(protect, plugin)
            self.wait(lambda: self.agent.client.last_state)
            time.sleep(.3)
            self.assertIs(self.game.protection, plugin)
            self.assertEqual(self.said, [])

    def test_said_in_between_and_remembered(self):
        self.start()
        self.agent.submit("先去机场，再去赌场")
        self.said.clear()
        self.agent.submit("开无敌")
        self.assertIs(self.game.protection, True)
        self.assertIn("只在自动驾驶时有效", self.said[0])
        self.assertIn("方案还没有执行", self.said[1])
        self.agent.submit("好")
        self.wait(lambda: self.game.autopilot)
        self.agent.submit("状态")
        self.assertIn("测试保护开着", self.said[-1])
        self.agent.submit("关无敌")
        self.assertIs(self.game.protection, False)
        self.assertIs(self.agent.protect, False)
        self.agent.submit("状态")
        self.assertNotIn("测试保护", self.said[-1])

    def test_an_older_plugin_is_named_and_the_drive_goes_on(self):
        self.start(protect=True, plugin=None)
        self.wait(lambda: self.heard("请更新插件"))
        self.assertFalse(self.heard("测试保护已开"))
        self.agent.submit("去机场")
        self.agent.submit("好")
        self.wait(lambda: self.game.autopilot)

    def test_no_answer_is_not_taken_for_protection(self):
        self.start()
        self.agent.ack_timeout = .1
        self.game.mute_acks = True
        self.agent.submit("开无敌")
        self.assertIn("测试保护没有设置成", self.said[-1])
        self.assertIsNone(self.agent.protect)


if __name__ == "__main__":
    unittest.main()
