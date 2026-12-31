"""Exercise the Num6 exchange over loopback, without GTA or an API key."""
import json
import socket
import unittest
from unittest.mock import Mock

from agent.core import Agent
from agent.gazetteer import Gazetteer


class KeyboardTests(unittest.TestCase):
    def setUp(self):
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        listener.settimeout(3)
        self.model = Mock()
        self.model.chat.return_value = {'tool_calls': [{'type': 'function', 'function': {
            'name': 'propose_route', 'arguments': '{"stops":["lsia"]}'}}]}
        self.agent = Agent(Gazetteer(), self.model, lambda text: None,
                           port=listener.getsockname()[1], game_input=True,
                           reconnect=False, allow_unverified=True)
        self.assertTrue(self.agent.connect())
        self.addCleanup(self.agent.close)
        conn, _ = listener.accept()
        self.addCleanup(conn.close)
        conn.settimeout(3)
        self.io = conn.makefile('rwb', buffering=0)
        self.addCleanup(self.io.close)
        self.assertEqual(self.read(), {'id':'num6','type':'register_agent','lang':'zh','vision':False})

    def read(self):
        return json.loads(self.io.readline())

    def send(self, **fields):
        self.io.write((json.dumps(fields) + '\n').encode())

    def keyboard(self, text):
        self.send(type='event', event='user_input', text=text)

    def next_action(self):
        while True:
            msg = self.read()
            if msg['type'] != 'get_state':
                return msg
            self.send(type='ack', id=msg['id'], ok=True, state={'nav':'idle','queue':[]})

    def propose(self):
        self.send(type='ack', id='num6', ok=True)
        self.keyboard('去洛圣都国际机场')
        reply = self.next_action()
        self.assertEqual(reply['type'], 'agent_reply')
        self.assertIn('确认', reply['text'])
        self.assertEqual(reply['phase'], 'confirm')
        self.assertEqual(self.model.chat.call_count, 1)

    def test_vision_and_reference_preserve_trip(self):
        self.send(type='ack', id='num6', ok=True)
        self.agent.vision = Mock()
        self.agent.vision.answer.side_effect = ["画面答复：两辆车。", "画面答复：右边有加油站。"]
        # Deliberately adversarial model reply: it must never become a control.
        self.model.chat.return_value['tool_calls'][0]['function'] = {
            'name':'control', 'arguments':'{"action":"stop"}'}
        for text, phase, fragment in [("前面停了几辆车？","done","两辆车"),
                                      ("在前面这个加油站这边停一下","clarify","原行程保留")]:
            self.keyboard(text)
            while True:
                msg = self.read()
                if msg["type"] == "get_spatial":    # a plugin without this request
                    self.send(type="ack", id=msg["id"], ok=False, error="unknown_type")
                    continue
                if msg["type"] != "get_state":
                    break
                self.send(type="ack", id=msg["id"], ok=True,
                          state={"nav":"driving","queue":[{"id":"lsia","name":"机场"}]})
            self.assertEqual(msg["type"],"agent_reply")
            self.assertEqual(msg["phase"],phase)
            self.assertIn(fragment,msg["text"])
        self.assertEqual(self.agent.vision.answer.call_count,2)

    def test_confirm(self):
        self.propose()
        self.keyboard('确认')
        route = self.next_action()
        self.assertEqual(route['type'], 'set_route')
        self.assertEqual(route['stops'][0]['id'], 'lsia')
        self.send(type='ack', id=route['id'], ok=True, nav='driving')
        self.assertEqual(self.read()['type'], 'agent_reply')

    def test_decline(self):
        self.propose()
        self.keyboard('不')
        answer = self.next_action()
        self.assertIn('先不出发', answer['text'])
        self.assertEqual(answer['phase'], 'done')

    def test_close_discards_confirmation(self):
        self.propose()
        self.send(type='event', event='chat_closed')
        self.keyboard('状态')
        self.assertEqual(self.next_action()['phase'], 'done')
        self.assertIsNone(self.agent._pending)

    def test_on_foot_the_confirmed_trip_survives_closing_the_window(self):
        self.propose()
        self.keyboard('好')
        route = self.next_action()
        self.send(type='ack', id=route['id'], ok=False, error='no_vehicle')
        reply = self.next_action()
        self.assertEqual(reply['phase'], 'confirm')
        self.assertIn('上车后回复「确认」', reply['text'])
        self.send(type='event', event='chat_closed')        # to get into the car
        self.keyboard('确认')
        again = self.next_action()
        self.assertEqual((again['type'], again['stops']), ('set_route', route['stops']))
        self.send(type='ack', id=again['id'], ok=True, nav='driving')
        self.assertEqual(self.next_action()['phase'], 'done')
        self.assertIsNone(self.agent._pending)
        self.assertEqual(self.model.chat.call_count, 1)

    def test_question_stays_open(self):
        self.send(type='ack', id='num6', ok=True)
        self.model.chat.return_value['tool_calls'][0]['function'] = {
            'name':'ask_user', 'arguments':'{"question":"去哪一个机场？"}'}
        self.keyboard('去机场')
        self.assertEqual(self.next_action()['phase'], 'clarify')
        self.send(type='event', event='paused')
        self.assertEqual(self.read()['phase'], 'notice')

    def test_busy_registers_after_release(self):
        import time
        self.send(type='ack', id='num6', ok=False, error='agent_busy')
        deadline = time.monotonic() + 2
        while self.agent._num6_retry_at is None and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertIsNotNone(self.agent._num6_retry_at)
        self.agent._num6_retry_at = 0
        self.assertEqual(self.read(), {'id':'num6','type':'register_agent','lang':'zh','vision':False})
        self.send(type='ack', id='num6', ok=True)
        self.keyboard("状态")
        self.assertEqual(self.next_action()['type'], 'agent_reply')
        self.assertIsNone(self.agent._num6_retry_at)

    def test_busy_retry_survives_disconnect(self):
        import time
        from unittest.mock import patch
        from agent.core import GameConnectionError
        client = self.agent.client
        def drop(line):
            client.connected = False
            raise GameConnectionError("send failed")
        with patch.object(client, 'send_raw', side_effect=drop):
            self.agent._num6_retry_at = 0
            deadline = time.monotonic() + 3
            while self.agent.client is not None and time.monotonic() < deadline:
                time.sleep(.02)
        self.assertIsNone(self.agent.client)    # detached, so reconnecting can start

    def test_busy_ignores_input(self):
        self.send(type='ack', id='num6', ok=False, error='agent_busy')
        self.keyboard('停下')
        self.send(type='ack', id='num6', ok=True)
        self.keyboard('状态')
        self.assertEqual(self.next_action()['type'], 'agent_reply')
        self.model.chat.assert_not_called()
