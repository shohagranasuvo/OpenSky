"""Exercise voice redirection using fake recognition, no live mic or desktop."""
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
from voice_control import VoiceJob
from voice import replacement

TASK = "Open Brave and play YT."


class Switch(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.voice = Mock()
        self.job = VoiceJob(TASK, lambda *event: self.events.append(event), self.voice)

    def test_short_forms(self):
        for phrase in ("FB", "F. B.", "Actually, Facebook instead!", "switch to face book"):
            new = replacement(phrase, TASK)
            self.assertIn("Open Facebook in Brave", new)
            self.assertIn("pause it", new)
        for phrase in ("a Facebook ad", "recommended on YouTube", "confirm", "stop"):
            self.assertIsNone(replacement(phrase, TASK))

    def test_no_early_confirm(self):
        self.job.handle("FB", .3)
        self.assertFalse(self.job.worker.pause.is_set())
        self.job.handle("FB", .95)
        self.assertTrue(self.job.worker.pause.is_set())
        self.job.handle("confirm", .95)
        self.assertFalse(self.job.confirmed)

    def test_no_stale_confirmation(self):
        self.job.handle("FB", 1)
        self.job.receive("paused", "")
        self.job.ready.set()
        self.job.deadline = time.monotonic()-1
        self.job.handle("confirm", 1)
        self.assertFalse(self.job.confirmed)

    def simulate(self, response, finished=False):
        job = self.job
        def worker():
            if finished:
                job.receive("finished", "Video playing")
            else:
                if job.worker.pause.wait(2):
                    job.receive("paused", "")
            self.events.append(("worker exited", ""))
        def blocks(*args):
            try:
                if finished:
                    self.assertTrue(job.finished.wait(2))
                yield b'fb'
                self.assertTrue(job.finished.wait(2))
                yield b'silence'
                yield b'answer'
            finally:
                self.events.append(("mic closed", ""))
        job.worker.run = worker
        self.voice.decoder.feed.side_effect = [("F B", .9), None, (response, 1)]
        with patch("voice_control.check_device",return_value=2), patch("voice_control.listen",blocks):
            job.run()

    def test_replace_only_after_shutdown(self):
        self.simulate("confirm")
        self.assertEqual(self.events[-1], ("replace",replacement("FB",TASK)))
        self.assertIn(("worker exited",""),self.events[:-1])
        self.assertIn(("mic closed",""),self.events[:-1])

    def test_after_video_started(self):
        self.simulate("confirm", True)
        self.assertEqual(self.events[0][0], "follow")
        self.assertEqual(self.events[-1][0], "replace")

    def test_switching_asks_nothing(self):
        self.simulate("")
        self.assertEqual(self.events[-1][0], "replace")
        self.assertNotIn("switch", [event[0] for event in self.events])

    def test_cancel_and_stop_while_switching(self):
        self.job.handle("FB", 1)
        self.job.handle("cancel", 1)
        self.assertTrue(self.job.pause.is_set())
        self.assertFalse(self.job.cancel.is_set())
        self.job.handle("stop", 1)

    def test_end_of_grace(self):
        self.job.receive("finished", "Done")
        self.assertFalse(self.job.interrupted())
        self.job.follow_until = time.monotonic()-1
        self.assertTrue(self.job.interrupted())


if __name__ == "__main__":
    unittest.main()
