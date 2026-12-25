"""Voice safety and routing tests. No microphone, desktop access or app launches."""
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import voice
from voice import VoiceSession, command



class FakeSession:
    def __init__(self):
        self.closed = threading.Event()
        self.path = None
        self.paused = threading.Event()
        self.calls = []
        self.view = False

    def start(self):
        self.calls.append("approved")

    def monitor(self, *, ocr=True):
        assert not ocr
        self.calls.append("armed")

    def expired(self):
        return self.closed.is_set()

    def arm(self):
        self.calls.append("resume")
        self.paused.clear()
        self.view = False

    def screenshot(self):
        self.calls.append("frame")
        self.view = True

    def check(self, for_input):
        assert self.view and for_input and not self.closed.is_set()
        self.calls.append("check")
        if self.paused.is_set():
            raise voice.Paused()

    def chord(self, symbols):
        self.calls.append(("keys", symbols))

    def notify(self, *args):
        self.calls.append(args)

    def close(self):
        self.closed.set()
        self.calls.append("released")


class Commands(unittest.TestCase):
    def setUp(self):
        self.events = []
        with patch.object(voice, "Session", FakeSession):
            self.run_voice = VoiceSession(lambda *event: self.events.append(event), "test")
        self.session = self.run_voice.session

    def say(self, *phrases):
        for phrase in phrases:
            self.run_voice.handle(phrase, 1)

    @patch.object(voice, "Decoder")
    @patch.object(voice, "check_device", return_value=1)
    def test_full_task_handoff_reuses_grant(self, _, decoder):
        from voice_window import Panel
        task = "Open files and find my newest PDF."
        self.run_voice.transfer = True
        decoder.return_value.feed.side_effect = [(task, .9), ("Confirm.", .95)]
        with patch.object(voice, "listen", return_value=(bytes(3200) for _ in range(2))):
            self.run_voice.run()
        self.assertIn(("task_preview", task), self.events)
        self.assertEqual(self.events[-1], ("confirmed", task))
        self.assertFalse(self.session.closed.is_set())
        panel = Mock(current=self.run_voice, closing=False)
        Panel.update(panel, self.run_voice, *self.events[-1])
        panel.start_job.assert_called_once_with(task, voice=self.run_voice)

    def test_task_requires_fresh_confirmation(self):
        task = "Find my newest PDF"
        self.say(task, "cancel", "confirm")
        self.assertFalse(self.run_voice.confirmed_task)
        self.say(task)
        self.run_voice.request.expires = time.monotonic() - 1
        self.say("confirm")
        self.assertFalse(self.run_voice.confirmed_task)
        self.say(task)
        self.run_voice.handle("confirm", .2)
        self.assertFalse(self.run_voice.confirmed_task)
        self.say("[unclear speech]", "confirm")
        self.assertFalse(self.run_voice.confirmed_task)

    def test_full_transcript_overrides_short_guess(self):
        decoder = Mock(dictation=False, too_long=False, audio=bytes(3200))
        decoder.cancelled.return_value = False
        decoder.rec.FinalResult.return_value = json.dumps({
            "text": "open files", "result": [{"conf": .99}]})
        task = "Open files and show my downloads."
        decoder.whisper.transcribe.return_value = [Mock(text=task, probability=.9)]
        self.assertEqual(voice.Decoder.finalize(decoder), (task, .9))

    def test_text_without_voice(self):
        from voice_window import Panel
        panel = Mock(current=None)
        launch = panel.start_job
        panel.task.get_visible.return_value = False
        panel.entry.get_text.return_value = "  "
        Panel.send_text(panel)
        launch.assert_not_called()
        panel.entry.get_text.return_value = "  Open my Downloads folder  "
        Panel.send_text(panel)
        launch.assert_called_once_with("Open my Downloads folder")
        panel.entry.set_text.assert_called_once_with("")
    def test_optional_prefix(self):
        for phrase in voice.COMMANDS | voice.ALIASES.keys():
            for prefix in ("", "sky ", "open sky "):
                self.assertEqual(command(prefix + phrase), voice.ALIASES.get(phrase, phrase))
                if phrase != "open canva":
                    self.assertIn(prefix + phrase, voice.GRAMMAR)
        self.assertEqual(command("Open the calculator!"), "open calculator")

    def test_exact_commands(self):
        for phrase in ("open terminal", "open files [unk]", "open sky", "sky", "sky open terminal",
                       "sky click approve", "sky open calculator then delete files",
                       "yesterday sky scroll up", "sky open files [unk]", "sky enter"):
            self.assertIsNone(command(phrase))
        self.assertEqual(command("  Open   SKY open Files "), "open files")
        self.assertEqual(command("Sky open you tube"), "open youtube")

    @patch.object(voice, "open_app")
    def test_app_requires_confidence_and_new_frame(self, launch):
        self.run_voice.handle("open calculator", .25)
        launch.assert_not_called()
        self.say("open calculator")
        self.assertEqual(self.session.calls, ["frame", "check"])
        launch.assert_called_once_with("calculator")

    def test_shortcuts_and_scroll(self):
        self.say("next tab", "scroll down")
        self.assertEqual(self.session.calls[2][0], "keys")
        self.assertEqual(self.session.calls[-1], ("keys", [65366]))
        self.assertEqual(self.session.calls.count("frame"), 2)
        self.say("again")
        self.assertEqual(self.session.calls[-1], ("keys", [65366]))
        self.say("a little more")
        self.assertEqual(self.session.calls[-1], ("PointerAxisDiscrete", "ui", 0, 2))

    def test_scroll_is_an_exact_command(self):
        for text in ("Scroll down.", "Please scroll the page down", "Sky, page down",
                     "নিচে স্ক্রল করো।", "Scroll down one page, please"):
            self.assertEqual(voice.scroll_command(text), "scroll down")
        for text in ("Never scroll down", "scroll down and click", "scroll down twice",
                     "scroll up in another window", "I said page up", "go down"):
            self.assertIsNone(voice.scroll_command(text))
        self.assertEqual(voice.scroll_command("Scroll this page up."), "scroll up")

    def test_stopped_or_paused_rejects_input(self):
        self.run_voice.handle("sky pause", .1)
        self.say("sky scroll down", "sky resume")
        self.assertTrue(self.session.paused.is_set())
        self.session.arm()
        self.run_voice.handle("stop sharing", .1)
        self.say("sky switch window")
        self.assertTrue(self.session.closed.is_set())
        self.assertEqual(self.session.calls, ["resume"])

    @patch.object(voice, "open_url")
    def test_web_confirmation_once(self, launch):
        self.say("sky search youtube", "stars & moon")
        launch.assert_not_called()
        self.assertEqual(self.events[-1], ("preview", "stars & moon"))
        self.say("sky confirm", "sky confirm")
        launch.assert_called_once_with("https://www.youtube.com/results?search_query=stars+%26+moon")

    @patch.object(voice, "open_url")
    def test_cancel_and_expiry(self, launch):
        self.say("sky search", "private phrase", "sky cancel", "sky confirm")
        self.say("sky search", "another phrase")
        self.run_voice.request.expires = time.monotonic() - 1
        self.say("sky confirm")
        launch.assert_not_called()

    @patch.object(voice, "open_app")
    def test_ai_request_is_only_a_draft(self, launch):
        self.say("sky ask codex", "sky open brave")
        launch.assert_not_called()
        self.assertEqual(self.run_voice.review, "sky open brave")
        self.assertTrue(self.session.closed.is_set())

    @patch.object(voice, "listen")
    @patch.object(voice, "Decoder")
    @patch.object(voice, "check_device", return_value=1)
    def test_denial_never_starts_microphone(self, _, decoder, listen):
        self.session.start = Mock(side_effect=PermissionError("Declined"))
        self.run_voice.run()
        listen.assert_not_called()
        self.assertEqual(self.session.calls, ["released"])
        self.assertEqual(self.events[-1], ("off", "Declined"))

    @patch.object(voice, "Decoder")
    @patch.object(voice, "check_device", return_value=1)
    def test_stream_stop_releases_both(self, _, decoder):
        def source(device, cancelled):
            self.session.calls.append("mic")
            try:
                yield bytes(3200)
                yield bytes(3200)
            finally:
                self.session.calls.append("mic closed")
        decoder.return_value.feed.side_effect = [("sky scroll up", 1), ("sky stop", 1)]
        with patch.object(voice, "listen", source):
            self.run_voice.run()
        self.assertEqual(self.session.calls, ["approved", "armed", "mic", "frame", "check",
                                               ("keys", [65365]),
                                               "mic closed", "released"])

    @patch.object(voice, "Decoder")
    @patch.object(voice, "check_device", return_value=1)
    def test_takeover_discards_buffer(self, _, decoder):
        def source(device, cancelled):
            if "resume" not in self.session.calls:
                self.session.paused.set()
            yield bytes(3200)
        def event(kind, value):
            if kind == "paused":
                self.run_voice.resume.set()
        self.run_voice.emit = event
        decoder.return_value.feed.return_value = ("stop", 1)
        with patch.object(voice, "listen", source):
            self.run_voice.run()
        self.assertEqual(self.session.calls, ["approved", "armed", "resume", "released"])
        decoder.return_value.feed.assert_called_once()

    @patch.object(voice, "Decoder")
    @patch.object(voice, "check_device", return_value=1)
    def test_disconnected(self, _, decoder):
        with patch.object(voice, "listen", side_effect=RuntimeError("Mic lost")):
            self.run_voice.run()
        self.assertEqual(self.session.calls[-1], "released")
        self.assertEqual(self.events[-1], ("off", "Mic lost"))

    @patch.object(voice, "pulse")
    def test_monitors_excluded_and_mute_respected(self, pulse):
        pulse.return_value = json.dumps([
            dict(name="out.monitor", properties={}),
            dict(name="speaker", properties={"device.class": "monitor"}),
            dict(name="mic", index=5, properties={}, mute=True)])
        self.assertEqual(list(voice.microphones()), ["mic"])
        for device in ("out.monitor", "speaker", "mic"):
            with self.assertRaises(RuntimeError):
                voice.check_device(device)

    @patch.object(voice, "pulse")
    def test_recording_must_match_selected_input(self, pulse):
        pulse.return_value = json.dumps([{"properties": {"application.process.id": "91"}, "source": 60}])
        voice.verify_route(91, 60)
        with self.assertRaises(RuntimeError):
            voice.verify_route(91, 1403)
        with self.assertRaises(RuntimeError):
            voice.verify_route(22, 60)

    def test_punctuated_commands(self):
        self.assertEqual(command("Sky, open the calculator."), "open calculator")
        self.assertEqual(command("OpenSky, scroll up!"), "scroll up")
        self.assertIsNone(command("Sky, open files and settings."))

    def test_decoder_initializes_without_audio_permissions(self):
        decoder = voice.Decoder()
        for word in set(" ".join(voice.GRAMMAR).split()):
            self.assertGreaterEqual(decoder.model.vosk_model_find_word(word), 0, word)
        for mode in (True, False):
            decoder.reset(mode)
            for _ in range(15):
                self.assertFalse(decoder.feed(bytes(3200)))


if __name__ == "__main__":
    unittest.main()
