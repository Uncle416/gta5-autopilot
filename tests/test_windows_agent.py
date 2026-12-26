import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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

    def rejected_qwen(self, typed):
        """Starts with a DeepSeek key that works and a Qwen key that does not; returns the chain and the log."""
        from agent import windows
        from agent.llm import QWEN_BEIJING
        deepseek, qwen = self.provider(["B", "A"]), self.provider(["B", "A"])
        deepseek.name, qwen.name, qwen.api_key = "deepseek", "qwen", "old"
        good = qwen.chat.return_value
        qwen.chat.side_effect = lambda *a: good if qwen.api_key == "right" else self.fail_401()
        log = []
        with patch.object(windows, "credentials", return_value=LLMChain([deepseek, qwen])), \
                patch("getpass.getpass", side_effect=typed) as asked, patch("builtins.input", return_value="b"):
            chain = windows.select_models(self.gaz, log.append)
        self.assertEqual(asked.call_count, len(typed))
        self.assertIs(chain.qwen, qwen if "right" in typed else None)     # nothing may go on using the rejected key
        if "right" in typed:
            self.assertEqual(qwen.base_url, QWEN_BEIJING)
        return chain, log

    @staticmethod
    def fail_401():
        raise LLMError("http", "qwen HTTP 401")

    def test_rejected_qwen_key_is_asked_again_at_once(self):
        chain, log = self.rejected_qwen(["wrong", "right"])
        self.assertEqual([p.name for p in chain.providers], ["deepseek", "qwen"])
        self.assertEqual(log, ["deepseek PASS", "qwen HTTP 401", "qwen HTTP 401", "qwen PASS"])

    def test_going_on_without_qwen(self):
        chain, log = self.rejected_qwen([""])
        self.assertEqual([p.name for p in chain.providers], ["deepseek"])
        self.assertEqual(log, ["deepseek PASS", "qwen HTTP 401"])

    def test_vision_uses_the_key_without_asking(self):
        from agent import vision
        qwen = Mock(base_url="https://example.test/v1", api_key="mock")
        with patch("builtins.print"), patch("builtins.input", return_value="YES") as asked, \
                patch("getpass.getpass", side_effect=AssertionError("asked for a key")), patch.object(vision, "launch") as launch:
            vision.start(qwen)
            self.assertEqual(asked.call_count, 1)
            self.assertEqual(launch.call_args.args[0].api_key, "mock")
            self.assertIsNone(vision.start(None))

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
            with patch.object(provider.session, "open") as send:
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


class RegionTests(unittest.TestCase):
    def test_both_prompts_default_to_singapore(self):
        from agent import vision, windows
        from agent.llm import QWEN_BEIJING, QWEN_SINGAPORE
        cases = [([""], QWEN_SINGAPORE), (["2"], QWEN_SINGAPORE), (["I"], QWEN_SINGAPORE),
                 (["b"], QWEN_BEIJING), (["1", "B"], QWEN_BEIJING)]
        for answers, url in cases:
            with patch.dict("os.environ", {"DASHSCOPE_API_KEY": "mock"}, clear=True), patch("builtins.print"), \
                    patch("sys.stdin.isatty", return_value=True), patch("getpass.getpass", return_value=""):
                with self.subTest(answers), patch("builtins.input", side_effect=answers):
                    self.assertEqual(windows.credentials().providers[0].base_url, url)
                with self.subTest(answers), patch("builtins.input", side_effect=answers):
                    self.assertEqual(vision.separate_model().base_url, url)


class ProxyTests(unittest.TestCase):
    def test_request_through_proxy_still_names_the_target(self):
        import urllib.request
        from agent.llm import Session
        with patch("agent.llm.https_proxy", return_value="http://127.0.0.1:7897"), \
                patch("agent.llm.Connection") as connection:
            conn = connection.return_value
            conn.getresponse.return_value = Mock(status=200)
            Session().open(urllib.request.Request("https://api.deepseek.com/models"), 5)
        self.assertEqual(connection.call_args.args, ("127.0.0.1", 7897))
        self.assertEqual(conn.set_tunnel.call_args.args[0], "api.deepseek.com")
        method, path = conn.request.call_args.args[:2]
        self.assertEqual((method, path), ("GET", "/models"))

    def test_windows_exceptions_match_by_name_without_dns(self):
        import os
        from agent.llm import https_proxy
        if os.name != "nt":
            self.skipTest("Windows proxy settings")
        with patch("urllib.request.getproxies", return_value={"https": "127.0.0.1:1"}), \
                patch("urllib.request.getproxies_environment", return_value={}), \
                patch("socket.getfqdn", side_effect=AssertionError("reverse DNS")), \
                patch("winreg.QueryValueEx", return_value=("localhost;*.internal.test;<local>", 1)):
            self.assertEqual(https_proxy("api.deepseek.com"), "127.0.0.1:1")
            self.assertIsNone(https_proxy("model.internal.test"))
