import json
import threading
import unittest
from unittest.mock import Mock
from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent.llm import LLMError
from agent.nlu import Context, interpret
from agent.perception import SceneTurn


def call(name, **args):
    return {"tool_calls":[{"id":"1", "type":"function",
            "function":{"name":name, "arguments":json.dumps(args)}}]}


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
        self.nav.chat.return_value = call("set_style",drive_style="comfort")
        said=[]
        a=Agent(self.gaz,self.nav,said.append,async_llm=False,vision=self.camera)
        self.addCleanup(a.close)
        a.submit("如果前面堵车就开慢点")
        self.assertEqual(a._pending["plan"], {"mode":"style","drive_style":"comfort"})
        self.assertIn("确认",said[-1])
        self.assertIn("画面答复",said[-1])

    def test_no_picture_does_not_guess(self):
        self.camera.answer.return_value = "没有新鲜的游戏画面"
        out=self.run_turn("去前面这个加油站")
        self.assertEqual(out.kind,"say")
        self.nav.chat.assert_not_called()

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
        def image(q):
            alive.clear()
            return "画面答复：有车"
        self.camera.answer.side_effect=image
        scene=SceneTurn("前面有什么",self.ctx,self.gaz,self.nav,self.camera,None,alive.is_set)
        self.assertEqual(scene.inspect().kind,"failed")
        self.nav.chat.assert_not_called()
