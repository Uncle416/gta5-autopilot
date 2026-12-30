import os
import threading
import time
import unittest
from ctypes import byref, c_float, c_ulong, c_void_p
from unittest.mock import Mock, patch

from agent.core import Agent
from agent.gazetteer import Gazetteer
from agent import screen
from agent.llm import LLMError
from agent.vision import Vision, choose, launch, visual_question, start


class VisionTest(unittest.TestCase):
    def test_repeated_questions_after_failure(self):
        from agent.llm import LLMError
        model = Mock()
        model.chat.side_effect = [{"content":"一"}, LLMError("network","EOF"), {"content":"三"}]
        v = Vision(model)
        v.frames.append((time.monotonic(), b"test"))
        self.assertIn("一", v.answer("前面有什么"))
        self.assertIn("中断", v.answer("现在画面里有什么"))
        self.assertIn("三", v.answer("现在画面里有什么"))

    def test_measured_surroundings_come_with_rules(self):
        model = Mock()
        model.chat.return_value = {"content": "两辆"}
        v = Vision(model)
        v.frames.append((time.monotonic(), b"test"))
        for facts in (None, "游戏实测：两辆车"):
            v.answer("前面有几辆车", "zh", facts)
            system, user = model.chat.call_args.args[0]
            self.assertEqual("游戏实测" in system["content"], bool(facts))
            self.assertEqual([c["text"] for c in user["content"] if c["type"] == "text"][1:],
                             [facts, "前面有几辆车"] if facts else ["前面有几辆车"])

    def test_a_question_waits_for_a_look_nobody_needs(self):
        model = Mock()
        model.chat.return_value = {"content": "有车"}
        v = Vision(model)
        v.frames.append((time.monotonic(), b"test"))
        v.busy.acquire()
        threading.Timer(.1, v.busy.release).start()
        self.assertIn("有车", v.answer("前面有什么"))
        with patch("agent.vision.PATIENCE", .05), v.busy:
            self.assertIn("还在处理中", v.answer("前面有什么"))
        self.assertEqual(model.chat.call_count, 1)

    @patch("agent.llm.time.sleep")
    def test_connect_retry_only(self, sleep):
        import ssl
        from agent.llm import Connection
        with patch("http.client.HTTPSConnection.connect", side_effect=[ssl.SSLEOFError(), ConnectionResetError(), None]) as connect:
            conn = Connection("example.invalid")
            conn.attempts = 5
            conn.connect()
            self.assertEqual(connect.call_count, 3)
        with patch("http.client.HTTPSConnection.connect", side_effect=ssl.SSLCertVerificationError()) as connect:
            with self.assertRaises(ssl.SSLCertVerificationError):
                Connection("example.invalid").connect()
            self.assertEqual(connect.call_count, 1)

    def test_reuse_and_no_replay(self):
        from agent.llm import Provider, LLMError
        with patch("agent.llm.Connection") as conn, patch("urllib.request.getproxies", return_value={}), patch("select.select", return_value=([], [], [])):
            client = Provider("deepseek", "https://example.invalid", "mock", "mock")
            channel = conn.return_value
            response = channel.getresponse.return_value
            response.status = 200
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            response.read.return_value = b'{"choices":[{"message":{"content":"ok"}}]}'
            for _ in range(2):
                self.assertEqual(client.chat([])["content"], "ok")
            self.assertEqual(conn.call_count, 1)
            channel.getresponse.side_effect = ConnectionResetError()
            with self.assertRaises(LLMError):
                client.chat([])
            self.assertEqual(channel.request.call_count, 3)
            self.assertIsNone(client.session.conn)

    def test_rejection_reason_survives_and_overlapping_call_does_not_wait(self):
        from agent.llm import Provider, LLMError
        with patch("agent.llm.Connection") as conn, patch("agent.llm.https_proxy", return_value=None):
            client = Provider("deepseek", "https://example.invalid", "mock", "mock")
            response = conn.return_value.getresponse.return_value
            response.status, response.read.return_value = 400, b"why it failed"
            with client._session_lock:      # another call is still running on the shared connection
                with self.assertRaisesRegex(LLMError, "HTTP 400 why it failed"):
                    client.chat([])
            self.assertIsNone(client.session.conn)
            with self.assertRaisesRegex(LLMError, "HTTP 400 why it failed"):
                client.chat([])
            self.assertFalse(client._session_lock.locked())
            self.assertIsNotNone(client.session.conn)

    def test_prompt_changes_only_at_the_end(self):
        from agent.nlu import Context, build_messages
        gaz = Gazetteer()
        idle, driving = (build_messages("去机场", Context(nav=nav, queue=queue), gaz, "GUIDE")[0]["content"]
                         for nav, queue in (("idle", []), ("driving", [{"id": "casino", "name": "赌场"}])))
        self.assertEqual(idle.split("【当前状态】")[0], driving.split("【当前状态】")[0])
        self.assertLess(len(driving.split("【当前状态】")[1]), 100)

    def test_metrics_redaction_and_no_stale_usage(self):
        import json
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from agent.llm import Provider, LLMError
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.jsonl"
            model = Provider("vision", "https://example.invalid", "secret_key", "mock")
            from unittest.mock import MagicMock
            model.session = MagicMock()
            data = {"choices":[{"message":{"content":"secret_reply"}}],
                    "usage":{"prompt_tokens":920, "completion_tokens":20, "total_tokens":940,
                             "extra":"secret_value"}}
            model.session.open.return_value.__enter__.return_value.read.return_value = json.dumps(data).encode()
            v = Vision(model, path)
            v.answer("secret_question")
            v.frames.append((time.monotonic(), b"secret_image"))
            self.assertIn("secret_reply", v.answer("secret_question"))
            model.session.open.side_effect = LLMError("http", "vision HTTP 429 secret_detail")
            v.answer("secret_question")
            raw = path.read_text()
            self.assertNotIn("secret", raw)
            self.assertNotIn("c2VjcmV0", raw)
            rows = [json.loads(line) for line in raw.splitlines()]
            self.assertEqual([r["status"] for r in rows], ["no_frame","ok","http_429"])
            self.assertEqual([r["total_tokens"] for r in rows], [None,940,None])
            self.assertEqual(rows[1]["frames"], 1)
            self.assertGreaterEqual(rows[1]["elapsed_ms"], 0)

    def test_frames(self):
        frames = [(i/2, b"jpeg") for i in range(20)]
        self.assertEqual(choose(frames, "前面是什么", 10), frames[-1:])
        selected = choose(frames, "刚才发生了什么", 10)
        self.assertEqual(len(selected), 4)
        self.assertEqual(selected[0][0], 4)
        self.assertEqual(selected[-1], frames[-1])
        self.assertFalse(choose(frames, "刚才", 12))

    def test_disabled(self):
        with patch("builtins.input", return_value=""), patch("agent.vision.Provider") as p:
            self.assertIsNone(start())
            p.assert_not_called()

    def test_the_model_can_be_changed_from_outside(self):
        from agent.vision import vision_model
        for value, expected in ((None, "qwen4-max"), ("", "qwen4-max"), ("qwen3-vl-plus", "qwen3-vl-plus")):
            with patch.dict("os.environ"):
                os.environ.pop("QWEN_VISION_MODEL", None)
                if value is not None:
                    os.environ["QWEN_VISION_MODEL"] = value
                self.assertEqual(vision_model("https://a.invalid", "k").model, expected)

    def test_newer_models_must_not_think_first(self):
        from agent.vision import vision_model
        self.assertEqual(vision_model("https://a.invalid", "k", "qwen3-vl-plus").extra_body, {})
        self.assertEqual(vision_model("https://a.invalid", "k", "qwen3.7-plus").extra_body, {"enable_thinking": False})

    def test_routes(self):
        for phrase in ["去机场", "左边停车", "停下", "好", "去刚才的加油站"]:
            self.assertFalse(visual_question(phrase))
        for phrase in ["画面里有什么", "刚才发生了什么", "看图：读路牌", "那辆车是什么颜色"]:
            self.assertTrue(visual_question(phrase))

    @patch("agent.screen.halve", return_value=b"small")
    def test_images_only_on_request(self, compact):
        model = Mock()
        v = Vision(model)
        v.answer("看图")
        model.chat.assert_not_called()
        model.chat.return_value = {"content": "车在转弯"}
        now = time.monotonic()
        v.frames.extend((now-i/2, b"jpeg") for i in reversed(range(10)))
        self.assertIn("转弯", v.answer("刚刚发生了什么"))
        self.assertEqual(compact.call_count, 3)
        self.assertIn("只有本车同一条车道", model.chat.call_args.args[0][0]["content"])
        parts = model.chat.call_args.args[0][-1]["content"]
        self.assertEqual(sum(p["type"]=="image_url" for p in parts), 4)

    def test_separate_from_navigation(self):
        seen = threading.Event()
        model, vision = Mock(), Mock()
        vision.answer.return_value = "去机场"
        model.chat.return_value = {"tool_calls": [{"function": {
            "name": "inspect_scene", "arguments": '{"focus": "前方"}'}}]}
        a = Agent(Gazetteer(), model, lambda s: seen.set(), vision=vision)
        try:
            a.submit("前面有什么？")
            self.assertTrue(seen.wait(2))
            self.assertEqual(model.chat.call_count, 1)   # screen text is never sent back as a command
            self.assertNotIn(("assistant", "去机场"), a._history)
            self.assertIsNone(a._pending)
        finally:
            a.close()


class PictureTests(unittest.TestCase):
    """The JPEGs that Windows makes: right size, right colours, and none of an empty picture."""
    @staticmethod
    def frame(width, height, padding=0):
        """Red on the left, blue on the right, the lower half green."""
        top = bytes((0, 0, 255, 0)) * (width // 2) + bytes((255, 0, 0, 0)) * (width - width // 2) + bytes(padding)
        low = bytes((0, 255, 0, 0)) * width + bytes(padding)
        return bytearray(top * (height // 2) + low * (height - height // 2))

    def look(self, jpg, points):
        gdi, shell = screen._load()[:2]
        stream, image, pixel, found = c_void_p(shell.SHCreateMemStream(jpg, len(jpg))), c_void_p(), c_ulong(), []
        gdi.GdipCreateBitmapFromStream(stream, byref(image))
        width, height = c_float(), c_float()
        gdi.GdipGetImageDimension(image, byref(width), byref(height))
        for x, y in points:
            gdi.GdipBitmapGetPixel(image, int(x * width.value), int(y * height.value), byref(pixel))
            red, green, blue = pixel.value >> 16 & 255, pixel.value >> 8 & 255, pixel.value & 255
            found.append(max((red, "red"), (green, "green"), (blue, "blue"))[1])
        gdi.GdipDisposeImage(image)
        screen._release(stream)
        return (width.value, height.value), found

    def test_size_and_colours(self):
        corners = (.1, .1), (.9, .1), (.1, .9)
        for width, height, padding, size in ((2560, 1440, 0, (1280, 720)), (2560, 1528, 256, (1206, 720)), (800, 600, 0, (800, 600))):
            for kind in (bytearray, bytes):
                with self.subTest(width=width, height=height, kind=kind):
                    pixels = memoryview(kind(self.frame(width, height, padding)))
                    jpg = screen.encode(pixels, width, height, width * 4 + padding)
                    self.assertEqual(self.look(jpg, corners), (size, ["red", "blue", "green"]))
                    self.assertEqual(self.look(screen.halve(jpg), corners)[1], ["red", "blue", "green"])
                    self.assertEqual(self.look(screen.halve(jpg), ())[0], (size[0] / 2, size[1] / 2))

    def test_an_empty_picture_is_not_kept(self):
        self.assertIsNone(screen.encode(memoryview(bytearray(1280 * 720 * 4)), 1280, 720, 5120))

    def test_no_game_no_component(self):
        self.assertIsNone(screen.game_window("no-such-program.exe"))
        with patch.object(screen, "COMPONENT", screen.COMPONENT.with_name("missing.pyd")), patch("builtins.print") as said:
            self.assertIsNone(launch(Mock(model="m")))
        self.assertIn("未能加载", said.call_args.args[0])

    def test_a_rejected_key_is_named(self):
        model = Mock()
        model.chat.side_effect = LLMError("http", "vision HTTP 401 invalid sk-secret")
        v = Vision(model)
        v.frames.append((time.monotonic(), b"jpeg"))
        self.assertEqual(v.answer("看图"), "千问不认这个密钥，看不了画面。请检查密钥和区域。")
