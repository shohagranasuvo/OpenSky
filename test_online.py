"""Offline protocol, recording and review tests for online voice. No API or mic."""
import asyncio
import base64
import io
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import online_voice as online


class Transport(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.proc = Mock()
        self.proc.stdin.drain = AsyncMock()
        self.stop = threading.Event()
        self.models = [{"model": "text", "inputModalities": ["text"]},
                       {"model": "voice", "inputModalities": ["audio", "text"]}]

    def replies(self, models, final):
        messages = [{"id": 1, "result": {}}, {"id": 2, "result": {"data": models}},
                    {"id": 3, "result": {"thread": {"id": "test"}}},
                    {"id": 4, "result": {"turn": {"id": "one"}}}, final]
        self.proc.stdout.readline = AsyncMock(side_effect=[json.dumps(x).encode() for x in messages])

    async def test_in_memory_wav_and_isolation(self):
        self.replies(self.models, {"method": "turn/completed", "params": {"threadId": "test",
            "turn": {"id": "one", "status": "completed",
                     "items": [{"type": "agentMessage", "text": '{"text":"Open Brave"}'}]}}})
        result = await online.exchange(self.proc, bytes(3200), online.TRANSLATE, self.stop)
        self.assertEqual(result, "Open Brave")
        requests = [json.loads(c.args[0]) for c in self.proc.stdin.write.call_args_list]
        thread = requests[-2]["params"]
        self.assertTrue(thread["ephemeral"] and thread["isolatedDynamicTools"])
        self.assertEqual(thread["dynamicTools"], [])
        self.assertEqual(thread["model"], "voice")
        prompt, audio = requests[-1]["params"]["input"]
        self.assertIn("Translate", prompt["text"])
        with wave.open(io.BytesIO(base64.b64decode(audio["url"].split(",")[1]))) as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getnframes()), (1, 16000, 1600))

    async def test_no_model_no_upload(self):
        self.replies(self.models[:1], {})
        with self.assertRaisesRegex(RuntimeError, "No audio model"):
            await online.exchange(self.proc, bytes(500), online.TRANSCRIBE, self.stop)
        self.assertEqual(self.proc.stdin.write.call_count, 3)

    async def test_service_error_is_private(self):
        self.replies(self.models, {"method": "error", "params": {"details": "private"}})
        with self.assertRaisesRegex(RuntimeError, "Online voice failed") as caught:
            await online.exchange(self.proc, bytes(500), online.TRANSCRIBE, self.stop)
        self.assertNotIn("private", str(caught.exception))

    async def test_cancel_during_network_wait(self):
        self.proc.returncode = None
        self.proc.communicate = AsyncMock()
        async def wait_forever():
            self.stop.set()
            await asyncio.sleep(10)
        self.proc.stdout.readline = wait_forever
        with patch("online_voice.shutil.which", return_value="codex"), \
             patch("asyncio.create_subprocess_exec", return_value=self.proc):
            result = await online.transcribe(bytes(400), online.TRANSCRIBE, self.stop)
        self.assertEqual(result, "")
        self.proc.terminate.assert_called_once()

    def test_bad_outputs(self):
        for raw in ('not JSON', '{}', '{"text":""}', '{"text":null}', json.dumps({"text": "x"*501})):
            with self.assertRaises(RuntimeError):
                online.result_text(raw)
        self.assertEqual(online.result_text('{"text":"ব্রেভ খুলে দাও"}'), "ব্রেভ খুলে দাও")


class Review(unittest.TestCase):
    def setUp(self):
        self.run = online.OnlineVoice("mic", online.TRANSCRIBE, Mock(), lambda: True)
        self.run.source = 1
        self.run.text = "confirm"

    @patch("online_voice.check_device", return_value=1)
    @patch("online_voice.listen")
    @patch("online_voice.Decoder")
    def test_requires_separate_confirmation(self, decoder, listen, device):
        self.run.reviewed.set()
        for speech, score, expected in [("hello", 1, False), ("confirm", .1, False),
                                         ("confirm", .95, True), ("cancel", 1, False)]:
            listen.return_value = (x for x in [bytes(100)])
            decoder.return_value.feed.return_value = (speech, score)
            self.assertEqual(self.run.confirm(), expected)
        self.assertTrue(self.run.stop.is_set())

    @patch("online_voice.check_device", return_value=1)
    @patch("online_voice.transcribe")
    def test_cancel_before_upload(self, send, device):
        self.run.stop.set()
        self.run.capture = Mock(return_value=bytes(10))
        self.assertFalse(self.run.record())
        send.assert_not_called()

    @patch("online_voice.SpeechDetector")
    @patch("online_voice.listen")
    def test_one_clip_closed_before_upload(self, listen, detector):
        events = []
        def blocks():
            try:
                for _ in range(60):
                    yield bytes(1024)
            finally:
                events.append("closed")
        listen.return_value = blocks()
        detector.return_value.score.side_effect = [1]*10 + [0]*40
        self.assertEqual(len(self.run.capture()), 42*1024)
        self.assertEqual(events, ["closed"])


if __name__ == "__main__":
    unittest.main()
