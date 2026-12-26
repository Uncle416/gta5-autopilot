"""The made-up conversations must hold, and the explorer must notice when an old bug comes back."""
import unittest
from collections import Counter
from dataclasses import replace
from unittest.mock import patch

from agent.core import Agent
from autotest.explore import Conversation, invent, shorten

REPEATED = "回答过的问题又问一遍"


def problems(count, lang="zh"):
    return Counter(p for p in (Conversation(invent(seed, lang)).run() for seed in range(count)) if p)


class ExploreTests(unittest.TestCase):
    def test_no_rule_is_broken(self):
        for lang in ("zh", "en"):
            with self.subTest(lang):
                self.assertEqual(problems(500, lang), {})

    def test_same_seed_gives_the_same_conversation(self):
        first, second = Conversation(invent(7)), Conversation(invent(7))
        first.run(), second.run()
        self.assertEqual(first.lines, second.lines)

    def test_finds_and_shortens_the_repeated_question(self):
        """2026-12-25: with two open stops, only the last answer was remembered."""
        original = Agent._context
        with patch.object(Agent, "_context", lambda self: replace(original(self), scope_text="去")), \
                patch("agent.nlu.Context", replace), patch("agent.gazetteer.Gazetteer.ambiguity_for", forgetful):
            found = [s for s in map(invent, range(300)) if Conversation(s).run() == REPEATED]
            self.assertTrue(found)
            self.assertLessEqual(len(shorten(found[0], REPEATED).items), 2)


def forgetful(self, place_id, text):
    """A guard that never sees what was settled earlier."""
    return next((g for g in self.ambiguous if place_id in g["candidates"] and not g.get("default")), None)


if __name__ == "__main__":
    unittest.main()
