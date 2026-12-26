import json
import unittest
from unittest.mock import Mock
from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent.nlu import Context, _validate, interpret
from agent.llm import LLMChain, LLMError
from agent.windows import failure


class StyleTests(unittest.TestCase):
    def setUp(self):
        self.gaz = Gazetteer()
        self.model = Mock()
        self.said = []
        self.agent = Agent(self.gaz, self.model, self.said.append, async_llm=False, allow_unverified=True)
        self.client = self.agent.client = Mock()
        self.client.last_state = {'nav':'driving', 'drive_style':'standard', 'queue':[]}
        self.client.request.return_value = {'state':self.client.last_state, 'ok':True, 'drive_style':'sport'}

    def model_reply(self, name, **data):
        self.model.chat.return_value = {'tool_calls':[{'function':{'name':name,'arguments':json.dumps(data)}}]}

    def test_only_style(self):
        self.model_reply('set_style', drive_style='sport')
        self.agent.submit('快一点')
        self.client.request.assert_not_called()
        self.assertIn('运动', self.said[-1])
        self.agent.submit('好')
        self.assertEqual(self.client.request.call_args.args[0], 'set_style')
        self.assertIn('已切换', self.said[-1])

    def test_style_event_is_only_logged(self):
        self.agent._on_event({'type':'event', 'event':'style_changed', 'from':'comfort', 'to':'standard',
                              'source':'hotkey', 'mission_id':None}, self.client)
        self.assertEqual(self.said, [])

    def test_combined(self):
        self.model_reply('propose_route', stops=['lsia'], drive_style='comfort')
        self.agent.submit('去洛圣都国际机场，慢慢开')
        self.assertIn('舒适', self.said[-1])
        self.agent.submit('确认')
        self.assertEqual(self.client.request.call_args.args[0], 'set_route')
        self.assertEqual(self.client.request.call_args.kwargs['drive_style'], 'comfort')

    def test_cancel(self):
        self.model_reply('set_style', drive_style='wild')
        self.agent.submit('切到狂野模式')
        self.assertIn('不等红灯', self.said[-1])
        self.agent.submit('不')
        self.client.request.assert_not_called()
        self.assertEqual(self.said[-1], '好，不换了，还是标准 80 km/h。')       # 22:18 on 26 December it spoke of the trip

    def test_faster_than_sport(self):
        """"再快点" in sport style was answered with the offer to switch to sport."""
        self.client.last_state.update(drive_style='sport')
        self.model_reply('set_style', drive_style='sport')
        self.agent.submit('再快点')
        self.assertIsNone(self.agent._pending)
        self.assertEqual(self.said, ['现在已经是运动 120 km/h。再快只有狂野 180 km/h，不等红灯，想要就说“狂野模式”。'])
        self.agent._speak('en')
        self.agent.submit('even faster')
        self.assertTrue(self.said[-1].startswith('The car is already in Sport (120 km/h). Only Wild (180 km/h) is faster'), self.said[-1])
        self.client.request.assert_not_called()

    def test_faster_than_wild(self):
        self.client.last_state.update(drive_style='wild')
        self.model_reply('set_style', drive_style='wild')
        self.agent.submit('再快点')
        self.assertEqual(self.said, ['现在已经是狂野 180 km/h（不等红灯）。这是最快的一档。'])
        for text in ('不要狂野', '别疯狂了'):        # a mistake of the model is still caught
            self.assertIsNone(_validate('set_style', {'drive_style':'wild'}, text, Context(drive_style='wild'), self.gaz)[0])
        self.assertIsNone(_validate('propose_route', {'stops':['lsia'], 'drive_style':'wild'}, '去机场', Context(drive_style='wild'), self.gaz)[0])

    def test_the_route_is_only_mentioned_when_there_is_one(self):
        self.model_reply('set_style', drive_style='comfort')
        self.agent.submit('慢一点')
        self.assertEqual(self.said[-1], '切换为舒适 50 km/h。确认吗？（好 / 不）')
        self.client.last_state['queue'] = [{'id': 'casino', 'name': '钻石赌场'}]
        self.agent.submit('慢一点')
        self.assertIn('保留原路线', self.said[-1])

    def test_guard(self):
        for label in ('wild','bogus',1):
            self.assertIsNone(_validate('set_style', {'drive_style':label},'赶时间',Context(), self.gaz)[0])

    def test_offline(self):
        for text,mode in [('慢慢开','comfort'),('再慢点','comfort'),('再快点','sport'),('不要闯红灯','standard'),('快一点','sport'),('我赶时间，开快一点','sport'),('狂野模式','wild')]:
            self.assertEqual(interpret(text,Context(),self.gaz,None).drive_style,mode)
        d = interpret('去洛圣都国际机场，运动模式', Context(), self.gaz, None)
        self.assertEqual((d.stops, d.drive_style), (['lsia'],'sport'))

    def test_provider_diagnostics(self):
        bad, good = Mock(), Mock()
        bad.chat.side_effect = LLMError('network','[WinError 10054] secret')
        chain = LLMChain([bad,good])
        trace = []
        chain.on_attempt = lambda p,e: trace.append(failure(e) if e else 'ok')
        chain.chat([])
        self.assertEqual(trace,['network / 连接被重置','ok'])
