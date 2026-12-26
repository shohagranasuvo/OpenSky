import time
import os
"""Voice model catalog, on-device routing, batched input and the screenshot-first prompt.
No microphone, real desktop, network or account is used."""
import io
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import access
import background
import online_voice
import server
import speech_models
from test_setup import Sandbox


def valid(value):
    from model_info import valid_id
    return valid_id(value) == value


class Catalog(unittest.TestCase):
    def test_every_local_model_is_listed_with_online_ones(self):
        rows = speech_models.catalog(["voice-online"])
        ids = [row[0] for row in rows]
        self.assertEqual(ids[:len(speech_models.LOCAL)], [m.id for m in speech_models.LOCAL])
        self.assertEqual(ids[-1], "voice-online")
        for model_id, title, _detail, ready in rows[:-1]:
            self.assertEqual(ready, speech_models.installed(speech_models.BY_ID[model_id]))
            self.assertEqual("download" in title, not ready)
        self.assertTrue(all(valid(i) for i in ids))

    def test_effective_choice(self):
        self.assertEqual(speech_models.effective("local-whisper-small"), "local-whisper-small")
        with patch("model_info.selected_model", return_value=""):  # not this user's own choices
            with patch("model_info.AUDIO_MODEL", "voice-online"):
                self.assertEqual(speech_models.effective(""), "")
            with patch("model_info.AUDIO_MODEL", ""), patch.object(speech_models, "best_installed", return_value="x"):
                self.assertEqual(speech_models.effective(""), "x")

    def test_failed_hash_installs_nothing(self):
        model = speech_models.LocalModel("local-test", "Test", "test.bin", "0" * 64, 4, True, "")
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(speech_models, "ROOT", Path(tmp)), \
                patch.dict(speech_models.BY_ID, {"local-test": model}), \
                patch.object(speech_models, "urlopen", return_value=io.BytesIO(b"evil")):
            with self.assertRaisesRegex(RuntimeError, "Integrity"):
                speech_models.install("local-test")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], [])

    def test_hallucinations_are_dropped(self):
        for text in ("Thank you.", "[Music]", "♪♪", "Thanks for watching!", "ধন্যবাদ"):
            self.assertTrue(speech_models.HALLUCINATION.match(text), text)
        self.assertFalse(speech_models.HALLUCINATION.match("Thank you, now open Files"))


class LocalRouting(unittest.IsolatedAsyncioTestCase):
    def fake(self, heard, language="en"):
        transcriber = Mock()
        transcriber.return_value.transcribe.return_value = (heard, language)
        return patch.object(speech_models, "LocalTranscriber", transcriber)

    async def test_local_commands_never_reach_codex(self):
        for phrase in ("Scroll down.", "Stop listening.", "Open YouTube in Brave.", "Find the newest PDF"):
            with self.fake(phrase), patch.object(online_voice, "transcribe_online",
                                                 side_effect=AssertionError("cloud call")):
                text = await online_voice.transcribe(b"\1\0" * 8000, online_voice.TRANSLATE, threading.Event(),
                                                     commands=True, selected_model="local-whisper-base")
            self.assertEqual(text, phrase.rstrip("."))

    async def test_chatter_and_bangla_use_text_cleanup_only(self):
        calls = []

        async def cleanup(pcm, mode, stop, **kwargs):
            calls.append((pcm, kwargs["heard"]))
            return "Open the calculator"

        for heard, language in (("I think the weather is nice", "en"), ("ক্যালকুলেটর খোলো", "bn")):
            with self.fake(heard, language), patch.object(online_voice, "transcribe_online", cleanup):
                await online_voice.transcribe(b"\1\0" * 8000, online_voice.TRANSLATE, threading.Event(),
                                              commands=True, selected_model="local-whisper-base")
        self.assertEqual([c[1] for c in calls], ["I think the weather is nice", "ক্যালকুলেটর খোলো"])
        self.assertTrue(all(pcm == b"" for pcm, _ in calls), "audio must never be uploaded")

    async def test_connection_choice_is_respected(self):
        connection = online_voice.SpeechConnection(selected_model="local-whisper-base")
        with self.fake("Open files"):
            text = await online_voice.transcribe(b"\1\0" * 8000, online_voice.TRANSLATE, threading.Event(),
                                                 commands=True, connection=connection)
        self.assertEqual(text, "Open files")
        self.assertEqual(connection.transcript, "Open files")


class Sequence(unittest.TestCase):
    def setUp(self):
        self.session = server.current = Sandbox()

    def tearDown(self):
        server.desktop_stop()

    def test_validated_before_any_input(self):
        self.session.screenshot()
        bad = [[], [{"action": "type", "text": "a"}] * 9, [{"action": "fly"}],
               [{"action": "click", "x": 1, "y": 2}, {"action": "click", "x": 3, "y": 4}],
               [{"action": "type", "text": "ok"}, {"action": "key", "key": "NoSuchKey"}]]
        for steps in bad:
            with self.assertRaises(ValueError):
                server.desktop_sequence(steps, show_result=False)
        self.assertEqual(self.session.events, [])

    def test_runs_in_order_and_records_plan(self):
        job = background.Job("type", Mock())
        self.session.active_job = job
        self.session.screenshot()
        server.desktop_sequence([{"action": "click", "x": 10, "y": 10}, {"action": "type", "text": "hi"},
                                 {"action": "key", "key": "Return"}], show_result=False, plan=["Focus", "Type"])
        names = [e[0] for e in self.session.events]
        self.assertEqual(names[:2], ["NotifyPointerMotionAbsolute"] * 2)
        self.assertIn("NotifyPointerButton", names)
        self.assertEqual(self.session.events[-1][0], "NotifyKeyboardKeysym")
        self.assertEqual(job.plan, ("Focus", "Type"))

class Control(unittest.TestCase):
    def setUp(self):
        import elements
        self.elements = elements
        self.session = server.current = Sandbox()
        self.button = Mock()
        self.button.get_role_name.return_value = "push button"
        self.button.get_name.return_value = "Send"
        elements.table.clear()
        elements.table["e1"] = (self.button, "push button", "Send")

    def tearDown(self):
        self.elements.table.clear()
        server.desktop_stop()

    def test_missing_accessibility_bus_never_aborts(self):
        self.elements._bus.update(checked=0.0)
        with patch.dict("os.environ", {"AT_SPI_BUS_ADDRESS": "unix:path=/nonexistent/opensky"}):
            self.assertEqual(self.elements.snapshot(), ("", []))
        self.elements._bus.update(checked=0.0)

    def test_name_must_match_latest_list(self):
        self.session.screenshot()
        with self.assertRaisesRegex(ValueError, "changed"):
            server.desktop_control("e1", "Save", show_result=False)
        with self.assertRaisesRegex(ValueError, "control steps|Control steps"):
            server.desktop_sequence([{"action": "control", "element": "e1", "name": "Save"}], show_result=False)

    def test_accessibility_error_keeps_session(self):
        from gi.repository import GLib
        self.session.screenshot()
        with patch.object(self.elements, "_press", side_effect=GLib.Error("atspi_error")):
            with self.assertRaisesRegex(ValueError, "observe before retrying"):
                server.desktop_control("e1", "Send", show_result=False)
        self.assertIs(server.current, self.session)
        self.assertFalse(self.session.closed.is_set())

    def test_paused_session_blocks_control(self):
        self.session.screenshot()
        self.session.paused.set()
        with patch.object(self.elements, "_press") as press:
            with self.assertRaises(Exception):
                server.desktop_control("e1", "Send", show_result=False)
            press.assert_not_called()

class FirstView(unittest.TestCase):
    def test_screenshot_attached_before_flags(self):
        session = Sandbox()
        try:
            job = background.Job("open files", Mock())
            job.desktop = session
            with tempfile.TemporaryDirectory() as tmp:
                image, note = job.first_view(Path(tmp))
                self.assertTrue(image.is_file())
                self.assertIn("pixels", note)
                self.assertIsNotNone(session.view, "the attached view must arm input")
                captured = {}

                class Proc:
                    pid = 0
                    returncode = 0

                    def __init__(self, args, **_):
                        captured["args"] = args
                        self.stdin, self.stdout = io.BytesIO(), io.BytesIO()

                    def poll(self):
                        return 0

                    def wait(self, timeout=None):
                        return 0

                with patch.object(background, "command", return_value=["codex", "exec", "--json", "-"]), \
                        patch.object(background.subprocess, "Popen", Proc):
                    job.desktop = session
                    job.execute(Path(tmp))
                args = captured["args"]
                self.assertEqual(args[:4], ["codex", "exec", "-i", str(Path(tmp) / "screen.jpg")])
                self.assertEqual(args[4], "--json")
                self.assertEqual(args[-1], "-")
        finally:
            session.close()



class TopBarPipe(unittest.TestCase):
    def test_closed_pipe_quits_quietly(self):
        import os, subprocess, sys
        read, write = os.pipe()
        os.close(read)
        code = ("import sys; sys.path.insert(0, %r); import topbar; q = []; "
                "ok = topbar.report('offline', lambda: q.append(1)); "
                "sys.stderr.write('%%s %%s' %% (ok, q))") % str(Path(__file__).resolve().parent)
        result = subprocess.run([sys.executable, "-I", "-c", code], stdout=write,
                                stderr=subprocess.PIPE, text=True, timeout=30)
        os.close(write)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("False [1]", result.stderr)


class HoldToTalk(unittest.TestCase):
    """The overlay's hold-to-talk shortcut: start on press, submit on release."""
    def panel(self, **busy):
        from unittest.mock import Mock
        import threading
        from online_voice import OnlineVoice
        from voice_window import Panel
        panel = Mock(online_request=None, current=None, dictation=None, requesting=False, job=None)
        panel.task.get_visible.return_value = False
        panel.language.get_selected.return_value = 0
        run = OnlineVoice(0, "translate", lambda *a: None, lambda: True)

        def start(mode, hands_free=False):
            self.assertFalse(hands_free)  # one clip, never the always-on listener
            panel.online_request = run
        panel.start_online.side_effect = start
        for name, value in busy.items():
            setattr(panel, name, value)
        return panel, run, Panel

    def test_press_then_release_submits_one_clip(self):
        panel, run, Panel = self.panel()
        self.assertTrue(Panel.overlay_talk(panel, "start")[0])
        self.assertTrue(run.hold)
        self.assertFalse(run.finish.is_set())
        self.assertTrue(Panel.overlay_talk(panel, "end")[0])
        self.assertTrue(run.finish.is_set() and run.submit.is_set())

    def test_never_starts_over_a_running_task_or_voice(self):
        from unittest.mock import Mock
        for busy in ({"job": Mock()}, {"dictation": Mock()}, {"current": Mock()}):
            panel, run, Panel = self.panel(**busy)
            ok, message = Panel.overlay_talk(panel, "start")
            self.assertFalse(ok, busy)
            panel.start_online.assert_not_called()

    def test_release_without_a_hold_does_nothing(self):
        panel, run, Panel = self.panel()
        self.assertFalse(Panel.overlay_talk(panel, "end")[0])


class OverlayMode(unittest.TestCase):
    """The overlay's Drive / Guide switch."""
    def test_switches_when_idle_and_refuses_mid_task(self):
        from unittest.mock import Mock
        from voice_window import Panel
        panel = Mock(job=None, online_request=None, current=None)
        self.assertTrue(Panel.overlay_mode(panel, "guide")[0])
        panel.mode.set_selected.assert_called_once_with(1)
        self.assertFalse(Panel.overlay_mode(panel, "demo")[0])
        panel = Mock(online_request=None, current=None)
        self.assertFalse(Panel.overlay_mode(panel, "drive")[0])
        panel.mode.set_selected.assert_not_called()

    def test_hub_publishes_the_mode(self):
        import activity
        hub = activity.Hub(None, lambda *a: (True, ""))
        hub.mode_changed("guide")
        self.assertEqual(hub.snapshot()["mode"], "guide")


class SpokenReplies(unittest.TestCase):
    def test_replies_become_plain_short_sentences(self):
        import speech_out
        self.assertEqual(speech_out.speakable("**Done.** See [the docs](https://x.y) or https://a.b/c"),
                         "Done. See the docs or a link")
        long = "This is one sentence. " * 40
        spoken = speech_out.speakable(long)
        self.assertLessEqual(len(spoken), speech_out.LIMIT)
        self.assertTrue(spoken.endswith("."))
        self.assertEqual(speech_out.speakable("```rm -rf /```"), "")

    def test_text_goes_on_stdin_never_as_an_argument(self):
        from unittest.mock import patch, MagicMock
        import speech_out
        proc = MagicMock()
        with patch("speech_out.available", return_value=True), \
                patch("speech_out.subprocess.run"), \
                patch("speech_out.subprocess.Popen", return_value=proc) as popen:
            self.assertTrue(speech_out.say("-w --pipe hello"))
            command = popen.call_args[0][0]
            self.assertNotIn("-w --pipe hello", command)
            self.assertIn("-e", command)
            proc.stdin.write.assert_called_once_with(b"-w --pipe hello")
            speech_out.say("কাজ শেষ")
            self.assertEqual(popen.call_args[0][0][-2:], ["-l", "bn"])

    def test_off_by_default_and_validated(self):
        import os, tempfile
        from unittest.mock import patch
        import fastdrive
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"XDG_STATE_HOME": home}):
            self.assertFalse(fastdrive.settings()["speak"])
            self.assertFalse(fastdrive.settings()["onboarded"])
            fastdrive.save_settings(speak=True)
            fastdrive.save_settings(engine="classic")  # other saves keep it
            self.assertTrue(fastdrive.settings()["speak"])
            with self.assertRaises(ValueError):
                fastdrive.save_settings(speak="yes")
            with self.assertRaises(ValueError):
                fastdrive.save_settings(owner_token="x")


class SettingsPages(unittest.TestCase):
    def test_tested_models_come_from_freefall_picks(self):
        import fastdrive
        choices = fastdrive.model_choices()
        self.assertEqual(choices[0]["spec"], "")  # the ChatGPT plan stays the default
        for choice in choices[1:]:
            self.assertRegex(choice["spec"], fastdrive.SPEC.pattern)
            self.assertIn(choice["key"], fastdrive.KEYS.values())

    def test_brain_status_never_shows_secrets(self):
        import fastdrive
        brain = fastdrive.Brain("/nonexistent")
        brain.token = "secret-token"
        status = brain.status()
        self.assertFalse(status["installed"] or status["running"])
        self.assertNotIn("secret-token", repr(status))

    def test_shortcuts_need_a_modifier(self):
        import settings_window as sw
        self.assertIsNone(sw.shortcut_problem("<Super><Alt>space"))
        self.assertIsNotNone(sw.shortcut_problem("space"))
        self.assertIsNotNone(sw.shortcut_problem("<Shift>a"))
        self.assertIsNotNone(sw.shortcut_problem("nonsense<"))

    def test_shortcuts_edit_the_overlay_schema(self):
        import settings_window as sw
        settings = sw.overlay_settings()
        self.assertIsNotNone(settings)  # the copy in this folder is always there
        self.assertEqual(settings.get_strv("hold-to-talk"), ["<Super><Alt>space"])

    def test_codex_status_without_codex(self):
        from unittest.mock import patch
        import settings_window as sw
        with patch("settings_window.fastdrive.codex_binary", return_value=""):
            self.assertFalse(sw.codex_status()[0])


class ChatGPTSignIn(unittest.TestCase):
    """`codex login` signs out first and cancels an earlier one: three clicks lost the account."""
    def run_clicks(self, clicks, signed_in=False):
        import tempfile, time
        from pathlib import Path
        from unittest.mock import patch
        import settings_window as sw
        with tempfile.TemporaryDirectory() as folder:
            fake, log = Path(folder) / "codex", Path(folder) / "log"
            done = Path(folder) / "signed-in"
            if signed_in:
                done.touch()
            fake.write_text(f"""#!/bin/sh
if [ "$2" = status ]; then [ -e {done} ] && exit 0; echo "Not logged in"; exit 1; fi
echo login >> {log}; rm -f {done}; sleep .5; touch {done}
""")
            fake.chmod(0o755)
            states = []
            with patch.object(sw.fastdrive, "codex_binary", return_value=str(fake)), \
                    patch.object(sw.fastdrive.BRAIN, "close"), \
                    patch.object(sw, "later", lambda function, *args: function(*args)), \
                    patch.object(sw.SignIn, "listeners", [lambda state, words: states.append(state)]), \
                    patch.object(sw.SignIn, "process", None):
                for _ in range(clicks):
                    sw.SignIn.start()
                    time.sleep(.01)          # faster than any person
                deadline = time.monotonic() + 5
                while (not states or states[-1] != "in") and time.monotonic() < deadline:
                    time.sleep(.05)
            return states, log.read_text().split() if log.exists() else [], done.exists()

    def test_repeated_clicks_start_one_sign_in(self):
        states, logins, signed_in = self.run_clicks(3)
        self.assertEqual(logins, ["login"])
        self.assertTrue(signed_in)
        self.assertEqual(states[-1], "in")

    def test_already_signed_in_is_never_signed_out(self):
        states, logins, signed_in = self.run_clicks(2, signed_in=True)
        self.assertEqual(logins, [])
        self.assertTrue(signed_in)


class OverlayVersions(unittest.TestCase):
    def test_an_older_installed_overlay_never_crashes_settings(self):
        """GLib aborts the app when a key is missing from the schema, so an old one is skipped."""
        import shutil, subprocess, tempfile
        from pathlib import Path
        from unittest.mock import patch
        import settings_window as sw
        ours = Path(sw.__file__).with_name("overlay") / "gnome" / sw.EXTENSION
        with tempfile.TemporaryDirectory() as data, patch.object(sw.GLib, "get_user_data_dir", return_value=data), \
                patch.object(sw.shutil, "which", return_value="/usr/bin/gnome-shell"):
            self.assertEqual(sw.overlay_state(), "missing")
            shutil.copytree(ours, sw.overlay_folder())
            self.assertEqual(sw.overlay_state(), "current")
            schema = next((sw.overlay_folder() / "schemas").glob("*.xml"))
            schema.write_text(schema.read_text().replace("hold-to-talk", "old-name"))
            subprocess.run(["glib-compile-schemas", str(schema.parent)], check=True)
            (sw.overlay_folder() / "extension.js").write_text("// older")
            self.assertEqual(sw.overlay_state(), "old")
            self.assertEqual(sw.overlay_settings().get_strv("hold-to-talk"), ["<Super><Alt>space"])


class MicrophoneChoice(unittest.TestCase):
    """The microphone picker on the main screen: saved, restored, used everywhere."""
    def test_choice_is_saved_and_restored_after_restart(self):
        import os, tempfile
        from unittest.mock import Mock, patch
        from voice_window import Panel
        inputs = {"alsa.digital": {"description": "Digital Microphone", "mute": False},
                  "bluez.headset": {"description": "Headset", "mute": False}}
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"XDG_STATE_HOME": home}), \
                patch("voice_window.microphones", return_value=inputs), \
                patch("voice_window.pulse", return_value="alsa.digital"):
            panel = Mock(devices=list(inputs), online_request=None, current=None, dictation=None,
                         refreshing_mics=False)
            panel.mic.get_selected.return_value = 1
            Panel.choose_mic(panel)                       # the user picks the headset
            fresh = Mock(devices=[], refreshing_mics=False)
            fresh.mic.get_selected.return_value = 0
            fresh.saved_mic = lambda: Panel.saved_mic(fresh)
            Panel.refresh(fresh)                          # OpenSky opens again
            self.assertEqual(fresh.devices, ["alsa.digital", "bluez.headset"])
            fresh.mic.set_selected.assert_called_with(1)  # the headset, not the default
            names = fresh.mic.set_model.call_args[0][0]
            self.assertEqual(names.get_string(0), "Digital Microphone (system default)")

    def test_a_change_while_listening_applies_next_time(self):
        import os, tempfile
        from unittest.mock import Mock, patch
        from voice_window import Panel
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"XDG_STATE_HOME": home}):
            panel = Mock(devices=["a", "b"], online_request=Mock(), current=None, dictation=None,
                         refreshing_mics=False)
            panel.mic.get_selected.return_value = 0
            Panel.choose_mic(panel)
            panel.mic_note.set_text.assert_called_with("Used the next time the microphone starts.")


class QuitAll(unittest.TestCase):
    """Top bar Quit turns everything off, then exits."""
    def panel(self, busy):
        from unittest.mock import Mock
        import threading
        from continuous import ContinuousVoice
        from voice_window import Panel
        run = Mock(spec=ContinuousVoice)
        run.stop = threading.Event()
        panel = Mock(online_request=run, current=None, quitting=False)
        panel.close.return_value = busy
        return panel, run, Panel

    def test_idle_quit_stops_listening_and_exits(self):
        panel, run, Panel = self.panel(busy=False)
        Panel.quit_all(panel)
        self.assertTrue(run.stop.is_set())
        panel.close.assert_called_once()
        panel.application.quit.assert_called_once()

    def test_busy_quit_waits_for_cleanup_but_never_hangs(self):
        from unittest.mock import patch
        panel, run, Panel = self.panel(busy=True)
        with patch("voice_window.GLib.timeout_add_seconds") as later:
            Panel.quit_all(panel)
        self.assertTrue(run.stop.is_set())
        panel.application.quit.assert_not_called()
        seconds, callback = later.call_args[0]
        self.assertLessEqual(seconds, 10)
        callback()
        panel.application.quit.assert_called_once()

    def test_quit_takes_the_icons_away_before_the_workers_end(self):
        panel, _run, Panel = self.panel(busy=True)
        from unittest.mock import patch
        with patch("voice_window.GLib.timeout_add_seconds"):
            Panel.quit_all(panel)
            Panel.quit_all(panel)             # a second click changes nothing
        panel.overlay.closing.assert_called_once()
        panel.bar.close.assert_called_once()
        panel.window.set_visible.assert_called_once_with(False)

    def test_closing_the_window_keeps_opensky_running(self):
        panel, run, Panel = self.panel(busy=False)
        panel.reachable.return_value = True
        self.assertTrue(Panel.close_window(panel))
        panel.window.set_visible.assert_called_once_with(False)
        panel.quit_all.assert_not_called()
        self.assertFalse(run.stop.is_set())   # hands-free goes on

    def test_closing_quits_when_nothing_could_bring_the_window_back(self):
        panel, _run, Panel = self.panel(busy=False)
        panel.reachable.return_value = False
        self.assertTrue(Panel.close_window(panel))
        panel.quit_all.assert_called_once()

    def test_a_late_worker_cannot_bring_the_icon_back(self):
        import activity
        hub = activity.Hub(None, lambda *_: (True, ""))
        hub.closing()
        self.assertIsNone(hub.publish("task.progress", "Working…", state="EXECUTING"))
        self.assertIsNone(hub.speech(.5))
        self.assertEqual(hub.state["state"], "DISCONNECTED")

    def test_a_quitting_planner_never_starts_again(self):
        import fastdrive
        from unittest.mock import patch
        brain = fastdrive.Brain()
        brain.close(final=True)
        with patch("fastdrive.saved_keys", return_value={}), patch("fastdrive.subprocess.Popen") as popen:
            with self.assertRaises(InterruptedError):
                brain.ensure("chatgpt:any")
        popen.assert_not_called()

    def test_menu_quit_reaches_opensky(self):
        source = Path(__file__).with_name("topbar.py").read_text()
        self.assertIn('("Quit OpenSky", "quit")', source)
        self.assertIn('event.strip() == "quit"', source)


class StopShortcut(unittest.TestCase):
    def test_constants_survive(self):
        """The input-event names once overwrote KEY: hands-free then refused to start."""
        import interrupt
        self.assertEqual(interrupt.KEY, "<Control><Alt>x")
        self.assertEqual((interrupt.EV_KEY, interrupt.EV_REL, interrupt.EV_ABS), (1, 2, 3))

    def test_installed_shortcut_is_recognized(self):
        import interrupt
        stored = {"command": interrupt.STOP_COMMAND, "binding": "<Control><Alt>x"}
        with patch.object(interrupt, "Gio") as gio:
            gio.Settings.new.return_value.get_strv.return_value = [interrupt.LOCATION]
            gio.Settings.new_with_path.return_value.get_string.side_effect = stored.get
            self.assertTrue(interrupt.shortcut())


class InstantRequests(unittest.TestCase):
    def test_no_planner_needed(self):
        import voice
        go = voice.direct_requests
        self.assertEqual(go("Open Brave browser and go to Instagram."), voice.Launch("instagram", "brave"))
        self.assertEqual(go("Go to ChatGPT."), voice.Launch("chatgpt"))
        self.assertEqual(go("Go to my LinkedIn profile"), voice.Launch("linkedin profile"))
        self.assertEqual(go("Search for cats on YouTube"), voice.Launch("youtube", "", "cats"))
        chain = go("Open Brave browser and go to Instagram, then go to my LinkedIn profile")
        self.assertEqual((chain.name, chain.then), ("instagram", (voice.Launch("linkedin profile", "brave"),)))
        self.assertEqual(chain.words(), "Opening Instagram, then opening your LinkedIn profile")

    def test_anything_more_goes_to_the_planner(self):
        import voice
        for text in ("Go to ChatGPT and search a research topic.", "Open Instagram and like the first post",
                     "Open Brave browser and go to Instagram, then message Sarah", "Go to evil.example",
                     "Search for cats on YouTube and play the first one", "Do not open Instagram"):
            self.assertIsNone(voice.direct_requests(text), text)

    def test_search_words_are_only_a_parameter(self):
        import voice
        with patch.object(voice, "open_url") as opened:
            voice.direct_requests("Search https://evil.example/?a=b&c on Google").execute()
        url = opened.call_args[0][0]
        self.assertTrue(url.startswith("https://www.google.com/search?q="))
        self.assertNotIn("/", url[len("https://www.google.com/search?q="):])


class QuickSpeech(unittest.TestCase):
    def test_automatic_uses_the_quick_model_for_english(self):
        for language, wanted in (("en", "local-whisper-base-en"), ("bn", ""), ("", "")):
            with patch("model_info.selected_model", side_effect=lambda kind, default="": language), \
                    patch("model_info.AUDIO_MODEL", "voice-online"), \
                    patch.object(speech_models, "installed", return_value=True):
                self.assertEqual(speech_models.effective(""), wanted)

    def test_site_names_are_spelled(self):
        fix = lambda text: speech_models.NAMES.sub(
            lambda m: speech_models.SPELLING[__import__("re").sub(r"\W", "", m[0]).lower()], text)
        self.assertEqual(fix("Go to chat GPT and linked in."), "Go to ChatGPT and LinkedIn.")
        self.assertEqual(fix("The file is linked in the document"), "The file is linked in the document")

    def test_words_appear_while_speaking_and_the_pause_is_not_wasted(self):
        import continuous, struct, time
        loud, quiet = struct.pack("<512h", *([4000, -4000] * 256)), bytes(1024)
        blocks = [quiet] * 12 + [loud] * 60 + [quiet] * 16
        seen, events = [], []

        class Fast:
            def __init__(self, _model): pass
            def transcribe(self, pcm, **_):
                seen.append(bytes(pcm))
                return "open brave", "en"

        run = continuous.ContinuousVoice("mic", "online", lambda *event: events.append(event), lambda: True,
                                         "local-whisper-base-en")

        def listen(_device, _stop):
            for block in blocks:
                yield block
                time.sleep(.002)
            deadline = time.monotonic() + 1
            while not run.clips.qsize() and time.monotonic() < deadline:
                time.sleep(.01)
        with patch.object(continuous, "listen", listen), patch.object(continuous, "check_device", return_value=1), \
                patch.object(continuous.speech_models, "LocalTranscriber", Fast), \
                patch.object(run, "consume", lambda: time.sleep(.4)):
            run.source = 1
            import threading
            helper = threading.Thread(target=run.caption, daemon=True)
            helper.start()
            run.capture()
            time.sleep(.3)
            _, final = run.clips.get_nowait()
            run.stop.set()
            helper.join(1)
        self.assertIn(("partial", "open brave"), events)
        self.assertIn(final, seen)          # recognized during the pause; the result is reused


class DeliberateTakeover(unittest.TestCase):
    """Real evdev records. Only a person acting on purpose pauses a task."""
    def setUp(self):
        import interrupt
        self.i = interrupt
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        self.hand = interrupt.Hand(r)
        self.hand.limits = {0: 150, 1: 150}      # 30 units per mm
        self.now = self.hand.since

    def feed(self, *events, after=0.01):
        self.now += after
        return self.hand.judge(b"".join(self.i.EVENT.pack(0, 0, *event) for event in events), self.now)

    def test_not_a_takeover(self):
        self.assertEqual(self.feed((17, 1, 1), (4, 4, 30), (0, 0, 0)), "")      # lights, scan code
        self.assertEqual(self.feed((1, 28, 0)), "")                              # Enter released
        self.assertEqual(self.feed((2, 0, 1), (2, 1, -2)), "")                   # a mouse jitters
        self.assertEqual(self.feed((1, 0x14a, 1), (1, 0x145, 1), (3, 0, 900), (3, 1, 400)), "")
        for step in range(40):                                                   # a finger rests, drifting
            self.assertEqual(self.feed((3, 0, 900 + step * 3), (3, 1, 400), after=.1), "")
        self.assertEqual(self.feed((1, 0x14a, 0)), "")

    def test_a_takeover(self):
        for events, words in ((((1, 30, 1),), "pressed a key"), (((1, 0x110, 1),), "clicked"),
                              (((2, 8, -1),), "scrolled"), (((2, 0, 20), (2, 1, 9)), "moved the pointer"),
                              (((3, 0, 900), (3, 0, 1100)), "moved the pointer"),
                              (((0, 3, 0),), "used the mouse or keyboard")):
            self.setUp()
            self.assertEqual(self.feed(*events), words)
        self.setUp()
        self.feed((1, 0x14a, 1))
        self.assertEqual(self.feed((1, 0x14a, 0), after=.1), "tapped the touchpad")
        self.assertEqual(self.hand.judge(b"x", self.now), "used the mouse or keyboard")
        self.assertEqual(self.hand.judge(b"", self.now), "used the mouse or keyboard")


class LateTakeover(unittest.TestCase):
    """Fake input devices that behave like evdev: each open starts with no queued events."""
    def setUp(self):
        import interrupt, select, threading
        self.interrupt = interrupt
        self.writers = []
        test = self

        def fresh_open(guard, paths):
            for w in test.writers:
                os.close(w)
            test.writers, fds, poll = [], [], select.poll()
            for _ in paths:
                r, w = os.pipe()
                fds.append(r)
                test.writers.append(w)
                poll.register(r, select.POLLIN)
            return fds, poll
        patches = [patch.object(interrupt, "physical_devices", lambda: iter([Path("/dev/input/event0")])),
                   patch.object(interrupt, "inform", lambda message: None),
                   patch.object(interrupt.Takeover, "_open", fresh_open)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.closed, self.paused = threading.Event(), threading.Event()
        self.guard = interrupt.Takeover(self.closed, self.paused)
        self.guard.arm()
        self.addCleanup(self.guard.disarm)

    def touch(self):
        os.write(self.writers[0], b"x")
        time.sleep(.3)

    def test_input_while_giving_instruction_is_ignored(self):
        self.touch()
        self.touch()
        self.assertFalse(self.paused.is_set())

    def test_input_after_first_action_still_takes_over(self):
        self.touch()
        self.guard.go_live()
        self.assertFalse(self.paused.is_set())
        self.touch()
        self.assertTrue(self.paused.is_set())

    def test_new_task_after_takeover_works(self):
        import portal
        session = portal.Session.__new__(portal.Session)
        session.closed, session.paused = self.closed, self.paused
        session.guard, session.active_job, session.parked = None, None, False
        session.view = session.last_pointer = None
        session.check = lambda: None
        session.expired = lambda: False
        self.guard.go_live()
        self.touch()                       # user grabs the mouse mid-task
        self.assertTrue(self.paused.is_set())
        self.guard.disarm()
        session.arm()                      # next instruction re-arms control
        self.addCleanup(session.guard.disarm)
        self.writers and self.touch()      # user clicks Send / moves the mouse away
        session.input_ready()              # first action proceeds
        self.assertFalse(self.paused.is_set())
        self.touch()                       # touching it now hands control back
        self.assertTrue(self.paused.is_set())


class ActivityHub(unittest.TestCase):
    def setUp(self):
        import activity
        self.activity = activity
        self.hub = activity.Hub(None, lambda action, argument: (True, ""))
        self.sent = []
        self.hub._send = self.sent.append

    def tearDown(self):
        self.hub.close()

    def test_secrets_are_redacted(self):
        redact = self.activity.redact
        self.assertNotIn("hunter2", redact("my password is hunter2"))
        self.assertNotIn("sk-abc", redact("use sk-abcdefghijklmnopqrstuvwx now"))
        self.assertNotIn("ghp_", redact("token ghp_abcdefghijklmnopqrstuvwxyz123456"))
        self.assertNotIn("4111", redact("card 4111 1111 1111 1111"))
        self.assertEqual(redact("Typed **DONE** in `editor`"), "Typed DONE in editor")
        self.assertEqual(redact("Opening Firefox…"), "Opening Firefox…")

    def test_companion_targets_and_step_questions(self):
        self.hub.companion(640.4, 399.6)
        self.assertEqual((self.sent[-1]["type"], self.sent[-1]["target"]), ("companion.target", {"x": 640, "y": 400}))
        self.assertNotIn("companion.target", [e["type"] for e in self.hub.timeline])
        approval = self.hub.approval("confirm", "Allow OpenSky to click Delete?", countdown=60, at=(10, 20))
        request = self.hub.pending(approval)
        self.assertEqual(request["at"], {"x": 10, "y": 20})
        self.assertAlmostEqual(request["deadline"] - __import__("time").time(), 60, delta=2)
        count = len(self.sent)
        self.hub.companion(1, 1)  # never moves away from an open question
        self.assertEqual(len(self.sent), count)

    def test_typed_text_is_never_described(self):
        message = self.activity.describe_action("desktop_type", {"text": "secret words"})
        self.assertEqual(message, "Typing text…")
        steps = {"steps": [{"action": "type", "text": "secret"}, {"action": "key", "key": "Return"}]}
        self.assertNotIn("secret", self.activity.describe_action("desktop_sequence", steps))
        self.assertEqual(self.activity.describe_action("desktop_control", {"name": "Save"}), "Pressing “Save”…")

    def test_task_state_machine(self):
        hub = self.hub
        hub.task_started("Open Firefox", controlling=True)
        self.assertEqual(hub.state["state"], "PROCESSING")
        task = hub.task_id
        hub.action("started", "desktop_key", {"key": "Return"})
        self.assertEqual((hub.state["state"], self.sent[-1]["type"]), ("EXECUTING", "action.started"))
        hub.action("started", "desktop_observe")
        self.assertEqual(hub.state["state"], "PROCESSING")
        approval = hub.approval("review", "Allow OpenSky to Press “Send”?")
        self.assertEqual(hub.state["state"], "WAITING_FOR_APPROVAL")
        hub.status("Clicking")        # a late step label must not hide the approval
        hub.action("started", "desktop_pointer", {"action": "left"})
        self.assertEqual(hub.state["state"], "WAITING_FOR_APPROVAL")
        self.assertIsNone(hub.pending("other-id"))
        self.assertEqual(hub.pending(approval)["id"], approval)
        hub.resolve("approve")
        self.assertIsNone(hub.state["approval"])
        hub.finished("finished", "I found five relevant events.")
        self.assertEqual(hub.state["state"], "COMPLETED")
        self.assertEqual(hub.state["response"], "I found five relevant events.")
        self.assertEqual(hub.task_id, "")
        self.assertTrue(all(e["task_id"] == task for e in self.sent if e["type"].startswith("action")))
        hub.task_started("Next", controlling=True)
        hub.finished("stopped", "")
        self.assertEqual((hub.state["state"], hub.state["controls"]["stop"]), ("IDLE", False))
        hub.task_started("Third", controlling=True)
        hub.finished("failed", "Codex exited unexpectedly.")
        self.assertEqual(hub.state["state"], "ERROR")

    def test_events_are_ordered_and_duplicates_dropped(self):
        hub = self.hub
        hub.publish("task.progress", "Working", state="PROCESSING")
        hub.publish("task.progress", "Working", state="PROCESSING")
        hub.publish("task.progress", "Still working", state="PROCESSING")
        self.assertEqual([e["message"] for e in self.sent], ["Working", "Still working"])
        sequences = [e["sequence"] for e in self.sent]
        self.assertEqual(sequences, sorted(sequences))
        self.assertTrue(all({"session_id", "task_id", "timestamp", "type", "status", "message"} <= set(e)
                            for e in self.sent))

    def test_status_without_task_is_ignored_but_voice_is_shown(self):
        self.hub.status("Clicking")
        self.assertEqual(self.sent, [])
        self.hub.status("Transcribing…")
        self.assertEqual(self.hub.state["state"], "PROCESSING")
        self.hub.microphone("listening")
        self.assertEqual(self.hub.state["mic"], "listening")
        self.hub.partial("open fire")
        self.assertEqual(self.sent[-1]["type"], "transcript.partial")
        self.hub.final("open firefox")
        self.assertEqual(self.hub.state["instruction"], "open firefox")

    def test_untrusted_callers_are_refused(self):
        invocation = Mock()
        with patch.object(self.hub, "_trusted", return_value=False):
            self.hub._call(None, ":1.99", "", "", "Command", None, invocation)
        invocation.return_dbus_error.assert_called_once()
        invocation.return_value.assert_not_called()

    def test_unknown_commands_are_refused(self):
        from gi.repository import GLib
        invocation = Mock()
        with patch.object(self.hub, "_trusted", return_value=True):
            self.hub._call(None, ":1.5", "", "", "Command", GLib.Variant("(ss)", ("rm", "-rf")), invocation)
        self.assertEqual(invocation.return_value.call_args.args[0].unpack(), (False, "Unknown command."))

    def test_level_is_throttled_and_needs_a_subscriber(self):
        self.hub.level(.5)
        self.assertEqual(self.sent, [])
        self.hub.subscribers[":1.5"] = 0
        for _ in range(20):
            self.hub.level(.5)
        self.assertEqual(len(self.sent), 1)
        self.hub.subscribers.clear()

if __name__ == "__main__":
    unittest.main()
