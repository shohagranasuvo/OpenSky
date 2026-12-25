"""Real offline speech checks using optional Flite. Never access a live microphone."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_voice import FakeSession
import topbar
import voice


class Decisions(unittest.TestCase):
    def test_direct_browser_requests_only(self):
        for task in ("Open Brave and play YouTube.", "Open chess.com in Brave", "Open GitHub in Firefox"):
            self.assertTrue(voice.direct_request(task))
        for task in ("Do not open Brave and play YouTube", "Open GitHub in Firefox and delete a file",
                     "I was told to open YouTube", "Send this message", "Open my bank in Brave"):
            self.assertFalse(voice.direct_request(task))

    @patch.object(voice, "open_app")
    def test_direct_bypasses_worker_only_when_confident(self, launch):
        with patch.object(voice, "Session", FakeSession):
            run = voice.VoiceSession(Mock(), "fake")
        run.transfer = True
        run.handle("open Brave and play YouTube", .59)
        self.assertFalse(run.confirmed_task)
        self.assertTrue(run.request)
        launch.assert_not_called()
        run.handle("cancel", 1)
        run.handle("open Brave and play YouTube", .9)
        self.assertFalse(run.confirmed_task)
        launch.assert_called_once_with("brave", "https://www.youtube.com/")
        self.assertEqual(run.session.calls, ["frame", "check"])

    def test_exact_targets(self):
        for text in ("Please open YouTube in Brave.", "Open Brave and play YouTube!",
                     "Open Sky, launch Brave browser and go to you tube", "visit youtube.com using Brave"):
            self.assertEqual(voice.direct_request(text), voice.Launch("youtube", "brave"))
        self.assertEqual(voice.direct_request("Open the calculator on my computer."), voice.Launch("calculator"))
        for text in ("Don't open Brave", "open youtube.com.evil", "send Open Brave",
                     "open Brave and open files", "open github in Brave; delete files",
                     "open YouTube in Brave and then send", "open Brave --incognito", "confirm"):
            self.assertIsNone(voice.direct_request(text))

    @patch.object(voice, "open_url")
    @patch.object(voice, "DesktopAppInfo")
    def test_named_browser_gets_only_the_fixed_uri(self, desktop, default):
        target = voice.direct_request("Go to YouTube in Brave")
        target.execute()
        app = desktop.new.return_value
        app.launch_uris.assert_called_once_with(["https://www.youtube.com/"], None)
        app.launch.assert_not_called()
        app.launch_uris.return_value = False
        with self.assertRaises(RuntimeError):
            target.execute()
        default.assert_not_called()

    @patch.object(voice, "open_app")
    def test_quick_voice_stays_local(self, launch):
        with patch.object(voice, "Session") as session:
            run = voice.VoiceSession(Mock(), "fake", quick=True)
        run.session.expired.return_value = run.session.paused.is_set.return_value = False
        for phrase in ("next tab", "send a message", "delete a file", "confirm", "search"):
            run.handle(phrase, 1)
        run.handle("Open YouTube in Brave", .6)
        self.assertIsNone(run.request)
        self.assertFalse(run.confirmed_task)
        launch.assert_not_called()
        run.handle("Open YouTube in Brave", .9)
        run.handle("Actually, open Facebook.", .97)
        self.assertEqual(launch.call_count, 2)
        launch.assert_called_with("brave", "https://www.facebook.com/")
        run.session.screenshot.assert_not_called()
        run.session.chord.assert_not_called()
        run.session.start.assert_not_called()
        run.session.paused.is_set.return_value = True
        run.handle("Open Brave", 1)
        self.assertEqual(launch.call_count, 2)

    def test_confirmation_requires_agreement(self):
        decoder = Mock(dictation=False, too_long=False, audio=bytes(3200))
        decoder.cancelled.return_value = False
        decoder.rec.FinalResult.return_value = '{"text":"[unk]"}'
        decoder.whisper.transcribe.return_value = [Mock(text="Confirm.", probability=.99)]
        self.assertEqual(voice.Decoder.finalize(decoder), ("[repeat confirm]", 0))

    def test_status_does_not_echo_private_text(self):
        self.assertEqual(topbar.step("Entering text"), "Typing")
        self.assertEqual(topbar.step("Private text from a document"), "Working…")

    @patch.object(voice, "pulse")
    def test_unplugged_input_excluded(self, pulse):
        pulse.return_value = '[{"name":"jack","properties":{},"active_port":"in",' \
                             '"ports":[{"name":"in","availability":"not available"}]}]'
        self.assertFalse(voice.microphones())


@unittest.skipUnless(shutil.which("flite"), "optional Flite synthesizer missing")
class Spoken(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.decoder = voice.Decoder()

    def speak(self, phrase, speaker="slt"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "speech.wav"
            subprocess.run(["flite", "-voice", speaker, "-t", phrase, "-o", path], check=True)
            with wave.open(str(path)) as src:
                self.assertEqual((src.getframerate(), src.getsampwidth(), src.getnchannels()), (16000, 2, 1))
                pcm = bytes(8000) + src.readframes(src.getnframes()) + bytes(46080)
        self.decoder.reset()
        for i in range(0, len(pcm), 1600):
            result = self.decoder.feed(pcm[i:i + 1600])
            if result:
                return result
        self.fail(f"Missed {phrase}")

    def test_local_action(self):
        with patch.object(voice, "Session", FakeSession):
            run = voice.VoiceSession(Mock(), "fake")
        run.handle(*self.speak("scroll down"))
        self.assertEqual(run.session.calls[-1], ("keys", [65366]))

    @patch.object(voice, "open_app")
    def test_spoken_youtube(self, launch):
        with patch.object(voice, "Session", FakeSession):
            run = voice.VoiceSession(Mock(), "fake")
        run.handle(*self.speak("open YouTube in Brave"))
        launch.assert_called_once_with("brave", "https://www.youtube.com/")

    def test_voice_task_and_confirmation(self):
        with patch.object(voice, "Session", FakeSession):
            run = voice.VoiceSession(Mock(), "fake")
        run.transfer = True
        run.handle(*self.speak("open my downloads and find the newest PDF", "rms"))
        self.assertFalse(run.confirmed_task)
        run.handle(*self.speak("confirm", "rms"))
        self.assertIn("newest pdf", run.confirmed_task.lower())

    def test_switch_and_stop(self):
        spoken, score = self.speak("open brave and play YouTube")
        self.assertTrue(voice.direct_request(spoken))
        self.assertGreaterEqual(score, .65)
        new, score = self.speak("F B")
        self.assertGreaterEqual(score, .55)
        self.assertIn("Facebook in Brave", voice.replacement(new, spoken))
        for phrase in ("pause", "stop"):
            self.assertEqual(voice.command(self.speak(phrase)[0]), phrase)


if __name__ == "__main__":
    unittest.main()
