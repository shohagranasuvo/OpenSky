"""Offline Linux mode, consent and voice regression checks."""
import os
from pathlib import Path
import pty
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from linux_engine import ENGINE, LinuxJob, QUESTION, validate
from test_voice import FakeSession
from voice import VoiceSession


class Modes(unittest.TestCase):
    def test_refuse_unbound_background(self):
        with self.assertRaises(ValueError):
            validate("background", "chatgpt:", "")
        self.assertEqual(validate("background", "chatgpt:", "pid:1234"), ("chatgpt:", "pid:1234"))

    def test_reject_bad_options(self):
        for mode, provider in [("drive","chatgpt:"),("guide","api_key"),("guide","openai:"),
                               ("guide","ollama:bad --other")]:
            with self.assertRaises(ValueError):
                validate(mode, provider, "")

    def test_demo_forces_no_provider(self):
        self.assertEqual(validate("demo","openai:example","browser"), ("fake:demo",""))

    @unittest.skipUnless(ENGINE.is_file(), "optional Linux runtime missing")
    def test_demo(self):
        job = LinuxJob("demo", Mock(), "demo", "", "")
        job.run()
        self.assertIn("dry run", job.result, job.error)
        self.assertIn("Planned steps", job.result)
        self.assertIn("click", job.result)
        self.assertIn("Enter text (hidden)", job.result)

    def test_approval_and_decline(self):
        for approve in (True, False):
            asks = []
            def answer(kind, value):
                if kind == "consent":
                    asks.append(value)
                    (job.accepted if approve else job.cancel).set()
            job = LinuxJob("test", answer, "guide", "chatgpt:", "")
            master, slave = pty.openpty()
            code = "import sys; s=input('Recipient: test. '+sys.argv[1]); print('say: approved' if s=='y' else 'say: no')"
            proc = subprocess.Popen([sys.executable, "-c", code, QUESTION],
                                    stdin=slave,stdout=slave,stderr=slave)
            os.close(slave)
            try:
                job.read_client(proc,master)
                self.assertEqual(asks,["Recipient: test. "])
                self.assertEqual(job.result, "approved" if approve else "")
            finally:
                os.close(master)
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=2)

    def test_repeat_only_scroll(self):
        with patch("voice.Session", FakeSession):
            run = VoiceSession(Mock(), "test")
        run.handle("again", 1)
        self.assertFalse(run.session.calls)
        run.handle("scroll down", 1)
        run.handle("a little more", 1)
        self.assertEqual(run.session.calls[-1][-1], 2)
        run.pause()
        self.assertIsNone(run.last_scroll)


if __name__ == "__main__":
    unittest.main()
