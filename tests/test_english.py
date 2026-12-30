"""English must be understood as well as Chinese, and an English user must never be shown Chinese."""
import ast
import json
import os
import re
import string
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent import background, collect, core, language, llm, nlu, perception, vision, windows
from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent.language import ENGLISH, speaker
from agent.nlu import CHINESE, Context, interpret, local_rule, spell_out
from agent.perception import SceneTurn, without_promises
from agent.roam import RoadMap
from autotest.explore import Direct
from autotest.world import SimGame

ROOT = Path(__file__).resolve().parents[1]
GAZ = Gazetteer()
EN = Context(lang="en")


def tool(name, **args):
    return {"tool_calls": [{"function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}


def model(*replies):
    llm = Mock()
    llm.chat.side_effect = list(replies)
    return llm


def rule(text, **context):
    d = local_rule(text, Context(lang="en", **context))
    return d and (d.kind, *(x for x in (d.action, d.count, d.minutes) if x is not None))


class CatalogueTests(unittest.TestCase):
    @staticmethod
    def sentences():
        """Every literal that reaches a translator: t(...), self.t(...), ctx.t(...) or speaker(...)(...)."""
        def literals(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield node.value
            elif isinstance(node, ast.IfExp):
                yield from (*literals(node.body), *literals(node.orelse))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                yield from literals(node.func.value)
            elif isinstance(node, (ast.Dict, ast.Subscript)):
                yield from (x for v in ast.walk(node) if isinstance(v, ast.Dict) for w in v.values for x in literals(w))

        for path in (ROOT / "agent").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and node.args:
                    f = node.func
                    if (getattr(f, "id", None) == "t" or getattr(f, "attr", None) == "t"
                            or isinstance(f, ast.Call) and getattr(f.func, "id", None) == "speaker"):
                        yield from ((path.name, s) for s in literals(node.args[0]))
        named = [*nlu.STYLES.values(), nlu.WILD_HINT, perception.UNCHANGED, vision.SEEN,
                 *core.ERROR_TEXT.values(), *core.BLOCK_TEXT.values(), *(reason for _, reason in windows.NETWORK_REASONS),
                 core.NO_POSITION, background.NO_KEY, background.BAD_KEY, background.NO_EYES, "密钥被拒绝", "账户余额不足",
                 "超时", "网络错误", "接口报错", "输出不合格式", "未配置 API key"]
        yield from (("constant", s) for s in named)

    def test_every_sentence_has_an_english_version(self):
        found = {s for _, s in self.sentences()}
        self.assertGreater(len(found), 120)
        self.assertEqual([x for x in self.sentences() if CHINESE.search(x[1]) and x[1] not in ENGLISH], [])
        self.assertEqual([s for s in ENGLISH if s not in found], [], "no longer used")

    def test_translations_are_english_and_keep_the_placeholders(self):
        def fields(text):
            return {name for _, name, _, _ in string.Formatter().parse(text) if name}
        for chinese, english in ENGLISH.items():
            with self.subTest(chinese):
                self.assertEqual(fields(english) - {"s"}, fields(chinese))
                if "也可以直接用英文说" not in chinese:     # the hint in the other language is meant to be in it
                    self.assertIsNone(CHINESE.search(english))

    def test_plural(self):
        self.assertEqual([speaker("en")("本次存了 {count} 张画面。", count=n) for n in (1, 2)],
                         ["1 picture saved this time.", "2 pictures saved this time."])

    def test_chinese_is_left_alone(self):
        self.assertEqual(speaker("zh")("已到达{stop}。", stop="机场"), "已到达机场。")


class LanguageTests(unittest.TestCase):
    def test_follows_what_is_written(self):
        for text, before, after in (("go to the casino", "zh", "en"), ("去赌场", "en", "zh"), ("去 LSIA", "en", "zh"),
                                    ("ok", "zh", "zh"), ("yes", "zh", "zh"), ("ok", "en", "en"), ("2", "en", "en"),
                                    ("where are we?", "zh", "en"), ("?", "en", "en")):
            with self.subTest(text, before=before):
                self.assertEqual(language.language(text, before), after)

    def test_start_language(self):
        for value, lang in (("en", "en"), ("English", "en"), ("zh", "zh"), ("", "zh")):
            with patch.dict(os.environ, {"GTA_LANG": value}):
                self.assertEqual(language.preferred(), lang)

    def test_asking_for_a_language(self):
        for text, lang in (("speak English", "en"), ("in English please", "en"), ("说英文", "en"), ("请用English回答", "en"),
                           ("Chinese", "zh"), ("switch to Chinese", "zh"), ("用中文回答", "zh"),
                           ("去 Chinese 餐厅", None), ("English 101", None), ("Chinese food", None), ("中文学校在哪", None)):
            with self.subTest(text):
                d = local_rule(text, EN)
                self.assertEqual(d and (d.kind, d.text), lang and ("language", lang))

    def test_launcher_sets_it(self):
        text = (ROOT / "Start-Vision-English.cmd").read_text(encoding="ascii")
        self.assertIn('set "GTA_LANG=en"', text)
        self.assertIn("Start-Vision.cmd", text)


class RuleTests(unittest.TestCase):
    def test_plain_commands_need_no_model(self):
        for text, expected in (
                ("Stop!", ("control", "stop")), ("please stop the car", ("control", "stop")), ("stop now", ("control", "stop")),
                ("cancel the trip", ("control", "stop")), ("keep going", ("control", "continue")), ("next stop", ("control", "continue")),
                ("skip this one", ("control", "skip")), ("try again", ("control", "retry")), ("Where are we?", ("control", "status")),
                ("how much longer?", ("control", "status")), ("drive", ("control", "continue")),
                ("drive around", ("roam", 8)), ("5 random stops", ("roam", 5)), ("take me to three random places", ("roam", 3)),
                ("drive around for 3 hours", ("roam", 8, 180)), ("keep driving for half an hour", ("roam", 8, 30)),
                ("keep driving until I say stop", ("roam", 8, nlu.ENDLESS))):
            with self.subTest(text):
                self.assertEqual(rule(text), expected)

    def test_sentences_with_more_in_them_go_to_the_model(self):
        for text in ("stop at the casino", "go to the casino", "skip the casino", "Chinese food", "drive around the casino",
                     "I don't want to stop", "how far is the casino?", "cancel the casino stop"):
            with self.subTest(text):
                self.assertIsNone(rule(text))

    def test_agreeing_to_a_plan(self):
        for text in ("yes", "OK, let's go!", "sounds good", "do it", "that's right", "yes please", "sure, go ahead"):
            with self.subTest(text):
                self.assertEqual(rule(text, pending="confirm"), ("confirm_yes",))
        for text in ("no", "no thanks", "never mind", "cancel that"):
            with self.subTest(text):
                self.assertEqual(rule(text, pending="confirm"), ("confirm_no",))
        for text in ("ok but slower", "yes and add the casino", "is that ok", "I don't know", "ok not the airport"):
            with self.subTest(text):
                self.assertIsNone(rule(text, pending="confirm"))

    def test_model_cannot_agree_for_a_doubtful_user(self):
        for text, kind in (("make it so", "confirm_yes"), ("why not", "confirm_yes"), ("are you sure", "confirm_unsure"),
                           ("yes but first the casino", "confirm_unsure"), ("I'd rather not", "confirm_unsure"),
                           ("ok, only slower", "confirm_unsure"), ("wait a second", "confirm_unsure")):
            with self.subTest(text):
                d = interpret(text, Context(lang="en", pending="confirm"), GAZ, model(tool("answer_plan", agree=True)))
                self.assertEqual(d.kind, kind)

    def test_picking_an_option(self):
        ctx = Context(lang="en", pending="clarify", pending_option_ids=["shop_vinewood", "shop_seoul", "shop_mirror"])
        for text, place in (("2", "shop_seoul"), ("the second one", "shop_seoul"), ("number two", "shop_seoul"),
                            ("I'll take the third", "shop_mirror"), ("the Vinewood one", "shop_vinewood"),
                            ("the one in Mirror Park", "shop_mirror")):
            with self.subTest(text):
                self.assertEqual(spell_out(text, ctx, GAZ), GAZ.name(place, "en"))
        for text in ("none of them", "no one", "7"):
            self.assertEqual(spell_out(text, ctx, GAZ), text)

    def test_wild_needs_the_word(self):
        for text, allowed in (("wild mode", True), ("drive like crazy", True), ("drive as fast as you can", False),
                              ("don't go wild", False)):
            with self.subTest(text):
                d = interpret(text, EN, GAZ, model(*[tool("set_style", drive_style="wild")] * 2))
                self.assertEqual(d.kind == "style", allowed)


class PlaceTests(unittest.TestCase):
    def test_every_place_is_understood_in_both_languages(self):
        self.assertEqual(len(GAZ.places), 81)
        for pid, place in GAZ.places.items():
            self.assertIsNone(CHINESE.search(place["en"]))
            for text in (f"go to {place['en']}", f"please drive me to {place['en'].lower()} now", f"带我去{place['en']}"):
                with self.subTest(text):
                    self.assertEqual(GAZ.find_in_text(text), ([pid], []))
                    self.assertIsNone(GAZ.ambiguity_for(pid, text))

    def test_words_are_not_found_inside_other_words(self):
        for text, stops in (("airport", ["lsia"]), ("go to the port", ["port"]), ("a fiber cable", []), ("golfing", []),
                            ("the casinos", ["casino"])):
            with self.subTest(text):
                self.assertEqual(GAZ.find_in_text(text)[0], stops)

    def test_which_one_is_only_asked_when_open(self):
        for text, pid, asked in (("go to a hospital", "hospital_sandy", True), ("the hospital in Sandy Shores", "hospital_sandy", False),
                                 ("Sandy Shores hospital", "hospital_sandy", False), ("LS Customs at the airport", "lsc_lsia", False),
                                 ("the airport, then the mod shop", "lsc_lsia", True)):
            with self.subTest(text):
                self.assertEqual(GAZ.ambiguity_for(pid, text) is not None, asked)

    def test_a_comma_or_a_new_turn_keeps_two_places_apart(self):
        # Found by autotest.explore on 2026-12-25: without the comma this reads as one shop, "市中心服装店".
        self.assertEqual(GAZ.find_in_text("去市中心、服装店")[0], ["legion_square"])
        for text in ("市中心、服装店", "服装店\n市中心武器店", "clothes store, downtown", "clothes store\nDowntown Ammu-Nation"):
            with self.subTest(text):
                self.assertIsNotNone(GAZ.ambiguity_for("clothes_city", text))


class SceneTests(unittest.TestCase):
    PIER = (0, "A white building stands on the left.")

    def turn(self, text, previous=False):
        with patch("agent.perception.time.monotonic", return_value=1):
            return SceneTurn(text, EN, GAZ, None, None, self.PIER if previous else None, lambda: True)

    def test_questions_about_the_view(self):
        for text in ("what is ahead?", "How is the road ahead?", "how many cars are in front of us", "what just happened?",
                     "who is that on the left?", "Look: is it raining", "slow down if there is a jam",
                     "drive slower when the road is busy", "take me to that building", "stop next to the red car over there"):
            with self.subTest(text):
                turn = self.turn(text)
                self.assertTrue(turn.likely or turn.explicit)

    def test_everything_else(self):
        for text in ("go to the casino", "how far is it", "what did you just say?", "which stop is next", "where are we going",
                     "go to the airport instead", "is there a gas station in Paleto Bay", "slow down", "thanks"):
            with self.subTest(text):
                self.assertFalse(self.turn(text).likely)

    def test_follow_up_only_after_a_look(self):
        for text in ("what color is it?", "is it open?", "go there", "can you read the sign?"):
            with self.subTest(text):
                self.assertEqual((self.turn(text).follow_up, self.turn(text, previous=True).follow_up), (False, True))
        self.assertFalse(self.turn("not there, just the airport", previous=True).likely)

    def test_a_known_place_needs_no_picture(self):
        for text in ("go to the airport instead", "change the destination to the airport", "not there, just the airport",
                     "take me to the airport"):
            with self.subTest(text):
                self.assertTrue(self.turn(text).names_destination())

    def test_promises_are_dropped_and_descriptions_kept(self):
        for text, kept in (("Two cars are waiting. I'll slow down for you.", "Two cars are waiting."),
                           ("The road is clear. Shall I speed up?", "The road is clear."),
                           ("I have switched to comfort mode.", ""), ("Let me keep an eye on it. It is 9.5 m away.", "It is 9.5 m away."),
                           ("I can see a stop sign and a car slowing down.", "I can see a stop sign and a car slowing down."),
                           ("The truck ahead is turning left.", "The truck ahead is turning left.")):
            with self.subTest(text):
                self.assertEqual(without_promises(text), re.sub("^Let me.*?[.] ", "", kept))


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.said = []
        self.game = SimGame()
        self.llm = Mock()
        self.agent = Agent(Gazetteer(), self.llm, self.said.append, async_llm=False, reconnect=False, preview_places=True,
                           roads=RoadMap([(100.0 * n, 30.0, 0.0) for n in range(40)]))
        self.agent.client = Direct(self.game)

    def say(self, text, *replies):
        self.said.clear()
        self.llm.chat.side_effect = list(replies)
        self.agent.submit(text)
        return "\n".join(self.said)

    def test_language_follows_the_user_until_one_is_asked_for(self):
        self.assertRegex(self.say("到哪了"), CHINESE)
        self.assertIn("No trip is running", self.say("where are we?"))
        self.assertIn("Nothing is waiting", self.say("ok"))
        self.assertIn("没有在导航", self.say("状态"))
        self.assertIn("English", self.say("speak English"))
        self.assertIn("No trip is running", self.say("到哪了"))
        self.assertIn("中文", self.say("用中文"))
        self.assertRegex(self.say("where are we?"), CHINESE)

    def test_a_place_name_alone_does_not_switch(self):
        self.assertRegex(self.say("LSIA", tool("propose_route", stops=["lsia"])), "路线：洛圣都国际机场")

    def test_model_answering_in_chinese_is_asked_again(self):
        reply = self.say("tell me a joke", tool("say", text="好的，讲个笑话。"), tool("say", text="Here is one."))
        self.assertEqual((reply, self.llm.chat.call_count), ("Here is one.", 2))
        self.assertIn("用户说英文", self.llm.chat.call_args_list[0].args[0][0]["content"])

    def test_whole_trip_in_english(self):
        seen = [self.say("go to the airport, then a gas station", tool("propose_route", stops=["lsia", "fuel_city"])),
                self.say("the Little Seoul one", tool("propose_route", stops=["lsia", "fuel_seoul"], drive_style="sport")),
                self.say("yes"), self.say("status")]
        self.assertIn('There are several places for "gas station". Which one?', seen[0])
        self.assertIn("Route: Los Santos International Airport → Little Seoul Gas Station", seen[1])
        self.assertIn("Sport (120 km/h)", seen[1])
        self.assertIn("Heading to Los Santos International Airport", seen[3])
        self.assertEqual([s["name"] for s in self.game.queue], ["Los Santos International Airport", "Little Seoul Gas Station"])
        self.assertIsNone(CHINESE.search("\n".join(seen)))

    def test_no_chinese_in_any_notice(self):
        self.say("drive around for 2 hours")
        self.say("yes")
        # The game keeps the names it was given, here from before the user switched to English.
        said, mission, stop = [], self.agent.mission_id, {"id": "fuel_city", "name": "市中心加油站"}
        self.agent._say_cb = said.append
        events = [dict(event="leg_started", stop=stop, remaining=n, retry=r) for n, r in ((3, 0), (1, 1), (None, 0))]
        events += [dict(event="arrived", stop=stop, near=near, final=final, dist_m=31.2, next={"id": "lsia"})
                   for near in (True, False) for final in (True, False)]
        events += [dict(event="stuck", stop=s, retries=n) for s in (stop, {"id": "casino"}) for n in (0, 1)]
        events += [dict(event="blocked", reason=r) for r in (*core.BLOCK_TEXT, "unheard_of")]
        events += [dict(event="rescued", ok=ok) for ok in (True, False)]
        events += [dict(event="mission_completed", skipped=n) for n in (0, 2)]
        events += [dict(event=e, stop=stop) for e in ("skipped", "unblocked", "paused", "resumed")]
        events += [dict(event="cancelled", reason="hotkey"), dict(event="route_loaded", mode="map", queue=[stop, {"name": "WP3"}])]
        with patch("agent.core.threading.Timer"):
            for event in events:
                for mission_id in (mission, "other"):
                    before = len(said)
                    self.agent._on_event(dict(event, type="event", mission_id=mission_id), self.agent.client)
                    self.assertGreater(len(said), before, event)
        for state in (dict(nav=nav, queue=[stop, {"id": "lsia"}], current=dict(stop, dist_m=70), autopilot=on)
                      for nav in ("idle", "driving", "waiting", "stuck", "new") for on in (True, False)):
            said.append(self.agent._describe_state(state))
        said += [self.agent._error({"error": e}) for e in core.ERROR_TEXT]
        self.assertEqual([s for s in said if CHINESE.search(s) or re.search(r"\s\s|\n |[{}]", s)], [])

    def test_random_trip_and_refusals(self):
        for text, replies in (("5 random stops", ()), ("no", ()), ("go home", [tool("propose_route", stops=["michael_house"])]),
                              ("go to the Mars base", [tool("propose_route", stops=[], unresolved=["the Mars base"])]),
                              ("faster", [tool("set_style", drive_style="sport")]), ("yes", ()), ("skip", ()), ("continue", ()),
                              ("tell me a joke", [llm.LLMError("timeout", "x")]), ("what is ahead?", [tool("inspect_scene", focus="road")]),
                              ("stop", ())):
            with self.subTest(text):
                reply = self.say(text, *replies)
                self.assertTrue(reply)
                self.assertIsNone(CHINESE.search(reply), reply)


class StartupTests(unittest.TestCase):
    def test_questions_and_hints(self):
        asked, printed = [], []
        with patch.dict(os.environ, {"GTA_LANG": "en"}), patch("builtins.print", side_effect=lambda *a, **k: printed.append(a)), \
                patch("builtins.input", side_effect=lambda text: asked.append(text) or ""), \
                patch("getpass.getpass", side_effect=lambda text: asked.append(text) or ""), \
                patch.object(windows.sys, "stdin", Mock(isatty=lambda: True)):
            os.environ.pop("QWEN_BASE_URL", None)
            for key in ("DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY"):
                os.environ.pop(key, None)
            windows.credentials()
            llm.ask_qwen_url()
            windows.protected()
            collect.wanted()
            vision.start()
            windows.another_key(Mock())
            with patch.object(vision, "launch"):
                vision.start(Mock())
        self.assertEqual(len(asked), 7)
        self.assertIsNone(CHINESE.search(repr(asked) + repr(printed)))

    def test_network_errors(self):
        for detail, chinese, english in (("[Errno 11001] getaddrinfo failed", "域名解析失败", "host name not found"),
                                         ("[WinError 10065] no route", "系统错误 10065", "system error 10065"),
                                         ("", "未收到有效网络响应", "no usable response")):
            for lang, reason in (("zh", chinese), ("en", english)):
                with self.subTest(reason), patch.dict(os.environ, {"GTA_LANG": lang}):
                    self.assertEqual(windows.failure(llm.LLMError("network", detail)), "network / " + reason)

    def test_recorded_points_have_english_names(self):
        gaz = windows.local_places(Mock(exists=lambda: True, read_text=lambda **k: json.dumps(
            {k: {"x": 1, "y": 2, "z": 3} for k in "AB"})))
        self.assertEqual(gaz.find_in_text("go to Point B, then Point A")[0], ["B", "A"])
        self.assertEqual(gaz.find_in_text("先去B点，再回A点")[0], ["B", "A"])
        self.assertEqual(gaz.name("A", "en"), "Point A")


class DataTests(unittest.TestCase):
    def test_both_evaluation_sets_ask_the_same(self):
        chinese, english = ([json.loads(line) for line in (ROOT / "agent" / name).read_text(encoding="utf-8").splitlines()]
                            for name in ("evalset.jsonl", "evalset.en.jsonl"))
        self.assertEqual([c["id"] for c in chinese], [c["id"] for c in english])
        for c, e in zip(chinese, english):
            self.assertIsNone(CHINESE.search(json.dumps(e, ensure_ascii=False)))
            if c["id"] != "ambiguous-05":
                self.assertEqual(c["expect"], e["expect"])


if __name__ == "__main__":
    unittest.main()
