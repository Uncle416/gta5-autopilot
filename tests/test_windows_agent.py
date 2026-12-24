import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from agent.windows import check, local_places, PROMPT
from agent.llm import LLMChain, LLMError


class WindowsAgentTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "points.json"
            file.write_text(json.dumps({label: dict(x=i, y=2, z=3)
                                        for i, label in enumerate("AB")}), encoding="utf-8")
            self.gaz = local_places(file)

    @staticmethod
    def provider(stops):
        mock = Mock()
        mock.chat.return_value = {"tool_calls": [{"type": "function", "function": {
            "name": "propose_route", "arguments": json.dumps({"stops": stops})}}]}
        return mock

    def test_local_route(self):
        self.assertEqual(self.gaz.find_in_text(PROMPT)[0], ["B", "A"])
        self.assertTrue(self.gaz.get("B")["verified"])
        self.assertEqual(self.gaz.stop("B")["x"], 1)

    def test_reject_reversed(self):
        self.assertEqual(check(self.provider(["A", "B"]), self.gaz), "route_mismatch")

    def test_error_and_fallback(self):
        bad = Mock()
        bad.chat.side_effect = LLMError("http", "HTTP 401 private details")
        self.assertEqual(check(bad, self.gaz), "HTTP 401")
        chain = LLMChain([bad, self.provider(["B", "A"])])
        self.assertEqual(check(chain, self.gaz), "PASS")


    def test_network_retry(self):
        from unittest.mock import patch
        from agent.windows import select_models
        provider = self.provider(['B','A'])
        provider.name = 'deepseek'
        provider.chat.side_effect = [LLMError('network','UNEXPECTED_EOF secret'), provider.chat.return_value]
        log = []
        with patch('agent.windows.credentials', return_value=LLMChain([provider])) as keys, patch('builtins.input', return_value=''):
            chain = select_models(self.gaz, log.append)
        keys.assert_called_once()
        self.assertEqual(chain.providers, [provider])
        self.assertEqual(log, ['deepseek network / TLS 连接提前断开','deepseek PASS'])

    def test_manual_offline(self):
        from unittest.mock import patch
        from agent.windows import select_models
        from agent.nlu import interpret, Context
        provider = Mock()
        provider.name = 'deepseek'
        provider.chat.side_effect = LLMError('network','example')
        with patch('agent.windows.credentials', return_value=LLMChain([provider])), patch('builtins.input', return_value='o'):
            self.assertFalse(select_models(self.gaz, lambda msg: None).providers)
        self.assertEqual(interpret(PROMPT, Context(), self.gaz, None).stops, ['B','A'])

    def test_fresh_install_and_partial_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "points.json"
            gaz = local_places(path)
            self.assertIsNone(gaz.get("A"))
            self.assertEqual(check(self.provider(["casino", "observatory"]), gaz), "PASS")
            path.write_text(json.dumps({"A": dict(x=1, y=2, z=3)}), encoding="utf-8")
            gaz = local_places(path)
            self.assertTrue(gaz.get("A")["verified"])
            self.assertIsNone(gaz.get("B"))

    def test_deepseek_disables_thinking(self):
        from unittest.mock import patch
        from agent.llm import chain_from_env
        chain = chain_from_env({"DEEPSEEK_API_KEY": "mock", "DASHSCOPE_API_KEY": "mock"})
        reply = b'{"choices":[{"message":{"content":"ok"}}]}'
        bodies = {}
        for provider in chain.providers:
            with patch("agent.llm.urllib.request.urlopen") as send:
                send.return_value.__enter__.return_value.read.return_value = reply
                provider.chat([], [{}])
                bodies[provider.name] = json.loads(send.call_args.args[0].data)
        self.assertEqual(bodies["deepseek"]["thinking"], {"type": "disabled"})
        self.assertEqual(bodies["deepseek"]["tool_choice"], "required")
        self.assertNotIn("thinking", bodies["qwen"])
        self.assertEqual(bodies["qwen"]["tool_choice"], "auto")

    def test_terminal_dialogue_is_logged(self):
        from agent.core import Agent
        agent = Agent(self.gaz, None, lambda text: None, async_llm=False)
        agent.client = Mock(connected=True, last_state={"nav": "idle"})
        agent.client.request.return_value = {"ok": True, "state": {"nav": "idle"}}
        agent.submit("状态")
        notes = [c.kwargs for c in agent.client.note.call_args_list]
        self.assertEqual(notes[0], {"type": "user_input", "text": "状态"})
        self.assertEqual(notes[1]["type"], "say")

    def test_log_explains_only_http_400(self):
        from agent.windows import log_status
        self.assertEqual(log_status(LLMError("http", 'deepseek HTTP 400 {"error":\n "bad field"}')),
                         'HTTP 400 {"error": "bad field"}')
        self.assertEqual(log_status(LLMError("http", "deepseek HTTP 400 ")), "HTTP 400")
        self.assertEqual(log_status(LLMError("http", "deepseek HTTP 401 key sk-secret")), "HTTP 401")
        self.assertEqual(log_status(LLMError("timeout", "deepseek no answer")), "timeout")
