import json
import threading
import time
import unittest
from unittest.mock import Mock
from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent.llm import LLMError
from agent.nlu import Decision, local_rule, Context, interpret
from agent.perception import SceneTurn


def call(name, **args):
    return {"tool_calls":[{"id":"1", "type":"function",
            "function":{"name":name, "arguments":json.dumps(args)}}]}


def verdict(apply, style="comfort", reason="前方在排队。"):
    return call("decide_style", apply=apply, drive_style=style, reason=reason)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.gaz = Gazetteer()
        self.nav, self.camera = Mock(), Mock()
        self.camera.answer.return_value = "画面答复：右前方有加油站，招牌模糊。"
        self.ctx = Context(nav="driving", queue=[{"name":"机场", "id":"lsia"}])

    def run_turn(self, text):
        scene = SceneTurn(text, self.ctx, self.gaz, self.nav, self.camera, None, lambda: True)
        return interpret(text, self.ctx, self.gaz, self.nav, scene)

    def test_planner_decides_and_reads_tool(self):
        self.nav.chat.side_effect = [call("inspect_scene", focus="观察招牌"),
                                     call("say", text="加油站在右前方。")]
        out = self.run_turn("能辨认招牌吗")
        self.assertEqual(out.text, "加油站在右前方。")
        self.assertIn("观察招牌",self.camera.answer.call_args.args[0])
        first, second = self.nav.chat.call_args_list
        self.assertIn("inspect_scene", [t["function"]["name"] for t in first.args[1]])
        self.assertEqual(second.args[0][-1]["role"],"tool")
        self.assertIn("右前方",second.args[0][-1]["content"])
        self.assertIn("机场",second.args[0][0]["content"])
        self.assertNotIn("image_url",str(second))
        self.assertNotIn("inspect_scene",str(second.args[1]))

    def test_reference_cannot_cancel_or_guess(self):
        for forced in (call("control",action="stop"),call("propose_route",stops=["fuel_seoul"])):
            self.nav.chat.return_value = forced
            out = self.run_turn("在前面这个加油站这边停一下")
            self.assertEqual(out.kind,"clarify")
            self.assertIn("原行程保留",out.question)
            self.assertFalse(out.stops)

    def test_confirm_conditional_style(self):
        self.nav.chat.side_effect = [call("set_style",drive_style="comfort"), verdict(True)]
        said=[]
        a=Agent(self.gaz,self.nav,said.append,async_llm=False,vision=self.camera)
        self.addCleanup(a.close)
        a.submit("如果前面堵车就开慢点")
        self.assertEqual(a._pending["plan"], {"mode":"style","drive_style":"comfort"})
        self.assertIn("确认",said[-1])
        self.assertIn("前方在排队",said[-1])

    def test_no_picture_does_not_guess(self):
        self.camera.answer.return_value = "没有新鲜的游戏画面"
        self.nav.chat.return_value = call("inspect_scene", focus="加油站")
        out=self.run_turn("去前面这个加油站")
        self.assertEqual(out.kind,"say")
        self.assertEqual(self.nav.chat.call_count, 1)

    def test_ordinary_route_and_stop_do_not_look(self):
        self.nav.chat.return_value = call("propose_route",stops=["lsc_lsia"])
        self.assertEqual(self.run_turn("去机场那家改车王").kind,"route")
        self.assertEqual(self.run_turn("停下").action,"stop")
        self.camera.answer.assert_not_called()

    def test_local_visual_and_follow_up(self):
        a=Agent(self.gaz,self.nav,lambda s: None,async_llm=False,vision=self.camera)
        self.addCleanup(a.close)
        a.submit("看图：前面是什么")
        self.nav.chat.assert_not_called()
        self.nav.chat.side_effect=LLMError("network","offline")
        a.submit("它是什么颜色")
        self.assertIn("招牌模糊",self.camera.answer.call_args.args[0])
        self.assertEqual(self.camera.answer.call_count,2)

    def test_newer_turn_invalidates_image(self):
        alive=threading.Event()
        alive.set()
        def image(*_):
            alive.clear()
            return "画面答复：有车"
        self.camera.answer.side_effect=image
        scene=SceneTurn("前面有什么",self.ctx,self.gaz,self.nav,self.camera,None,alive.is_set)
        self.assertEqual(scene.inspect().kind,"failed")
        self.nav.chat.assert_not_called()

    def test_conversation_references_stay_with_planner(self):
        self.nav.chat.return_value = call("propose_route", stops=["casino"])
        for text in ("去刚才说的那个赌场", "把刚才加的那站去掉，去赌场", "送我去那里",
                     "看看能不能先去机场再去赌场", "你刚才说什么", "前面是哪一站"):
            with self.subTest(text):
                self.run_turn(text)
                self.camera.answer.assert_not_called()

    def test_planner_may_answer_without_looking(self):
        self.nav.chat.return_value = call("say", text="下一站是机场。")
        self.assertEqual(self.run_turn("前面有什么安排").text, "下一站是机场。")
        self.assertEqual(self.run_turn("下一站是哪").text, "下一站是机场。")
        self.camera.answer.assert_called_once()         # started early for the first one, and then not used

    def test_blind_actions_look_first(self):
        for text, reply in (("如果前面堵车就开慢点", call("set_style", drive_style="comfort")),
                            ("前面停了几辆车？", call("control", action="stop")),
                            ("去前面那个加油站", call("propose_route", stops=["fuel_seoul"]))):
            with self.subTest(text):
                self.camera.answer.reset_mock()
                self.nav.chat.return_value = reply
                self.assertNotIn(self.run_turn(text).kind, ("control", "route"))
                self.camera.answer.assert_called_once()

    def test_named_route_with_condition_is_offered(self):
        self.nav.chat.return_value = call("propose_route", stops=["lsia"])
        self.assertEqual(self.run_turn("去机场，看情况再去码头").stops, ["lsia"])
        self.camera.answer.assert_not_called()

    def test_planner_failure_falls_back_to_looking_once(self):
        self.nav.chat.side_effect = LLMError("timeout", "offline")
        self.assertIn("画面答复", self.run_turn("刚才经过的那栋楼是什么").text)
        self.assertEqual(self.nav.chat.call_count, 1)

    def test_vision_off_is_explained(self):
        self.nav.chat.return_value = call("inspect_scene", focus="车流")
        scene = SceneTurn("附近热闹吗", self.ctx, self.gaz, self.nav, None, None, lambda: True)
        self.assertIn("Vision 改成 true", interpret(scene.text, self.ctx, self.gaz, self.nav, scene).text)

    def test_there_refers_to_recent_scene(self):
        def scene(previous):
            return SceneTurn("送我去那里", self.ctx, self.gaz, self.nav, self.camera, previous, lambda: True)
        self.assertFalse(scene(None).likely)
        self.assertTrue(scene((time.monotonic(), "右侧有加油站")).target)

    def test_style_offer_keeps_scene_out_of_history(self):
        self.nav.chat.side_effect = [call("inspect_scene", focus="车流"), verdict(True)]
        a = Agent(self.gaz, self.nav, lambda s: None, async_llm=False, vision=self.camera)
        self.addCleanup(a.close)
        a.submit("如果前面堵车就开慢点")
        self.assertNotIn("排队", str(a._history))

    def style_turn(self, reply, text="堵车就开慢点"):
        self.nav.chat.side_effect = [call("inspect_scene", focus="车流"), reply]
        return self.run_turn(text)

    def test_condition_met_offers_the_style(self):
        out = self.style_turn(verdict(True))
        self.assertEqual((out.kind, out.drive_style, out.notes), ("style", "comfort", ["前方在排队。"]))
        self.assertEqual([t["function"]["name"] for t in self.nav.chat.call_args.args[1]], ["decide_style"])

    def test_condition_not_met_changes_nothing(self):
        self.assertEqual(self.style_turn(verdict(False, reason="只是在等红灯。")).text,
                         "只是在等红灯。\n驾驶档位没有改变。")

    def test_style_answers_never_promise(self):
        # Real wording from 2026-12-24 that slipped through while nothing changed.
        for reason in ("我会保持低速跟车，不抢行。", "要不要换成comfort或standard？", "我会放慢车速、拉开车距。"):
            with self.subTest(reason):
                self.assertEqual(self.style_turn(verdict(False, reason="前方确实在排队。" + reason)).text,
                                 "前方确实在排队。\n驾驶档位没有改变。")
                self.assertIn("没有改变", self.style_turn(call("say", text=reason)).text)

    def test_style_verdict_is_checked(self):
        self.assertEqual(self.style_turn(verdict(True, "wild")).kind, "say")
        self.assertEqual(self.style_turn(verdict(True, None)).kind, "say")
        self.ctx.drive_style = "comfort"
        self.assertIn("现在已经是舒适", self.style_turn(verdict(True)).text)

    def test_yes_without_a_question_does_not_look(self):
        self.assertIn("没有等你确认", self.run_turn("好").text)
        self.nav.chat.assert_not_called()

    def test_past_events_skip_current_measurements(self):
        sense = Mock(return_value="游戏实测")
        for text, count in (("刚才发生了什么", 0), ("前面有几辆车", 1)):
            sense.reset_mock()
            self.nav.chat.side_effect = [call("inspect_scene", focus=""), call("say", text="有车。")]
            interpret(text, self.ctx, self.gaz, self.nav, SceneTurn(
                text, self.ctx, self.gaz, self.nav, self.camera, None, lambda: True, sense))
            self.assertEqual(sense.call_count, count, text)

    def test_offers_without_an_action_are_removed(self):
        self.nav.chat.side_effect = [call("inspect_scene", focus="路边"),
                                     call("say", text="右侧没有路肩。需要的话我可以帮你留意右侧。")]
        out = self.run_turn("在路边那棵树旁停一下")
        self.assertIn("右侧没有路肩。", out.question)
        self.assertNotIn("留意", out.question)

    def test_plain_descriptions_are_not_promises(self):
        from agent.perception import PROMISE
        for text in ("前方白车已减速，车流较慢。", "右侧有快餐店，我看不清招牌。", "你会看到前面的车变慢。"):
            self.assertIsNone(PROMISE.search(text), text)

    def test_scene_question_is_not_trip_status(self):
        # Both DeepSeek replies in the 2026-12-24 19:41 run were control(status).
        status = call("control", action="status")
        self.nav.chat.side_effect = [status]
        self.assertEqual(self.run_turn("刚才发生了什么").text, "右前方有加油站，招牌模糊。")
        self.camera.answer.assert_called_once()

        self.camera.answer.reset_mock()
        self.nav.chat.side_effect = None
        self.nav.chat.return_value = status
        self.assertEqual(self.run_turn("我们前面到哪了").action, "status")
        self.camera.answer.assert_not_called()

    def test_measurements_reach_only_the_model_that_words_the_answer(self):
        for text, vision_words_it in (("前面有几辆车", True), ("前面有几辆车，下一站是哪", False)):
            self.nav.chat.reset_mock()
            self.nav.chat.side_effect = [call("inspect_scene", focus="车辆"), call("say", text="前方有两辆车。")]
            scene = SceneTurn(text, self.ctx, self.gaz, self.nav, self.camera, None,
                              lambda: True, lambda: "游戏实测：镜头范围内 2 辆车。")
            interpret(scene.text, self.ctx, self.gaz, self.nav, scene)
            question, _, facts = self.camera.answer.call_args.args
            self.assertEqual("2 辆车" in str(facts), vision_words_it, text)
            self.assertEqual(self.nav.chat.call_count, 1 if vision_words_it else 2)
            self.assertEqual("2 辆车" in str(self.nav.chat.call_args.args[0]), not vision_words_it, text)
            self.assertNotIn("实测", question)
            self.assertNotIn("实测", str(scene.observation))

    def test_measurement_failure_keeps_the_visual_answer(self):
        from agent.core import NoAck
        a = Agent(self.gaz, self.nav, lambda s: None, async_llm=False, vision=self.camera)
        self.addCleanup(a.close)
        a.client = Mock(connected=True, last_state={"nav": "idle"})
        for result in ({"side_effect": NoAck("paused")}, {"return_value": {"ok": False, "error": "unknown_type"}},
                       {"return_value": {"ok": True, "spatial": {}}}):
            a.client.request = Mock(**result)
            self.assertIsNone(a._surroundings())
        self.nav.chat.side_effect = [call("inspect_scene", focus="车辆"), call("say", text="有车。")]
        a.submit("前面有几辆车")
        self.assertEqual(a.client.note.call_args_list[1].kwargs,
                         {"type": "look", "trigger": "planner", "seen": True, "measured": False, "early": True})

    def test_known_destination_is_routed_even_if_planner_wants_to_look(self):
        # 2026-12-24 20:21: "go to the amusement park" was answered with a scene description.
        for text in ("去游乐园", "不去机场了，换成游乐园"):
            with self.subTest(text):
                self.nav.chat.side_effect = [call("inspect_scene", focus="路况"),
                                             call("propose_route", stops=["del_perro_pier"])]
                self.assertEqual(self.run_turn(text).stops, ["del_perro_pier"])
                self.assertNotIn("inspect_scene", str(self.nav.chat.call_args.args[1]))
        self.camera.answer.assert_not_called()

    def test_there_beside_a_named_goal_is_not_in_view(self):
        def turn(text):
            return SceneTurn(text, self.ctx, self.gaz, self.nav, self.camera, (time.monotonic(), "红灯前有车"), lambda: True)
        route = Decision("route", stops=["lsia"])
        for text in ("不去原来那儿了，就机场一个地儿", "那儿不去了，去机场", "别去那里，改去机场"):
            self.assertFalse(turn(text).blind_action(route), text)
        for text in ("去那儿", "带我去那里", "去那儿的加油站", "在那儿停一下", "去前面那栋楼"):
            self.assertTrue(turn(text).blind_action(route), text)

    def test_insisting_on_looking_still_offers_the_route(self):
        self.nav.chat.return_value = call("inspect_scene", focus="路况")
        self.assertEqual(self.run_turn("去游乐园").stops, ["del_perro_pier"])
        self.camera.answer.assert_not_called()

    def test_answered_scene_turn_is_closed_in_history(self):
        a = Agent(self.gaz, self.nav, lambda s: None, async_llm=False, vision=self.camera)
        self.addCleanup(a.close)
        self.nav.chat.side_effect = [call("inspect_scene", focus="车流"), verdict(False, reason="只是在等红灯。")]
        a.submit("堵车就开慢点")
        self.assertEqual(a._history[-1][0], "assistant")
        self.assertNotIn("红灯", a._history[-1][1])

    def test_wild_needs_its_name_and_a_confirmation(self):
        for text in ("堵车就换成疯狂模式", "堵车就换成狂野模式"):
            out = self.style_turn(verdict(True, "wild"), text)
            self.assertEqual((out.kind, out.drive_style), ("style", "wild"))
        out = self.style_turn(verdict(True, "wild"), "堵车就换个模式")
        self.assertIn("明确说“狂野模式”", out.text)
        self.assertIn("没有改变", out.text)

    def test_crazy_mode_can_be_confirmed(self):
        # 2026-12-24 20:36: "confirm" ended in "model unavailable" and nothing could be switched.
        said = []
        a = Agent(self.gaz, self.nav, said.append, async_llm=False, vision=self.camera)
        self.addCleanup(a.close)
        self.nav.chat.return_value = call("set_style", drive_style="wild")
        a.submit("改成疯狂模式")
        self.assertIn("不等红灯", said[-1])
        self.assertEqual(a._pending["plan"], {"mode": "style", "drive_style": "wild"})
        a._execute = Mock()
        a.submit("确认")
        a._execute.assert_called_once_with({"mode": "style", "drive_style": "wild"})

    def test_unnamed_wild_is_corrected_or_explained(self):
        self.nav.chat.side_effect = [call("set_style", drive_style="wild"), call("set_style", drive_style="sport")]
        self.assertEqual(self.run_turn("开到最快").drive_style, "sport")
        self.nav.chat.side_effect = [call("set_style", drive_style="wild")] * 2
        self.assertIn("明确说“狂野模式”", self.run_turn("开到最快").text)

    def test_casual_agreement_needs_a_plan_and_no_doubt(self):
        plan = Context(nav="driving", pending="confirm")
        for text in ("好啊", "行吧！", "好，走吧", "嗯 可以的"):
            self.assertEqual(local_rule(text, plan).kind, "confirm_yes", text)
        for text in ("好吗", "可以吗", "不好", "好，不去了", "行不行", "好，先去机场", "，"):
            decision = local_rule(text, plan)
            self.assertTrue(decision is None or decision.kind != "confirm_yes", text)
        self.assertIsNone(local_rule("来吧", Context()))

    def test_unknown_conditional_wording_may_still_change_profile(self):
        out = self.style_turn(verdict(True, "comfort"), "如果前面堵了就佛系一点")
        self.assertEqual((out.kind, out.drive_style), ("style", "comfort"))
        offered = {t["function"]["name"] for t in self.nav.chat.call_args.args[1]}
        self.assertEqual(offered, {"say", "ask_user", "decide_style"})

    def plan_reply(self, text, agree=True):
        """What happens to a waiting plan when the model reads text as an answer to it."""
        a = Agent(self.gaz, self.nav, lambda s: None, async_llm=False, vision=self.camera)
        self.addCleanup(a.close)
        a._execute = Mock()
        a._pending = {"kind": "confirm", "plan": {"mode": "style", "drive_style": "wild"}}
        self.nav.chat.return_value = call("answer_plan", agree=agree)
        a.submit(text)
        return a._execute.called, a._pending is not None

    def test_model_can_pass_on_an_answer_but_doubt_never_executes(self):
        # 2026-12-24 21:44: "ok, as you say" made the planner offer another profile instead.
        for text in ("可以，按你说的来", "没问题，执行吧", "听你的", "同意，就这么定了"):
            self.assertTrue(self.plan_reply(text)[0], text)
        for text in ("这样真的可以吗", "行是行，但是先等等", "听你的，不过慢一点", "去游乐园也行", "不太想", "怎么回事", "这是什么"):
            self.assertEqual(self.plan_reply(text), (False, True), text)
        self.assertEqual(self.plan_reply("还是免了", agree=False), (False, False))

    def test_answer_tool_exists_only_while_a_plan_waits(self):
        self.nav.chat.return_value = call("answer_plan", agree=True)
        self.assertEqual(self.run_turn("听你的").kind, "failed")
        self.assertNotIn("answer_plan", [t["function"]["name"] for t in self.nav.chat.call_args.args[1]])


class FasterTests(unittest.TestCase):
    """The look that starts early, and the answer that needs no second language call."""

    setUp = PlannerTests.setUp

    def scene(self, text, sense=None, **settings):
        scene = SceneTurn(text, self.ctx, self.gaz, self.nav, self.camera, None, lambda: True, sense)
        vars(scene).update(settings)
        return scene

    def ask(self, scene):
        return interpret(scene.text, self.ctx, self.gaz, self.nav, scene)

    def test_the_look_does_not_wait_for_the_planner(self):
        looking = threading.Event()

        def picture(question, lang, facts):
            looking.set()
            return "画面答复：有一辆货车。"

        def planner(messages, tools):
            if len(self.nav.chat.call_args_list) == 1:
                self.assertTrue(looking.wait(5))        # only comes true if both run at the same time
                return call("inspect_scene", focus="前车")
            return call("say", text="前面有一辆货车。")
        self.camera.answer.side_effect, self.nav.chat.side_effect = picture, planner
        self.assertEqual(self.ask(self.scene("前面有什么", one_answer=False)).text, "前面有一辆货车。")
        self.camera.answer.assert_called_once_with("前面有什么", "zh", None)

    def test_an_unused_look_leaves_no_trace_in_the_talk(self):
        self.nav.chat.return_value = call("say", text="下一站是机场。")
        a = Agent(self.gaz, self.nav, lambda s: None, async_llm=False, vision=self.camera)
        self.addCleanup(a.close)
        a.client = Mock(connected=True, last_state={"nav": "idle"})
        a.submit("前面有什么安排")
        self.assertIsNone(a._scene_memory)
        self.assertIn({"type": "look", "trigger": "unused", "seen": False, "measured": False, "early": True},
                      [c.kwargs for c in a.client.note.call_args_list])

    def test_a_look_that_fails_early_is_reported_and_not_repeated(self):
        self.nav.chat.return_value = call("inspect_scene", focus="")
        self.camera.answer.return_value = "没有新鲜的游戏画面"
        self.assertEqual(self.ask(self.scene("前面有什么")).text, "没有新鲜的游戏画面")
        self.camera.answer.side_effect = RuntimeError("broken")
        self.assertIn("画面分析失败", self.ask(self.scene("前面有什么")).text)
        self.assertEqual(self.camera.answer.call_count, 2)

    def test_when_not_to_look_early(self):
        self.nav.chat.return_value = call("say", text="好。")
        for text, settings in (("去机场，看情况再去码头", {}), ("你刚才说什么", {}), ("前面有什么", {"head_start": False})):
            self.ask(self.scene(text, **settings))
            self.camera.answer.assert_not_called()

    def test_one_answer_saves_the_second_call(self):
        self.nav.chat.return_value = call("inspect_scene", focus="车辆")
        self.camera.answer.return_value = "画面答复：前面有 2 辆车，近的是货车。"
        scene = self.scene("前面有几辆车", lambda: "游戏实测：“前面”：2 辆车")
        out = self.ask(scene)
        self.assertEqual((out.kind, out.source, out.text), ("say", "vision", "前面有 2 辆车，近的是货车。"))
        self.assertEqual(self.nav.chat.call_count, 1)
        self.assertIn("2 辆车", self.camera.answer.call_args.args[2])
        self.assertTrue(scene.observation)

    def test_one_answer_never_promises_and_keeps_to_the_language(self):
        self.nav.chat.return_value = call("inspect_scene", focus="")
        self.camera.answer.return_value = "画面答复：前面有行人。我会帮你减速。"
        self.assertEqual(self.ask(self.scene("前面有什么")).text, "前面有行人。")
        self.ctx.lang = "en"
        self.nav.chat.side_effect = [call("inspect_scene", focus=""), call("say", text="People ahead.")]
        self.assertEqual(self.ask(self.scene("what is ahead?")).text, "People ahead.")

    def test_a_look_nobody_asked_for_is_not_read_out(self):
        # A real turn: the planner looked although the user had only named a place.
        self.nav.chat.side_effect = [call("inspect_scene", focus=""), call("say", text="要去游乐园吗？")]
        self.assertEqual(self.ask(self.scene("去游乐园")).text, "要去游乐园吗？")

    def test_decisions_still_go_through_the_planner(self):
        for text in ("如果前面堵车就开慢点", "前面堵的话开慢点", "在前面这个加油站停一下"):
            with self.subTest(text):
                self.nav.chat.reset_mock()
                self.nav.chat.side_effect = [call("inspect_scene", focus=""), verdict(False)]
                out = self.ask(self.scene(text, lambda: "游戏实测：没有车"))
                self.assertEqual(self.nav.chat.call_count, 2)
                self.assertIn("没有车", self.nav.chat.call_args.args[0][-1]["content"])
                self.assertIsNone(self.camera.answer.call_args.args[2])
                self.assertNotEqual(out.kind, "route")
