"""Offline protocol, recording and review tests for online voice. No API or mic."""
import asyncio
import base64
import io
import json
from pathlib import Path
import sys
import threading
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import online_voice as online
import continuous
from conversation import Conversation


class Transport(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Exercise the online route whatever on-device models this machine has.
        route = patch.object(online.speech_models, "effective", side_effect=lambda selected: selected)
        route.start()
        self.addCleanup(route.stop)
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

    async def test_warm_connection_with_separate_threads(self):
        self.proc.returncode = None
        self.proc.communicate = AsyncMock()
        messages = [{"id": 1, "result": {}}, {"id": 2, "result": {"data": self.models}}]
        for name, offset in (("one", 0), ("two", 4)):
            messages.extend([
                {"id": 3+offset, "result": {"thread": {"id": name}}},
                {"id": 4+offset, "result": {"turn": {"id": name}}},
                {"method": "turn/completed", "params": {"threadId": name, "turn": {
                    "id": name, "status": "completed",
                    "items": [{"type": "agentMessage", "text": json.dumps({"transcript": name, "text": name})}]}}}])
        self.proc.stdout.readline = AsyncMock(side_effect=[json.dumps(x).encode() for x in messages])
        session = online.SpeechConnection()
        with patch("online_voice.shutil.which", return_value="codex"), \
             patch("asyncio.create_subprocess_exec", return_value=self.proc) as spawn:
            try:
                await online.transcribe(None, online.TRANSLATE, self.stop, connection=session)
                spawn.assert_not_awaited()
                self.assertEqual(self.proc.stdin.write.call_count, 0)
                self.assertEqual(session.count, 0)
                for name in ("one", "two"):
                    text = await online.transcribe(b"ab"*1600, online.TRANSLATE, self.stop,
                                                   commands=True, connection=session)
                    self.assertEqual(text, name)
                spawn.assert_awaited_once()
                requests = [json.loads(c.args[0]) for c in self.proc.stdin.write.call_args_list]
                self.assertEqual([r["params"]["threadId"] for r in requests
                                  if r["method"] == "turn/start"], ["one", "two"])
            finally:
                await session.close()
            self.proc.terminate.assert_called_once()

    async def test_silent_or_missing_audio_never_starts_process(self):
        with patch("asyncio.create_subprocess_exec") as spawn:
            for pcm in (None, b"", bytes(32000)):
                self.assertEqual(await online.transcribe(pcm, online.TRANSLATE, self.stop), "")
            spawn.assert_not_awaited()

    async def test_actual_model_original_and_translation(self):
        reported, uploaded = Mock(), Mock()
        session = online.SpeechConnection(reported, uploaded)
        self.replies(self.models, {"method": "turn/completed", "params": {"threadId": "test",
            "turn": {"id": "one", "status": "completed", "items": [{"type": "agentMessage",
                    "text": json.dumps({"transcript": "নিচে স্ক্রল করো", "text": "Scroll down."})}]}}})
        messages = list(self.proc.stdout.readline.side_effect)
        messages[2] = json.dumps({"id": 3, "result": {"thread": {"id": "test"},
                                                        "model": "active-voice"}}).encode()
        self.proc.stdout.readline = AsyncMock(side_effect=messages)
        result = await online.exchange(self.proc, b"ab"*1600, online.TRANSLATE, self.stop,
                                       commands=True, session=session)
        self.assertEqual(result, "Scroll down.")
        self.assertEqual(session.transcript, "নিচে স্ক্রল করো")
        reported.assert_called_once_with("active-voice")
        uploaded.assert_called_once_with()

    async def test_no_model_no_upload(self):
        self.replies(self.models[:1], {})
        with self.assertRaisesRegex(RuntimeError, "No online audio model"):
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
            result = await online.transcribe(b"ab"*200, online.TRANSCRIBE, self.stop)
        self.assertEqual(result, "")
        self.proc.terminate.assert_called_once()

    def test_bad_outputs(self):
        for raw in ('not JSON', '{}', '{"text":""}', '{"text":null}', json.dumps({"text": "x"*501})):
            with self.assertRaises(RuntimeError):
                online.result_text(raw)
        self.assertEqual(online.result_text('{"text":"ব্রেভ খুলে দাও"}'), "ব্রেভ খুলে দাও")


class LocalDetection(unittest.TestCase):
    def test_gate_filters_silence_and_scattered_peaks(self):
        gate = online.SpeechGate()
        for _ in range(30):
            self.assertFalse(gate.feed(bytes(1024)))
        for frame in [b"ab"*512, bytes(1024), bytes(1024)]*30:
            self.assertFalse(gate.feed(frame))
        gate.reset()
        for _ in range(2):
            self.assertFalse(gate.feed(b"ab"*512))
        self.assertTrue(gate.feed(b"ab"*512))
        self.assertTrue(gate.feed(bytes(1024)))
        self.assertEqual(gate.quiet, 1)

    def test_hold_to_talk_keeps_recording_through_pauses(self):
        speech, quiet = b"ab" * 512, bytes(1024)
        clip = [speech] * 6 + [quiet] * 40 + [speech] * 6 + [quiet] * 40  # a pause longer than 640 ms

        def run(hold):
            voice = online.OnlineVoice(0, online.TRANSLATE, lambda *a: None, lambda: True)
            voice.hold = hold
            blocks = iter(clip)

            def stream(device, done):
                for block in blocks:
                    if done():
                        return
                    yield block
                voice.finish.set()  # the user let go of the shortcut
            with patch.object(online, "listen", stream):
                return len(voice.capture())
        self.assertLess(run(False), run(True))  # without hold the first pause ends the clip

    def test_quiet_followup_over_steady_noise(self):
        gate = online.SpeechGate()
        fan = bytes([35, 0])*512
        for _ in range(40):
            gate.feed(fan)
        self.assertGreaterEqual(gate.quiet, continuous.END_FRAMES)
        gate.reset()
        for _ in range(20):
            self.assertFalse(gate.feed(fan))
        for level in (105, 150, 120, 95):
            gate.feed(bytes([level, 0])*512)
        self.assertTrue(gate.active)
        for _ in range(continuous.END_FRAMES):
            gate.feed(fan)
        self.assertGreaterEqual(gate.quiet, continuous.END_FRAMES)

    def test_real_detector_silence_and_noise_no_traffic(self):
        import random
        rng = random.Random(32)
        received = []
        run = continuous.ContinuousVoice("mic", online.TRANSLATE,
                                         lambda k,v: received.append(k), lambda: True)
        def stream(*_):
            for i in range(1900):
                # One simulated minute of digital silence, clicks and low white noise.
                if i % 128 == 0:
                    yield b"\xff\x7f"*4 + bytes(1016)
                elif i % 8 == 1:
                    yield rng.randbytes(1024)
                else:
                    yield bytes(1024)
            run.finish.set()
            yield bytes(1024)
            run.stop.wait(.2)
        with patch.object(continuous, "check_device", return_value=1), \
             patch.object(continuous, "listen", stream), \
             patch.object(continuous, "transcribe") as send, \
             patch.object(online.SpeechConnection, "connect") as connect:
            run.run()
            send.assert_not_called()
            connect.assert_not_called()
        self.assertIn("level", received)
        self.assertNotIn("sending", received)
        self.assertNotIn("instruction", received)
        self.assertEqual(received[-1], "ended")

    def test_offline_model_selection_matches_planner(self):
        import model_info, background
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(model_info.local_models(root), ("", ""))
            (root/"config.toml").write_text('model = "chosen"\n')
            (root/"models_cache.json").write_text(json.dumps({"models": [
                {"visibility":"list","slug":"speech","input_modalities":["audio"]},
                {"visibility":"list","slug":"chosen","input_modalities":["text","image"]}]}))
            self.assertEqual(model_info.local_models(root), ("speech", "chosen"))
            with patch.object(background, "DRIVE_MODEL", "chosen"), \
                 patch.object(background, "selected_model", lambda _kind, default="": default), \
                 patch("background.shutil.which", return_value="codex"):
                self.assertIn('model="chosen"', background.command(root))
            (root/"models_cache.json").write_text("{")
            self.assertEqual(model_info.local_models(root), ("", ""))


class Dispatch(unittest.TestCase):
    def route(self, phrase, drive=True, cancelled=False):
        from voice_window import Panel
        panel = Mock(devices=["mic"], closing=False, online_request=None, dictation=None)
        panel.mode.get_selected.return_value = 0 if drive else 1
        panel.mic.get_selected.return_value = 0
        panel.task.get_visible.return_value = False
        def record(run):
            run.text = phrase
            if cancelled:
                run.stop.set()
            return phrase
        with patch("voice_window.Session"), patch("voice_window.subscribe_stop"), \
             patch("voice_window.GLib.idle_add", side_effect=lambda fn, *args: fn(*args)), \
             patch("voice_window.threading.Thread") as thread, \
             patch.object(online.OnlineVoice, "record", record), \
             patch.object(online.OnlineVoice, "confirm", return_value=False) as confirm:
            Panel.start_online(panel, online.TRANSLATE)
            thread.call_args.kwargs["target"]()
            if drive and not cancelled and online.scroll_command(phrase):
                panel.start_job.assert_called_once()
            else:
                panel.start_job.assert_not_called()
            return panel, confirm

    def test_scroll_needs_desktop_but_no_voice_confirmation(self):
        panel, confirm = self.route("Scroll down.")
        confirm.assert_not_called()
        panel.start_job.assert_called_once()
        self.assertEqual(panel.start_job.call_args.args, ("Scroll down.",))
        for options in (dict(drive=False), dict(cancelled=True)):
            panel, confirm = self.route("Scroll down.", **options)
            panel.start_job.assert_not_called()
            confirm.assert_not_called()
        panel, confirm = self.route("Scroll down and click the first item")
        confirm.assert_called_once()
        panel.start_job.assert_not_called()

    def test_direct_translated_launch(self):
        phrase = "Open YouTube in Brave."
        panel, confirm = self.route(phrase)
        confirm.assert_not_called()
        panel.launch_direct.assert_called_once()
        target, text = panel.launch_direct.call_args.args
        self.assertEqual((target.name, target.browser, text), ("youtube", "brave", phrase))

    def test_extra_steps_still_require_review(self):
        panel, confirm = self.route("Open YouTube in Brave and post a comment")
        confirm.assert_called_once()
        panel.launch_direct.assert_not_called()

    def test_guide_and_cancel_never_launch(self):
        for options in (dict(drive=False), dict(cancelled=True)):
            panel, confirm = self.route("Open Brave", **options)
            panel.launch_direct.assert_not_called()
            confirm.assert_not_called()


class HandsFree(unittest.TestCase):
    def setUp(self):
        from voice_window import Panel
        self.run = continuous.ContinuousVoice("mic", online.TRANSLATE, Mock(), lambda: True)
        self.run.source = 7
        self.panel = Mock(online_request=self.run, job=None, requesting=None, closing=False,
                          memory=Conversation(), recent=[], queued_instruction=None)
        self.panel.memory.continuous = True
        self.panel.interrupt_voice = lambda *args: Panel.interrupt_voice(self.panel, *args)
        self.panel.last_progress = Panel.last_progress
        self.panel.dispatch_next = lambda run: Panel.dispatch_next(self.panel, run)
        self.panel.live_event = lambda text: Panel.live_event(
            self.panel, self.run, "instruction", (time.monotonic(), text))
        device = patch.object(continuous, "check_device", return_value=7)
        self.device = device.start()
        self.addCleanup(device.stop)

    def test_resume_after_planner_timeout(self):
        self.run.stalled_task = ("Find the document", ["Checking screen"], time.monotonic())
        self.panel.live_event("Resume task.")
        self.panel.start_job.assert_called_once_with("Find the document", ["Checking screen"])
        self.assertIsNone(self.run.stalled_task)

    def test_noise_and_small_talk_keep_the_paused_task(self):
        self.run.stalled_task = ("Find the document", ["Checking screen"], time.monotonic())
        for heard in ("All right.", "Go to www.beadaholique.com to purchase beading supplies and to get started", "Okay."):
            self.panel.live_event(heard)
        self.panel.start_job.assert_not_called()
        self.panel.live_event("Go ahead.")
        self.panel.start_job.assert_called_once_with("Find the document", ["Checking screen"])

    def test_go_ahead_without_a_paused_task_is_an_answer(self):
        self.panel.live_event("Go ahead.")
        self.panel.start_job.assert_called_once_with("Go ahead.")

    def test_cancel_and_expiry_discard_timeout(self):
        self.run.stalled_task = ("Find it", ["Checking screen"], time.monotonic())
        self.panel.live_event("Cancel task.")
        self.panel.live_event("Resume task.")
        self.run.stalled_task = ("Find it", ["Checking screen"], time.monotonic()-301)
        self.panel.live_event("Resume task.")
        self.panel.start_job.assert_not_called()

    @patch("voice.open_app")
    def test_launch_context_follow_up_and_clear(self, launch):
        self.panel.live_event("Open YouTube in Brave.")
        self.panel.live_event("Actually, open Facebook.")
        launch.assert_called_with("brave", "https://www.facebook.com/")
        self.panel.live_event("Show me the newest one there.")
        self.panel.start_job.assert_called_once_with("Show me the newest one there.")
        self.assertIn("Facebook", self.panel.memory.hint(("drive",)))
        self.panel.live_event("Clear memory.")
        self.assertFalse(self.panel.memory.hint(("drive",)))
        self.assertEqual(self.run.browser, "")

    def test_redirect_preserves_partial_context_but_only_executes_new_task(self):
        from background import Job
        from voice_window import Panel
        job = self.panel.job = Job("Find meeting", Mock())
        job.steps.append("Looking in calendar")
        job.scope = ("drive",)
        self.panel.live_event("Open files")
        self.panel.live_event("Actually, summarize that instead.")
        self.assertTrue(job.cancel.is_set())
        self.assertIn("superseded", self.panel.memory.hint(("drive",)))
        self.assertIn("Looking in calendar", self.panel.memory.hint(("drive",)))
        Panel.job_event(self.panel, job, "finished", "stale success")
        self.panel.start_job.assert_called_once_with("summarize that instead.")
        self.assertNotIn("stale success", self.panel.memory.hint(("drive",)))

    @patch("voice.open_app")
    def test_redirect_while_connecting(self, launch):
        from voice_window import Panel
        session = self.panel.requesting = Mock()
        self.panel.live_event("Instead open calculator")
        session.closed.set.assert_called_once()
        Panel.access_ready(self.panel, session, ("Old task",), "Cancelled")
        launch.assert_called_once_with("calculator")
        self.panel.start_job.assert_not_called()

    @patch("voice.open_app")
    def test_negated_redirect_and_late_audio(self, launch):
        from voice_window import Panel
        stamp = time.monotonic()
        self.panel.live_event("Actually, don't open calculator.")
        Panel.live_event(self.panel, self.run, "instruction", (stamp, "Open calculator"))
        self.panel.live_event("Actually, stop listening.")
        self.assertTrue(self.run.stop.is_set())
        launch.assert_not_called()
        self.panel.start_job.assert_not_called()

    def test_interrupt_skips_network_and_waiting_clips(self):
        entered, aborted = threading.Event(), threading.Event()
        async def wait(pcm, mode, stop, **kwargs):
            entered.set()
            while not stop.is_set():
                await asyncio.sleep(.01)
            aborted.set()
            return "open calculator"
        self.run.clips.put((time.monotonic(), b"one"))
        self.run.clips.put((time.monotonic(), b"two"))
        with patch.object(continuous, "transcribe", side_effect=wait) as send:
            thread = threading.Thread(target=self.run.consume)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.run.interrupt(time.monotonic())
                self.assertTrue(aborted.wait(1))
                self.assertFalse(self.run.stop.is_set())
                self.assertTrue(self.run.clips.empty())
            finally:
                self.run.stop.set()
                thread.join(2)
            self.assertFalse(thread.is_alive())
            send.assert_awaited_once()
            self.assertNotIn("instruction", [e.args[0] for e in self.run.emit.call_args_list])

    def test_auto_start_once_when_enabled(self):
        from voice_window import Panel
        panel = Mock(closing=False, devices=["mic"])
        panel.mode.get_selected.return_value = 0
        panel.automic.get_active.return_value = False
        Panel.listen_on_open(panel)
        panel.start_online.assert_not_called()
        panel.automic.get_active.return_value = True
        Panel.listen_on_open(panel)
        panel.start_online.assert_called_once_with(online.TRANSLATE, hands_free=True)

    def test_topbar_progress_is_readable_and_private(self):
        import topbar
        task = "Find private invoice"
        title, detail = topbar.describe(topbar.step("Checking the screen"), live=True, waiting=2,
                                       activity=topbar.goal(task), elapsed=8, number=3)
        for part in ("Finding", "Checking screen", "0:08", "Mic on", "2 waiting"):
            self.assertIn(part, title)
        self.assertIn("Step 3", detail)
        self.assertNotIn("invoice", title+detail)

    def test_while_busy_transcript_queues_then_uses_latest_context(self):
        from background import Job
        from voice_window import Panel
        panel, run = self.panel, self.run
        job = panel.job = Job("Find the report", Mock())
        job.scope = ("drive",)
        job.set_plan(["Look in Documents", "Verify filename"])
        job.progress("Checking the screen")
        run.ready = True
        stamp = time.monotonic()
        Panel.live_event(panel, run, "hearing", True)
        Panel.live_event(panel, run, "hearing", False)
        Panel.live_event(panel, run, "sending", online.TRANSLATE)
        Panel.live_event(panel, run, "uploaded", None)
        Panel.live_event(panel, run, "transcript", (stamp, "এটা খোলো", "Open it."))
        Panel.live_event(panel, run, "instruction", (stamp, "Open it."))
        Panel.live_event(panel, run, "processed", None)
        self.assertEqual(run.clips_sent, 1)
        self.assertEqual(run.transcript, "এটা খোলো")
        self.assertFalse(run.processing)
        self.assertFalse(job.cancel.is_set())
        panel.start_job.assert_not_called()
        Panel.job_event(panel, job, "finished", "Found report.pdf")
        panel.start_job.assert_called_once_with("Open it.")
        hint = panel.memory.hint(("drive",))
        for word in ("report.pdf", "Verify filename", "Checking the screen"):
            self.assertIn(word, hint)
        self.assertNotIn("এটা খোলো", hint)
        self.panel.live_event("clear memory")
        self.assertFalse(panel.memory.hint(("drive",)))
        self.assertFalse(run.transcript)

    def test_model_question_needs_no_desktop_or_second_ai_task(self):
        self.panel.audio_model = "audio-test"
        self.panel.planner_name.return_value = "planner-test"
        self.panel.live_event("Which AI model are you using?")
        self.panel.start_job.assert_not_called()
        info = self.panel.live_view.call_args.args[1]
        self.assertIn("audio-test", info)
        self.assertIn("planner-test", info)

    def test_context_outlasts_idle_period(self):
        with patch("conversation.time.monotonic", return_value=10):
            for i in range(14):
                self.panel.memory.remember(("drive",), str(i), "result")
        with patch("conversation.time.monotonic", return_value=9000):
            self.assertEqual(len(json.loads(self.panel.memory.hint(("drive",)).splitlines()[2])),12)
            self.panel.memory.enable(False)
            self.assertFalse(self.panel.memory.hint(("drive",)))

    @patch("voice.open_app")
    def test_queue_and_cancel(self, launch):
        self.panel.job = Mock()
        self.panel.live_event("Open calculator")
        self.panel.live_event("Scroll down.")
        launch.assert_not_called()
        self.assertEqual(len(self.run.pending), 2)
        self.panel.live_event("cancel")
        self.panel.job.cancel.set.assert_called_once()
        self.assertFalse(self.run.pending)
        self.assertFalse(self.run.stop.is_set())
        self.panel.job = None
        self.panel.live_event("Open calculator")
        launch.assert_called_once_with("calculator")

    @patch("voice.open_app")
    def test_queued_commands_run_in_order(self, launch):
        self.panel.job = Mock()
        self.panel.live_event("Open calculator")
        self.panel.live_event("Scroll down.")
        self.panel.job = None
        self.panel.dispatch_next(self.run)
        launch.assert_called_once_with("calculator")
        self.panel.start_job.assert_called_once_with("Scroll down.")
        self.assertFalse(self.run.pending)

    def test_ignored_audio_does_not_run(self):
        for phrase in ("", "hello", "Thank you.", "Never open calculator.", "Don't delete a file"):
            self.panel.live_event(phrase)
        self.panel.start_job.assert_not_called()

    @patch("voice.open_app")
    def test_device_change_or_lock_blocks_action(self, launch):
        self.device.return_value = 9
        self.panel.live_event("Open Brave")
        self.device.return_value = 7
        self.run.unlocked = lambda: False
        self.panel.live_event("Open Brave")
        launch.assert_not_called()

    @patch("voice.open_app")
    def test_stop_cannot_run_late_commands(self, launch):
        self.panel.live_event("stop listening")
        self.panel.live_event("open calculator")
        self.assertTrue(self.run.stop.is_set())
        launch.assert_not_called()

    def test_failed_transcription_is_not_replayed(self):
        self.run.clips.put((time.monotonic(), b"one"))
        self.run.clips.put((time.monotonic(), b"two"))
        with patch.object(continuous, "transcribe", side_effect=[RuntimeError("offline"),"Stop listening"]) as send:
            self.run.consume()
        self.assertEqual([call.args[:2] for call in send.await_args_list],
                         [(b"one", self.run.mode), (b"two", self.run.mode)])
        self.run.emit.assert_any_call("notice","offline")
        self.assertTrue(self.run.stop.is_set())

    def test_unfinished_sentences(self):
        for text in ("Open", "Go.", "Go to my", "Hey Sky, open the…", "please search for", "Click on"):
            self.assertEqual(continuous.unfinished(text), "bare", text)
        for text in ("Open Brave and", "Search YouTube for", "Copy this to the"):
            self.assertEqual(continuous.unfinished(text), "cut", text)
        for text in ("Open Brave", "Scroll down", "Stop", "Play", "Press enter", "Turn the wifi on", "Type the letter a",
                     "Zoom in", "Go back", "Click the search box", "continue", "Sign in", "Create a folder"):
            self.assertEqual(continuous.unfinished(text), "", text)

    def heard(self, clips, answers, hold=.3):
        """What the panel is told for these clips. A number is a pause."""
        def speak():
            for clip in clips:
                if isinstance(clip, bytes):
                    self.run.clips.put((time.monotonic(), clip))
                elif callable(clip):
                    clip()
                else:
                    time.sleep(clip)
            time.sleep(.2)
            self.run.stop.set()
        async def answer(pcm, *_, **__):
            return answers[pcm]
        with patch.object(continuous, "transcribe", side_effect=answer), patch.object(continuous, "HOLD", hold):
            thread = threading.Thread(target=speak)
            thread.start()
            self.run.consume()
            thread.join()
        calls = [e.args for e in self.run.emit.call_args_list]
        return [v[1] for k, v in calls if k == "instruction"], [v for k, v in calls if k == "waiting"]

    def test_a_pause_in_a_sentence_does_not_split_it(self):
        told, _ = self.heard([b"open", .1, b"brave"], {b"open": "Open.", b"openbrave": "Open Brave."})
        self.assertEqual(told, ["Open Brave."])

    def test_a_sentence_nobody_finishes(self):
        told, shown = self.heard([b"open", .7], {b"open": "Open."})
        self.assertEqual(told, [])
        self.assertIn("I heard only “Open”", shown[-1])

    def test_a_longer_cut_sentence_is_still_carried_out(self):
        told, _ = self.heard([b"x", .7], {b"x": "Who is this message from"})
        self.assertEqual(told, ["Who is this message from"])

    def test_it_waits_while_someone_is_still_speaking(self):
        def start(): self.run.recording = True
        def end(): self.run.recording = False
        told, _ = self.heard([b"open", .1, start, .7, b"brave", end], {b"open": "Open", b"openbrave": "Open Brave"})
        self.assertEqual(told, ["Open Brave"])

    def test_cancel_after_an_unfinished_sentence(self):
        told, _ = self.heard([b"open", .1, b"no"], {b"open": "Open", b"openno": "Open. Cancel."})
        self.assertEqual(told, ["Cancel"])

    def test_uninterrupted_capture_during_transcription(self):
        started, release = threading.Event(), threading.Event()
        async def delayed(pcm, *args, **kwargs):
            started.set()
            release.wait(2)
            return "Stop listening."
        def stream(*_):
            for i in range(40):
                yield b"ab"*512 if i < 10 else bytes(1024)
            if started.wait(2):
                release.set()
            self.run.stop.wait(2)
        with patch.object(continuous, "transcribe", side_effect=delayed), \
             patch.object(continuous, "listen", stream):
            self.run.run()
        self.assertTrue(release.is_set())
        self.assertTrue(self.run.stop.is_set())
        self.assertEqual(self.run.emit.call_args.args[0], "ended")

    def test_idle_capture_has_no_timeout(self):
        def stream(device, stopped):
            for stamp in (0, 301, 1801, 9000):
                with patch.object(continuous.time, "monotonic", return_value=stamp):
                    self.assertFalse(stopped())
                    yield bytes(1024)
            self.run.stop.set()
        with patch.object(continuous, "listen", stream):
            self.run.capture()
        self.assertTrue(self.run.clips.empty())
        self.assertEqual(self.run.emit.call_count, 4)

    def test_job_success_and_failure_leave_microphone_running(self):
        from background import Job
        from voice_window import Panel
        for outcome in ("finished", "failed"):
            job = self.panel.job = Job("Summarize this", Mock())
            job.scope = ("drive",)
            Panel.job_event(self.panel, job, outcome, "test result")
            self.assertIsNone(self.panel.job)
            self.assertFalse(self.run.stop.is_set())
            self.assertIs(self.panel.online_request, self.run)
        self.assertIn("test result", self.panel.memory.hint(("drive",)))

    def test_takeover_discards_queue_without_replaying(self):
        from background import Job
        from voice_window import Panel
        job = self.panel.job = Job("Find a PDF", Mock())
        job.scope = ("drive",)
        self.run.pending.append((time.monotonic(),"Scroll down"))
        Panel.job_event(self.panel, job, "paused", "Takeover")
        self.assertFalse(self.run.stop.is_set())
        self.assertFalse(self.run.pending)
        self.panel.start_job.assert_not_called()
        self.assertGreater(self.run.discard_before, 0)

    def test_continue_after_a_takeover_or_failure_carries_on(self):
        from background import Job
        from voice_window import Panel
        for outcome in ("paused", "failed"):
            self.panel.start_job.reset_mock()
            job = self.panel.job = Job("Find a PDF", Mock())
            job.scope, job.steps = ("drive",), ["Opened Files"]
            Panel.job_event(self.panel, job, outcome, "x")
            self.run.pending.append((time.monotonic(), "Continue your work."))
            Panel.dispatch_next(self.panel, self.run)
            self.panel.start_job.assert_called_once_with("Find a PDF", ["Opened Files"])

    def test_permission_denial_clears_queued_commands(self):
        from voice_window import Panel
        self.panel.requesting = Mock()
        self.run.pending.append((time.monotonic(), "Scroll down"))
        Panel.access_ready(self.panel, self.panel.requesting, ("Find PDF",), "Denied")
        self.assertFalse(self.run.pending)
        self.panel.start_job.assert_not_called()


class Review(unittest.TestCase):
    def setUp(self):
        self.run = online.OnlineVoice("mic", online.TRANSCRIBE, Mock(), lambda: True)
        self.run.source = 1
        self.run.text = "confirm"

    @patch("online_voice.check_device", return_value=1)
    @patch("online_voice.listen")
    @patch("online_voice.transcribe")
    def test_requires_separate_confirmation(self, send, listen, device):
        self.run.reviewed.set()
        for speech, expected in [("hello", False), ("", False), ("confirm", True), ("cancel", False)]:
            listen.return_value = (x for x in [b"ab"*512*6, bytes(1024*16)])
            send.return_value = speech
            self.assertEqual(self.run.confirm(), expected)
        self.assertEqual(send.await_count, 4)
        self.assertEqual(send.await_args.args[1], online.TRANSCRIBE)
        self.assertTrue(self.run.stop.is_set())

    @patch("online_voice.check_device", return_value=1)
    @patch("online_voice.transcribe")
    def test_cancel_before_upload(self, send, device):
        self.run.stop.set()
        self.run.capture = Mock(return_value=bytes(10))
        self.assertFalse(self.run.record())
        send.assert_not_called()

    @patch("online_voice.listen")
    def test_one_clip_closed_before_upload(self, listen):
        events = []
        def blocks():
            try:
                for i in range(60):
                    yield b"ab"*512 if i < 10 else bytes(1024)
            finally:
                events.append("closed")
        listen.return_value = blocks()
        self.assertEqual(len(self.run.capture()), 30*1024)
        self.assertEqual(events, ["closed"])


if __name__ == "__main__":
    unittest.main()
