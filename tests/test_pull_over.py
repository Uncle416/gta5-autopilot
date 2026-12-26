"""'Stop up ahead': the car stands at the roadside and the trip stays, until the user says "continue"."""
import time
import unittest

from agent.nlu import Context, local_rule
from tests.test_agent import AgentTest, tool
from tests.test_roam import OnGrid


class Phrases(unittest.TestCase):
    def test_plain_wishes_need_no_model(self):
        for text in ("在前面停一下", "靠边停一下吧", "停一下", "停一会儿", "靠边", "能不能在前面停一下", "在前面找个安全的地方停一停",
                     "前面路边停一下可以吗", "把车停在路边", "停在这里吧", "Pull over, please", "stop up ahead", "Can you stop for a bit?",
                     "pull over when it's safe", "stop at the side of the road", "could you stop just ahead", "wait here"):
            decision = local_rule(text, Context())
            self.assertEqual((decision.kind, decision.action), ("control", "pull_over"), text)

    def test_stop_still_ends_the_trip(self):
        for text in ("停下", "停车", "停", "快停下", "stop", "stop the car", "please stop now"):
            self.assertEqual(local_rule(text, Context()).action, "stop", text)

    def test_places_questions_and_fillers_are_not_taken(self):
        for text in ("在前面这个加油站停一下", "到机场停一下", "在那儿停一下", "停在那辆车后面", "前面停了几辆车", "前面停着车", "别停", "不要靠边停",
                     "停车场", "前面", "stop at the gas station", "pull over at the airport", "stop over there", "don't stop here",
                     "why did you stop here", "wait a minute", "a moment", "stop at the next stop"):
            self.assertIsNone(local_rule(text, Context()), text)


class OnTheWay(AgentTest):
    speedup = 60.0

    def start(self, **kw):
        a = self.make(tool("propose_route", stops=["casino", "observatory"]), **kw)
        a.submit("先去赌场再去天文台")
        a.submit("好")
        self.wait_said("正在前往钻石赌场")
        return a

    def test_parks_keeps_the_trip_and_goes_on_when_told(self):
        a = self.start()
        a.submit("在前面停一下")
        self.wait_said("找地方靠边停，行程保留")
        self.assertIn("钻石赌场", self.wait_said("已靠边停好"))
        self.assertEqual((self.game.nav, self.queue_ids()), ("parked", ["casino", "observatory"]))
        where = list(self.game.pos)
        time.sleep(.4)
        self.assertEqual(self.game.pos, where)
        a.submit("还有多远")
        self.assertIn("说「继续」接着走", self.wait_said("已靠边停着，目标是钻石赌场"))
        a.submit("靠边停")
        self.wait_said("车已经靠边停着了")
        a.submit("继续")
        self.wait_said("好，继续走")
        self.wait_said("继续前往钻石赌场")
        self.wait_said("已到达钻石赌场")
        self.wait_said("正在前往" + self.gaz.name("observatory"))
        self.assertNeverSaid("下一站。")                    # it was the same stop all along

    def test_the_user_can_change_their_mind(self):
        self.game.roadside = 400.0
        a = self.start()
        a.submit("靠边停")
        time.sleep(.1)
        a.submit("继续")
        self.wait_said("继续前往钻石赌场")
        self.wait_said("已到达钻石赌场")
        self.assertNeverSaid("已靠边停好")

    def test_stop_ends_the_trip_while_parked(self):
        a = self.start()
        a.submit("靠边停")
        self.wait_said("已靠边停好")
        a.submit("停下")
        self.wait_said("已停止，行程已清空")
        self.assertEqual((self.game.nav, self.game.queue, a._hold), ("idle", [], False))

    def test_another_destination_can_be_chosen_while_parked(self):
        a = self.start()
        a.submit("靠边停")
        self.wait_said("已靠边停好")
        a.llm.replies.append(tool("propose_route", stops=["lsia"]))
        a.submit("改去机场")
        a.submit("好")
        self.wait_said("正在前往洛圣都国际机场")
        self.wait_until(lambda: not a._hold)

    def test_no_place_is_admitted_and_the_car_drives_on(self):
        self.game.roadside = 0
        self.game.pos[:2] = [-3000, 3000]
        a = self.start()
        a.submit("靠边停")
        self.wait_said("没找到能靠边停的地方")
        self.wait_said("已到达钻石赌场", 12)
        self.wait_said("秒后前往")                          # nothing is held back any more

    def test_a_stop_reached_first_is_where_the_car_stays(self):
        self.game.roadside = 90000.0
        a = self.start()
        a.submit("在前面停一下")
        self.wait_said("车停在这一站不走")
        time.sleep(.5)                                      # far longer than the usual pause at a stop
        self.assertEqual((self.game.nav, self.queue_ids()), ("waiting", ["observatory"]))
        self.assertNeverSaid("秒后前往")
        a.submit("继续")
        self.wait_said("正在前往" + self.gaz.name("observatory"))

    def test_asked_at_a_stop_the_car_does_not_go_on_by_itself(self):
        a = self.start(dwell_s=.6)
        self.wait_said("已到达钻石赌场")
        a.submit("停一下")
        self.wait_said("先停在这里")
        time.sleep(1)
        self.assertEqual(self.game.nav, "waiting")

    def test_a_plan_on_the_table_stays_there(self):
        a = self.start()
        a.llm.replies.append(tool("propose_route", stops=["lsia"]))
        a.submit("改去机场")
        a.submit("在前面停一下")
        self.wait_said("刚才的方案还没有执行")
        self.assertEqual(a._pending["kind"], "confirm")

    def test_an_older_plugin_cannot(self):
        self.game.roadside = None
        a = self.start()
        a.submit("靠边停")
        self.assertIn("行程没有改动", self.wait_said("还不会靠边停车"))
        self.assertEqual((self.game.nav, a._hold), ("driving", False))

    def test_nothing_to_do_without_a_trip(self):
        a = self.make()
        a.submit("靠边停")
        self.wait_said("现在没有在自动驾驶")

    def test_in_english(self):
        a = self.start()
        a.submit("pull over up ahead")
        self.wait_said("I will pull over where there is room")
        self.assertIn('Say "continue" to go on', self.wait_said("Parked at the roadside."))
        a.submit("continue")
        self.wait_said("Going on to")


class LongDrive(OnGrid):
    speedup = 100.0

    def test_nothing_sends_a_parked_car_on(self):
        a = self.make()
        a.submit("一直跑")
        a.submit("好")
        self.wait_said("正在前往")
        a.submit("在前面停一下")
        self.wait_until(lambda: self.game.nav in ("parked", "waiting"))
        a._halted_at = time.monotonic() - 60
        time.sleep(1.3)                                     # the agent looks after a halted drive once a second
        self.assertIn(self.game.nav, ("parked", "waiting"))
        self.assertNeverSaid("我再发一次指令")
        a.submit("继续")
        self.wait_until(lambda: len([s for s in self.said if s.startswith("已到达")]) >= 2)


if __name__ == "__main__":
    unittest.main()
