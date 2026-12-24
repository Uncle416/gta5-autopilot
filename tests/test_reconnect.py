"""Loopback-only reconnect tests. Never connect to a running game."""
import json
import threading
import time
import unittest

from agent.core import Agent
from agent.gazetteer import Gazetteer
from mock_game import MockGame


class RegistrationGame(MockGame):
    registrations = 0

    def _handle_line(self, cid, line):
        obj = json.loads(line)
        if obj.get("type") == "register_agent":
            self.registrations += 1
            return self._ack(cid, obj["id"])
        if obj.get("type") == "agent_reply":
            return
        return super()._handle_line(cid, line)


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        self.game = RegistrationGame(port=0, heartbeat_s=0.05).start()
        self.addCleanup(self.game.stop)
        self.lines = []
        self.a = Agent(Gazetteer(), None, self.lines.append, port=self.game.port,
                       ack_timeout=0.22, game_input=True)
        self.addCleanup(self.a.close)

    def wait(self, predicate, timeout=3):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.01)
        self.fail(str(self.lines))

    def test_muted_probes_then_one_recovery(self):
        a, g = self.a, self.game
        self.assertTrue(a.connect())
        self.wait(lambda: a._input_client is not None)
        old = a.client
        g.mute_acks = True
        g._drop_clients()
        self.wait(lambda: a._retrying)
        for _ in range(10):
            a.start_reconnect()
        for count in (2, 3):
            self.wait(lambda: g._next_client >= count and not g._clients)
            self.assertIsNone(a.client)
            self.assertEqual(g._next_client, count)
            self.assertEqual(g.registrations, 1)
        g.mute_acks = False
        self.wait(lambda: a._input_client is not None and not a._retrying, 6)
        self.assertEqual(len(g._clients), 1)
        self.assertEqual(g.registrations, 2)
        self.assertIsNot(old, a.client)
        a._on_event({"event":"disconnected"}, old)
        a._on_event({"event":"paused"}, old)
        g._emit("paused")
        g._emit("resumed")
        self.wait(lambda: any("已恢复" in s for s in self.lines))
        self.assertEqual(sum("热键关闭" in s for s in self.lines), 1)
        self.assertEqual(sum("连接断了" in s for s in self.lines), 1)
        self.assertEqual(sum("已重新连上" in s for s in self.lines), 1)
        self.assertFalse(a._retrying)
        self.assertEqual(g._next_client, 4)

    def test_close_during_probe(self):
        self.game.mute_acks = True
        self.a.ack_timeout = 10
        self.a.start_reconnect()
        self.wait(lambda: self.a._probe is not None)
        self.a.close()
        self.wait(lambda: not self.a._retrying and not self.game._clients)
        self.assertFalse(self.a.connect())

    def test_repeated_connect_is_idempotent(self):
        callers = [threading.Thread(target=self.a.connect) for _ in range(6)]
        for t in callers:
            t.start()
        for t in callers:
            t.join(3)
        self.wait(lambda: self.a._input_client is not None)
        self.assertEqual(self.game._next_client, 1)
        self.assertEqual(self.game.registrations, 1)

    def test_old_session_cannot_continue(self):
        self.assertTrue(self.a.connect())
        old = self.a.client
        self.a._pending = {"kind":"confirm"}
        self.a.mission_id = "trip"
        self.game._drop_clients()
        self.wait(lambda: self.a.client is None)
        self.assertIsNone(self.a._pending)
        self.wait(lambda: self.a._input_client is not None)
        self.a._auto_continue("trip", old)
        self.assertEqual(self.a.client._next_id, 1)


    def test_change_trip_after_reconnect_and_stop_without_network(self):
        from unittest.mock import Mock
        from agent.llm import LLMError
        a, g = self.a, self.game
        g.speedup = 1.0
        a.allow_unverified = True  # mock game only
        a.async_llm = False
        a.llm = Mock()
        self.assertTrue(a.connect())
        self.wait(lambda: a._input_client is not None)

        def plan(text, stops):
            a.llm.chat.return_value = {"tool_calls": [{"function": {
                "name":"propose_route", "arguments":json.dumps({"stops":stops})}}]}
            a.submit(text)
            self.assertEqual(a._pending["kind"], "confirm")
            a.submit("好")
            self.assertEqual([s["id"] for s in g.queue], stops)

        plan("去洛圣都国际机场", ["lsia"])
        first = g.mission_id
        plan("再加一站游乐园", ["lsia", "del_perro_pier"])
        self.assertEqual(g.mission_id, first)
        old = a.client
        g._drop_clients()
        self.wait(lambda: a._input_client is not None and a.client is not old)
        self.assertEqual(g.mission_id, first)
        self.assertEqual([s["id"] for s in g.queue], ["lsia", "del_perro_pier"])
        plan("不去机场，直接去游乐园", ["del_perro_pier"])
        self.assertNotEqual(g.mission_id, first)
        a.llm.chat.side_effect = LLMError("network", "offline")
        a.submit("改去机场")
        self.assertEqual([s["id"] for s in g.queue], ["del_perro_pier"])
        calls = a.llm.chat.call_count
        a.submit("停下")
        self.assertEqual(a.llm.chat.call_count, calls)
        self.assertEqual((g.nav, g.queue, g.autopilot), ("idle", [], False))
