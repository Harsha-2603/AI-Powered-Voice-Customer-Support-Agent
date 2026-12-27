"""Local tests for Exotel WebSocket framing and call behavior."""

import asyncio
import base64
import json
import unittest
from unittest.mock import patch

from tornado.httpclient import HTTPClientError, HTTPRequest
from tornado.httpserver import HTTPServer
from tornado.netutil import bind_sockets
from tornado.websocket import websocket_connect

from document_search import SHOP_DOCUMENT
from exotel_phone import HANDOFF, HELLO, make_app


class PhoneTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.password = "local-test-password-123456"
        sockets = bind_sockets(0, address="127.0.0.1")
        port = sockets[0].getsockname()[1]
        self.server = HTTPServer(make_app(SHOP_DOCUMENT, self.password))
        self.server.add_sockets(sockets)
        self.url = f"ws://127.0.0.1:{port}/exotel"
        self.spoken = []
        self.recognition = []

        def render(text, rate):
            self.spoken.append(text)
            return b"\x01\x00" * (rate // 50)

        self.enterContext(patch("exotel_phone.render_reply", side_effect=render))
        self.enterContext(
            patch("voice_assistant.windows_speech", side_effect=lambda *_args, **_kw: self.recognition.pop(0))
        )

    def tearDown(self):
        self.server.stop()

    async def connect(self):
        token = base64.b64encode(f"exotel:{self.password}".encode()).decode()
        ws = await websocket_connect(HTTPRequest(self.url, headers={"Authorization": f"Basic {token}"}))
        ws.stream.set_nodelay(True)
        self.addCleanup(ws.close)
        await ws.write_message({
            "event": "start",
            "start": {"stream_sid": "local-stream", "media_format": {"sample_rate": "16000"}},
        })
        self.assertEqual(await self.hear(ws), HELLO)
        return ws

    async def hear(self, ws):
        output = b""
        while True:
            message = await asyncio.wait_for(ws.read_message(), 5)
            self.assertIsNotNone(message, "Connection closed before the reply")
            event = json.loads(message)
            self.assertEqual(event["stream_sid"], "local-stream")
            if event["event"] == "media":
                output += base64.b64decode(event["media"]["payload"], validate=True)
            elif event["event"] == "mark":
                self.assertTrue(output)
                self.assertEqual(len(output) % 640, 0)
                await ws.write_message(event)
                await asyncio.sleep(0.01)
                return self.spoken.pop(0)

    async def send_frames(self, ws, frame, count):
        event = {"event": "media", "media": {"payload": base64.b64encode(frame).decode()}}
        for _ in range(count):
            await ws.write_message(event)

    async def say(self, ws, text="", *, weak_word=""):
        if text:
            words = [
                {"text": word, "confidence": 0.2 if word.casefold() == weak_word else 0.95}
                for word in text.split()
            ]
            self.recognition.append({"text": text, "confidence": 0.95, "words": words})
        else:
            self.recognition.append(None)
        await self.send_frames(ws, b"\x00\x08" * 320, 10)
        await self.send_frames(ws, b"\x00\x00" * 320, 35)
        return await self.hear(ws)

    async def expect_stop(self, ws):
        event = json.loads(await asyncio.wait_for(ws.read_message(), 5))
        self.assertEqual(event, {"event": "stop", "stream_sid": "local-stream"})

    async def test_sample_questions_and_followups(self):
        ws = await self.connect()
        cases = [
            ("How much is an Eagle bag?", ("₹1,590 per bag",)),
            ("How much is it?", ("Eagle", "₹1,590 per bag")),
            ("What about Apple?", ("Apple", "₹1,295 per bag")),
            ("Can you deliver it?", ("within 5 km", "₹50", "one bag")),
            ("When do you close on Sunday?", ("9:30 PM",)),
            ("Do you deliver?", ("within 5 km", "₹50", "one bag")),
            ("Is Eagle in stock today?", ("confirm today's stock", "9848556789")),
            ("How much is Unicorn rice?", ("couldn't find", "9848556789")),
            ("How much is it?", ("couldn't find",)),
            ("How much is an Eagle or Apple bag?", ("Which rice brand",)),
            ("Eagle", ("₹1,590 per bag",)),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                answer = await self.say(ws, question)
                for fragment in expected:
                    self.assertIn(fragment, answer)

    async def test_unclear_retry_then_handoff(self):
        ws = await self.connect()
        self.assertIn("repeat the rice brand", await self.say(
            ws, "How much is an Eagle bag?", weak_word="eagle"
        ))
        self.assertEqual(await self.say(ws), HANDOFF)
        await self.expect_stop(ws)

    async def test_silence_then_keypad_handoff(self):
        ws = await self.connect()
        await self.send_frames(ws, b"\x00\x00" * 320, 400)
        self.assertIn("didn't hear", await self.hear(ws))
        await ws.write_message({"event": "dtmf", "dtmf": {"digit": "0"}})
        self.assertEqual(await self.hear(ws), HANDOFF)
        await self.expect_stop(ws)

    async def test_spoken_handoff(self):
        ws = await self.connect()
        self.assertEqual(await self.say(ws, "Please connect me to a person"), HANDOFF)
        await self.expect_stop(ws)

    async def test_uncertain_stock_brand_is_not_reused(self):
        ws = await self.connect()
        self.assertIn("₹1,590 per bag", await self.say(ws, "How much is an Eagle bag?"))
        self.assertIn("confirm today's stock", await self.say(
            ws, "Is Apple in stock today?", weak_word="apple"
        ))
        self.assertIn("couldn't find", await self.say(ws, "How much is it?"))

    async def test_disconnect_on_synthesis_failure(self):
        ws = await self.connect()
        with patch("exotel_phone.render_reply", side_effect=RuntimeError("Test failure")):
            await self.send_frames(ws, b"\x00\x00" * 320, 400)
            await self.expect_stop(ws)

    async def test_missing_authentication(self):
        with self.assertRaises(HTTPClientError) as error:
            await websocket_connect(self.url)
        self.assertEqual(error.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
