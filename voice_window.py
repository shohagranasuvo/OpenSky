"""Consent and live status UI for OpenSky. Opening the window never starts capture."""
from pathlib import Path
import time
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Gio, Gdk, GObject

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from interrupt import shortcut, subscribe_stop
from portal import Session
import permissions
import topbar
from online_voice import OnlineVoice, TRANSCRIBE, TRANSLATE
from background import Job
from conversation import Conversation
from linux_engine import LinuxJob, MODES, ENGINE, PROVIDERS, validate
from voice_control import VoiceJob
from voice import VoiceSession, microphones, pulse, replacement


def label(text, css=None):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=52)
    if css:
        widget.add_css_class(css)
    return widget


def button(title, fn, css=None):
    widget = Gtk.Button(label=title)
    widget.connect("clicked", lambda *_: fn())
    if css:
        widget.add_css_class(css)
    return widget


LANGUAGES = {"English commands": "en", "Online · Speech to text": TRANSCRIBE,
             "Online · Translate to English": TRANSLATE, "English dictation": "en",
             "বাংলা · Bengali": "bn", "Hindi": "hi", "Español": "es", "Français": "fr",
             "Deutsch": "de", "Português": "pt", "Italiano": "it", "Arabic": "ar",
             "Chinese": "zh", "Japanese": "ja", "Korean": "ko", "Russian": "ru"}


class Panel:
    def __init__(self, app):
        self.bar = None
        self.devices = []
        self.recent = []
        self.memory = Conversation()
        self.dictation = None
        self.online_request = None
        self.grant = None
        self.requesting = None
        self.job = None
        self.paused_job = None
        self.current = None
        self.resume_visible = False
        self.closing = False
        self.window = Gtk.ApplicationWindow(application=app, title="OpenSky")
        self.window.set_icon_name("opensky")
        self.window.set_default_size(600, 600)
        self.window.set_decorated(False)
        self.window.connect("close-request", self.close)
        self.escape_at = 0
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.escape)
        self.window.add_controller(keys)
        self.window.add_css_class("sky")
        css = Gtk.CssProvider()
        css.load_from_path(str(ROOT / "sky.css"))
        Gtk.StyleContext.add_provider_for_display(self.window.get_display(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        vertical = Gtk.Orientation.VERTICAL
        center = Gtk.Align.CENTER
        col = Gtk.Box(orientation=vertical, spacing=12)
        self.window.set_child(col)

        def icon(name, title, callback, style="flat"):
            widget = Gtk.Button(icon_name=name, tooltip_text=title)
            widget.add_css_class(style)
            widget.connect("clicked", lambda *_: callback())
            return widget

        def centered(text, style):
            item = label(text, style)
            item.set_xalign(.5)
            item.set_justify(Gtk.Justification.CENTER)
            item.set_wrap_mode(2)
            return item

        header = Gtk.Box(spacing=5, margin_start=24, margin_end=14, margin_top=12)
        logo = Gtk.Image.new_from_file(str(ROOT / "opensky.svg"))
        logo.set_pixel_size(28)
        header.append(logo)
        header.append(label("OpenSky", "name"))
        self.state = label("Mic off", "status")
        self.state.set_hexpand(True)
        self.state.set_xalign(1)
        header.append(self.state)
        self.history_button = icon("document-open-recent-symbolic", "Recent tasks", self.history)
        header.append(self.history_button)
        self.access_settings = icon("preferences-system-symbolic", "Sharing permissions", self.permissions_dialog)
        header.append(self.access_settings)
        self.release = button("End sharing", self.end_access)
        self.release.set_visible(False)
        header.append(self.release)
        header.append(icon("window-minimize-symbolic", "Minimize", self.window.minimize))
        header.append(icon("window-close-symbolic", "Close OpenSky", self.window.close))
        handle = Gtk.WindowHandle()
        handle.set_child(header)
        col.append(handle)

        middle = Gtk.Box(orientation=vertical, spacing=14, vexpand=True, valign=center,
                         margin_start=32, margin_end=32)
        wave = Gtk.Box(spacing=5, halign=center, margin_bottom=10)
        self.bars = []
        for height in (16, 35, 56, 38, 49, 28, 14):
            bar = Gtk.Box(valign=center, width_request=7, height_request=height)
            bar.add_css_class("wave")
            self.bars.append((bar, height))
            wave.append(bar)
        middle.append(wave)
        self.title = centered("How can I help?", "hero")
        middle.append(self.title)
        self.message = centered("", "note")
        middle.append(self.message)
        self.meter = Gtk.LevelBar(min_value=0, max_value=1)
        middle.append(self.meter)
        self.heard = centered("", "note")
        middle.append(self.heard)
        col.append(middle)
        self.activity = Gtk.Box(orientation=vertical, spacing=12, margin_start=30, margin_end=30)
        self.activity.add_css_class("tray")
        self.command_label = centered("", "heading")
        self.command_label.set_lines(2)
        self.command_label.set_ellipsize(3)
        self.activity.append(self.command_label)
        self.log = label("")
        self.log.set_wrap_mode(2)
        self.log.set_selectable(True)
        self.log.set_valign(Gtk.Align.START)
        self.scroll = Gtk.ScrolledWindow(min_content_height=114)
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_child(self.log)
        self.activity.append(self.scroll)
        self.redirect_row = Gtk.Box(spacing=6)
        self.redirect = Gtk.Entry(placeholder_text="Type a different task…", hexpand=True)
        self.redirect.connect("activate", lambda *_: self.change_task())
        self.redirect_row.append(self.redirect)
        self.redirect_row.append(button("Change task", self.change_task))
        self.redirect_row.set_visible(False)
        self.activity.append(self.redirect_row)
        controls = Gtk.Box(spacing=10, homogeneous=True)
        self.stop_button = button("Stop", self.stop_job, "destructive-action")
        self.pause_button = button("Pause", self.toggle_pause, "suggested-action")
        controls.append(self.stop_button)
        controls.append(self.pause_button)
        self.activity.append(controls)
        col.append(self.activity)
        self.options = Gtk.Box(orientation=vertical, spacing=8, margin_start=32, margin_end=32)
        self.options.add_css_class("mode-controls")
        row = Gtk.Box(spacing=8)
        self.mode = Gtk.DropDown.new_from_strings(["Drive", "Guide", "Dry Run", "Background", "Offline demo"])
        self.mode.set_tooltip_text("Choose how OpenSky handles the task")
        row.append(self.mode)
        self.vendor = Gtk.DropDown.new_from_strings(["ChatGPT", "OpenAI", "Anthropic", "Gemini",
                                                    "OpenRouter", "Ollama", "LM Studio", "vLLM",
                                                    "Compatible API", "DeepSeek"])
        row.append(self.vendor)
        self.provider = Gtk.Entry(placeholder_text="Default model", hexpand=True, width_chars=12)
        self.provider.set_tooltip_text("Model name only. Never paste an API key here.")
        self.vendor.connect("notify::selected", self.change_provider)
        row.append(self.provider)
        self.connect_button = button("Connect desktop", self.request_access)
        row.append(self.connect_button)
        self.talk_button = button("Set up voice", self.voice_setup)
        row.append(self.talk_button)
        self.online_button = button("Online voice", self.online_setup)
        row.append(self.online_button)
        self.options.append(row)
        self.target = Gtk.Entry(placeholder_text="Optional private window · app name or pid:1234")
        self.options.append(self.target)
        col.append(self.options)

        self.text_panel = Gtk.Box(spacing=4, margin_start=32, margin_end=32)
        self.text_panel.add_css_class("composer")
        self.entry = Gtk.Entry(placeholder_text="Ask OpenSky to do something…", hexpand=True)
        self.send = icon("go-up-symbolic", "Send task", self.send_text, "send")
        self.send.set_sensitive(False)
        self.entry.connect("changed", lambda entry: self.send.set_sensitive(self.mode.get_selected() == 4 or bool(entry.get_text().strip())))
        self.entry.connect("activate", lambda *_: self.send_text())
        self.text_panel.append(self.entry)
        self.mic_button = icon("audio-input-microphone-symbolic", "Voice control", self.voice_setup)
        self.text_panel.append(self.mic_button)
        self.text_panel.append(self.send)
        col.append(self.text_panel)

        self.tray = Gtk.Box(orientation=vertical, spacing=12, margin_start=28, margin_end=28)
        self.tray.add_css_class("tray")
        self.inputs = Gtk.Box(spacing=8)
        self.mic = Gtk.DropDown(hexpand=True)
        self.inputs.append(self.mic)
        self.inputs.append(icon("view-refresh-symbolic", "Refresh microphones", self.refresh))
        self.tray.append(self.inputs)
        self.language = Gtk.DropDown.new_from_strings(list(LANGUAGES))
        self.language.connect("notify::selected", self.language_changed)
        self.tray.append(self.language)
        self.task = Gtk.Entry(placeholder_text="Review your task")
        self.task.connect("activate", lambda *_: self.activate())
        self.tray.append(self.task)
        self.disclosure = centered("", "note")
        self.tray.append(self.disclosure)
        self.scope = centered("Codex can see the screen and control input during tasks. OpenSky remembers access where supported. End sharing anytime.", "note")
        self.tray.append(self.scope)
        actions = Gtk.Box(spacing=10, homogeneous=True)
        self.primary = button("Desktop + microphone", self.activate, "suggested-action")
        self.secondary = button("Back", self.cancel)
        self.desktop_only = button("Desktop only", self.request_access)
        self.tray.append(self.desktop_only)
        actions.append(self.secondary)
        actions.append(self.primary)
        self.tray.append(actions)
        col.append(self.tray)
        self.footer = centered("Press Enter to send to Codex", "status")
        self.footer.set_margin_bottom(23)
        col.append(self.footer)
        self.idle("Type a task or tap the microphone to speak.")
        self.text_panel.bind_property("visible", self.options, "visible", GObject.BindingFlags.SYNC_CREATE)
        self.mode.connect("notify::selected", self.select_mode)
        self.mode.connect("notify::selected", lambda *_: self.memory.clear())
        self.vendor.connect("notify::selected", lambda *_: self.memory.clear())
        for field in (self.provider, self.target):
            field.connect("changed", lambda *_: self.memory.clear())
        self.select_mode()
        self.text_panel.bind_property("visible", self.history_button, "visible", GObject.BindingFlags.SYNC_CREATE)

    def indicate(self, status=""):
        if self.bar:
            self.bar.update(status)

    def bar_stop(self):
        if self.job:
            self.stop_job()
        elif self.current or self.dictation:
            self.cancel()
        elif self.requesting:
            self.requesting.closed.set()
        elif self.grant:
            self.end_access()

    def change_provider(self, *_):
        self.provider.set_text("")
        self.provider.set_placeholder_text("Default model" if self.vendor.get_selected() == 0 else "Model name")

    def escape(self, controller, key, code, state):
        if key != Gdk.KEY_Escape:
            self.escape_at = 0
            return False
        now = time.monotonic()
        double = now - self.escape_at <= .7
        self.escape_at = now
        if not double:
            return False
        if self.job:
            self.stop_job()
        elif self.current or self.dictation:
            self.cancel()
        elif self.requesting:
            self.requesting.closed.set()
        elif self.grant:
            self.end_access()
        else:
            return False
        self.escape_at = 0
        return True

    def select_mode(self, *_):
        n = self.mode.get_selected()
        if n and self.grant:
            self.end_access()
        self.vendor.set_visible(n in (1, 2, 3))
        self.provider.set_visible(n in (1, 2, 3))
        self.target.set_visible(n in (1, 2, 3))
        self.target.set_placeholder_text("Required · running app name or pid:1234" if n == 3 else
                                         "Optional private window · app name or pid:1234")
        self.connect_button.set_visible(n == 0 and not self.grant)
        self.talk_button.set_visible(n == 0)
        self.online_button.set_visible(n == 0)
        self.entry.set_visible(n != 4)
        self.mic_button.set_visible(n != 4)
        self.send.set_sensitive(n == 4 or bool(self.entry.get_text().strip()))
        if n == 4:
            self.send.set_label("Run offline demo")
        else:
            self.send.set_icon_name("go-up-symbolic")
        self.send.set_hexpand(n == 4)
        self.message.set_text([
            "Type a task or choose voice. Ubuntu may ask on first use.",
            "Explain what’s on screen without clicking or typing.",
            "Preview a plan without sending mouse or keyboard input.",
            "Work inside one running app through Linux accessibility.",
            "Test a simulated desktop without a microphone, account or screen access."
        ][n])
        self.footer.set_text("Drive remembers access · Ctrl+Alt+X ends sharing" if not n else
                             "Offline · simulated screen" if n == 4 else
                             "Freefall for Linux  ·  Approved recipients are remembered")
        self.title.set_text("How can I help?" if n != 4 else "Try OpenSky")
        if n and not ENGINE.is_file():
            self.message.set_text("Install additional modes with ./install-engine.sh in the OpenSky folder.")

    def history(self):
        dialog = Gtk.Window(title="Recent tasks", transient_for=self.window, modal=True)
        dialog.set_default_size(470, 390)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=18, margin_bottom=18, margin_start=18, margin_end=18)
        dialog.set_child(box)
        box.append(label("This session only · choose a request to edit it."))
        memory = Gtk.CheckButton(label="Use recent context for follow-ups")
        memory.set_active(self.memory.enabled)
        memory.connect("toggled", lambda control: self.memory.enable(control.get_active()))
        box.append(memory)
        box.append(label("Share up to 6 recent requests and results with the same model for 30 minutes. Turning this off resets context."))
        scroll = Gtk.ScrolledWindow(vexpand=True)
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scroll.set_child(rows)
        box.append(scroll)
        def reuse(text):
            if self.mode.get_selected() == 4:
                self.mode.set_selected(2)
            self.entry.set_text(text)
            dialog.close()
            self.entry.grab_focus()
        for task, state, result, seconds in reversed(self.recent):
            item = button(task[:50], lambda text=task: reuse(text))
            item.set_tooltip_text(task)
            rows.append(item)
            rows.append(label(f"{state} · {seconds}s   {result[:200]}"))
        if not self.recent:
            rows.append(label("No tasks yet."))
        def clear():
            self.recent.clear()
            self.memory.clear()
            dialog.close()
        box.append(button("Clear recent tasks", clear))
        dialog.present()

    def permissions_dialog(self):
        dialog = Gtk.Window(title="Sharing permissions", transient_for=self.window, modal=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                      margin_top=22, margin_bottom=22, margin_start=22, margin_end=22)
        dialog.set_child(box)
        box.append(label("Remembered access", "heading"))
        box.append(label("Drive reuses your shared screen between tasks for up to 5 idle minutes or "
                         "30 minutes total. Ubuntu may remember the selection across sessions. "
                         "Ctrl+Alt+X ends the current session."))
        box.append(label("Guide, Dry Run and Background remember approved recipients and screen choices "
                         "separately from Drive. The microphone starts only when you ask."))
        info = label("Forgetting closes idle sharing and removes OpenSky’s saved grants. "
                     "The next task will ask again.")
        box.append(info)
        def clear():
            if self.job or self.requesting or self.current or self.dictation:
                info.set_text("Stop the active task or voice session first.")
                return
            if self.grant:
                self.end_access()
            try:
                permissions.forget()
                self.memory.clear()
            except OSError:
                info.set_text("Could not clear saved access. Check the OpenSky state folder.")
                return
            self.message.set_text("Saved permissions cleared. The next task will ask again.")
            dialog.close()
        box.append(button("Forget permissions", clear, "destructive-action"))
        box.append(button("Close", dialog.close))
        dialog.present()

    def hold_access(self, session):
        self.grant = session
        self.indicate("Sharing")
        self.release.set_visible(True)
        self.connect_button.set_visible(False)
        self.state.set_text("Sharing · Mic off")
        GLib.timeout_add(400, self.check_access, session)

    def end_access(self):
        self.indicate()
        if self.grant:
            session, self.grant = self.grant, None
            session.close()
        self.release.set_visible(False)
        self.connect_button.set_visible(self.mode.get_selected()==0)
        self.state.set_text("Mic off")
        self.desktop_only.set_visible(self.tray.get_visible() and self.language.get_selected() == 0 and not self.dictation)
        if self.activity.get_visible():
            self.footer.set_text("Sharing ended")
        self.message.set_text("Sharing ended. Saved access can be reused on your next task.")

    def check_access(self, session):
        if session is not self.grant:
            return False
        if session.expired():
            self.end_access()
            return False
        return True

    def request_access(self, pending=None):
        if self.requesting or self.current or self.job:
            return
        try:
            if not shortcut():
                raise RuntimeError("Stop shortcut missing. Run ./install.sh again.")
            session = Session()
            session.remember = True
        except Exception as exc:
            self.message.set_text(str(exc))
            return
        self.idle("Use the Ubuntu screen picker if prompted.")
        self.indicate("Connecting…")
        self.requesting = session
        self.title.set_text("Connecting to Ubuntu…")
        self.text_panel.set_visible(False)
        self.footer.set_text("Ctrl+Alt+X cancels the request")
        def connect():
            try:
                session.start()
                GLib.idle_add(self.access_ready, session, pending, "")
            except Exception as exc:
                session.close()
                GLib.idle_add(self.access_ready, session, pending, str(exc))
        threading.Thread(target=connect, name="opensky-access", daemon=False).start()

    def access_ready(self, session, pending, error):
        self.requesting = None
        if self.closing:
            session.close()
            self.window.close()
        elif error or session.expired():
            session.close()
            self.idle(error or "Sharing ended. Send your task to request access again.")
            if pending:
                self.entry.set_text(pending[0])
        else:
            self.grant = session
            if pending:
                self.start_job(*pending)
            else:
                self.idle("Desktop connected. Type a task or choose voice.")
                self.hold_access(session)
        return False

    def start_job(self, text, history=(), voice=None):
        if self.job:
            return
        mode = MODES[self.mode.get_selected()]
        external = mode != "drive"
        if external:
            try:
                provider, target = validate(mode, PROVIDERS[self.vendor.get_selected()] + ":" + self.provider.get_text().strip(), self.target.get_text().strip())
            except ValueError as exc:
                self.message.set_text(str(exc))
                return
        if not external and not self.grant:
            self.request_access((text, history, voice))
            return
        session, self.grant = self.grant, None
        self.release.set_visible(False)
        self.idle("Starting Linux mode…" if external else "Connecting to Codex…")
        self.text_panel.set_visible(False)
        self.activity.set_visible(True)
        self.redirect_row.set_visible(False)
        self.redirect.set_text("")
        self.command_label.set_text(text)
        self.command_label.set_tooltip_text(text)
        self.log.set_text("Checking the current state…" if history else "Waiting for the first step…")
        self.title.set_text("Working…")
        self.footer.set_text("Ctrl+Alt+X stops the task")
        self.pause_button.set_visible(not external)
        self.pause_button.set_label("Pause")
        self.pause_button.set_sensitive(True)
        self.stop_button.set_label("Stop")
        self.stop_button.set_sensitive(True)
        self.stop_button.set_visible(True)
        self.paused_job = None
        self.can_follow = False
        def emit(kind, value):
            GLib.idle_add(self.job_event, job, kind, value)
        if external:
            job = LinuxJob(text, emit, mode, provider, target)
        else:
            job = VoiceJob(text, emit, voice) if voice else Job(text, emit, history)
        if isinstance(voice, OnlineVoice):
            voice.session = session
        if voice:
            self.footer.set_text("Say “stop”, “pause” or “actually…” to change tasks")
        job.scope = (mode, provider, target) if external else (mode,)
        worker = job.worker if voice else job
        worker.desktop = session
        worker.context = self.memory.hint(job.scope)
        self.access_settings.set_sensitive(False)
        self.job = job
        self.indicate("Starting task")
        if voice and self.bar and self.bar.ready:
            self.window.minimize()
        self.started = time.monotonic()
        self.subscription = subscribe_stop(self.window.get_application().get_dbus_connection(), job.cancel)
        self.tick(job)
        GLib.timeout_add(500, self.tick, job)
        threading.Thread(target=job.run, daemon=False, name="opensky-background").start()

    def tick(self, job):
        if self.job is not job:
            return False
        minutes, seconds = divmod(int(time.monotonic() - self.started), 60)
        mode = "Mic on" if isinstance(job, VoiceJob) else "Running"
        if isinstance(job, VoiceJob) and job.follow_until and not job.pending:
            left = max(0, int(job.follow_until - time.monotonic() + .99))
            self.state.set_text(f"Mic on  ·  {left}s left")
            return True
        self.state.set_text(f"{mode}  ·  {minutes}:{seconds:02d}")
        return True

    def job_event(self, job, kind, value):
        if job is not self.job:
            return False
        if kind == "consent":
            self.indicate("Review access")
            if not job.cancel.is_set():
                self.title.set_text("Allow sharing?")
                self.message.set_text("Allow this recipient for future tasks, or stop to decline.")
                self.log.set_text(value)
                self.scroll.get_vadjustment().set_value(0)
                self.pause_button.set_visible(True)
                self.pause_button.set_label("Allow & remember")
                self.window.present()
            return False
        if kind == "follow":
            if not job.pending and not job.cancel.is_set():
                self.indicate("Listening…")
                self.title.set_text("Result")
                self.message.set_text("Say “now…” followed by your next task.")
                self.log.set_text(value)
                self.pause_button.set_label("Finish listening")
                self.stop_button.set_visible(False)
                self.footer.set_text("Microphone turns off after 15 seconds")
            return False
        if kind in ("switching", "switch"):
            if not job.cancel.is_set() and not job.pause.is_set():
                self.indicate("Confirm switch" if kind == "switch" else "Pausing…")
                self.title.set_text("Switch tasks?" if kind == "switch" else "Pausing…")
                self.message.set_text("Say “confirm” or “cancel” within 20 seconds." if kind == "switch"
                                      else "Waiting for the current task to stop.")
                self.log.set_text(value)
                self.scroll.get_vadjustment().set_value(0)
                self.stop_button.set_visible(True)
                self.footer.set_text("Cancel keeps the result." if job.follow_until else
                                     "Cancel leaves the original task paused.")
                self.pause_button.set_label("Cancel switch")
                if kind == "switch":
                    self.window.present()
            return False
        if kind == "progress":
            if not job.cancel.is_set() and not job.pause.is_set():
                self.indicate(topbar.step(value))
                self.message.set_text(value[:115])
                self.log.set_text("\n".join("•  " + step for step in job.steps[-15:]))
                GLib.idle_add(self.scroll_end, job)
            return False
        self.window.get_application().get_dbus_connection().signal_unsubscribe(self.subscription)
        self.job = None
        self.access_settings.set_sensitive(True)
        worker = job.worker if isinstance(job, VoiceJob) else job
        session, worker.returned = worker.returned, None
        if session:
            if self.closing or job.cancel.is_set() or session.expired():
                session.close()
            else:
                self.hold_access(session)
        if self.closing:
            self.window.close()
            return False
        if job.cancel.is_set():
            kind, value = "stopped", "Task stopped. Completed actions were not undone."
        if kind == "replace" and job.pause.is_set():
            kind, value = "paused", "Switch cancelled."
        if kind == "replace":
            done = job.outcome[0] == "finished"
            summary = job.outcome[1] if done else self.last_progress(job)
            self.memory.remember(job.scope, job.task, summary, interrupted=not done)
            self.record(job, "finished" if done else "replaced", summary)
            self.start_job(value, voice=job.voice)
            return False
        if kind == "finished":
            self.memory.remember(job.scope, job.task, value)
        self.pause_button.set_visible(True)
        self.record(job, kind, value)
        title = {"paused": "Paused", "stopped": "Stopped", "finished": "Result",
                 "failed": "Task interrupted"}[kind]
        self.indicate({"finished": "Task ended", "stopped": "Stopped", "paused": "Paused",
                       "failed": "Check OpenSky"}[kind])
        if kind == "paused" and worker.review:
            self.indicate("Review action")
            self.window.present()
        self.title.set_text(title)
        self.message.set_text("")
        self.state.set_text("Sharing · Mic off" if self.grant else "Mic off")
        self.footer.set_text("Sharing stays connected for your next task" if self.grant else "OpenSky")
        self.log.set_text(value)
        self.scroll.get_vadjustment().set_value(0)
        self.pause_button.set_sensitive(True)
        self.stop_button.set_sensitive(True)
        self.can_follow = kind == "finished" and self.memory.enabled and job.scope[0] != "demo"
        self.stop_button.set_visible(kind != "finished" or self.can_follow)
        if kind == "paused":
            self.paused_job = job
            self.redirect_row.set_visible(True)
            self.pause_button.set_label("Resume")
            self.footer.set_text("Sharing connected · Input paused" if self.grant else "Sharing ended. Resume only when you are ready.")
        elif self.can_follow:
            self.pause_button.set_label("Follow up")
            self.stop_button.set_label("New chat")
        else:
            self.pause_button.set_label("New task")
            self.stop_button.set_label("Edit request")
        return False

    def record(self, job, kind, value):
        self.recent.append((job.task, job.scope[0] + " · " + kind, value[:500],
                            int(time.monotonic() - self.started)))
        self.recent = self.recent[-12:]

    @staticmethod
    def last_progress(job):
        return " / ".join(job.steps[-3:])[-400:] or "No verified progress."

    def change_task(self):
        text = self.redirect.get_text().strip()
        previous = self.paused_job
        if not text or not previous or self.job or self.requesting or self.closing:
            return
        self.memory.remember(previous.scope, previous.task, self.last_progress(previous), interrupted=True)
        self.paused_job = None
        if text.lower() in ("fb", "facebook", "yt", "youtube"):
            text = replacement(text, previous.task) or text
        self.start_job(text)

    def scroll_end(self, job):
        if self.job is job:
            adj = self.scroll.get_vadjustment()
            adj.set_value(adj.get_upper())
        return False

    def toggle_pause(self):
        if isinstance(self.job, LinuxJob):
            self.job.accepted.set()
            self.pause_button.set_visible(False)
            self.title.set_text("Working…")
            self.message.set_text("Waiting for the Linux client…")
            return
        if self.job:
            if isinstance(self.job, VoiceJob):
                self.job.worker.pause.set()
            self.indicate("Pausing…")
            self.job.pause.set()
            self.pause_button.set_sensitive(False)
            self.message.set_text("Pausing…")
        elif self.paused_job:
            previous = self.paused_job
            self.start_job(previous.task, previous.steps or ["Interrupted before progress was available."])
        else:
            self.idle("Type a task or tap the microphone to speak.")

    def stop_job(self):
        if self.job:
            self.indicate("Stopping…")
            self.job.cancel.set()
            self.stop_button.set_sensitive(False)
            self.pause_button.set_sensitive(False)
            self.message.set_text("Stopping…")
        elif self.paused_job:
            if self.grant:
                self.end_access()
            self.paused_job = None
            self.idle("Task stopped. Completed actions were not undone.")
        elif self.can_follow:
            self.memory.clear()
            self.idle("New chat. Previous tasks won’t be sent.")
        else:
            self.entry.set_text(self.command_label.get_text())
            self.idle("Review the request before sending again.")

    def online_setup(self):
        if list(LANGUAGES.values())[self.language.get_selected()] not in (TRANSCRIBE, TRANSLATE):
            self.language.set_selected(1)
        self.voice_setup()

    def voice_setup(self):
        self.text_panel.set_visible(False)
        self.tray.set_visible(True)
        self.title.set_text("Connect your desktop")
        self.message.set_text("Choose how to control Ubuntu." if not self.grant else "Use your shared screen with voice.")
        self.scope.set_visible(True)
        self.desktop_only.set_visible(not self.grant)
        self.secondary.set_label("Back" if self.grant else "Not now")
        self.footer.set_text("Ctrl+Alt+X stops sharing")
        self.refresh()
        self.language.set_visible(True)
        self.language_changed()

    def language_changed(self, *_):
        dictating = self.mode.get_selected() != 0 or self.language.get_selected() != 0
        self.scope.set_visible(not dictating)
        self.desktop_only.set_visible(not dictating and not self.grant)
        self.disclosure.set_visible(not dictating)
        online = list(LANGUAGES.values())[self.language.get_selected()]
        if online in (TRANSCRIBE, TRANSLATE):
            self.title.set_text("Online voice")
            if self.devices:
                self.message.set_text("Speak in any language. Review the English translation." if online == TRANSLATE
                                      else "Speak naturally. Keep your words in the original language.")
            self.disclosure.set_visible(True)
            self.disclosure.set_text("Sends one voice clip to OpenAI using your Codex sign-in. Account limits apply."
                                     + (" Drive listens locally for “confirm” after showing your words." if not self.mode.get_selected() else ""))
            self.footer.set_text("Up to 18 seconds  ·  No screen needed for transcription")
            self.primary.set_label("Start online")
            return
        self.footer.set_text("Ctrl+Alt+X stops sharing")
        self.disclosure.set_text("Shortcuts and supported browser requests start immediately. Other tasks need “confirm”. "
                                 "The mic stays on for corrections during Drive and 15 seconds after.")
        if dictating:
            self.title.set_text("Dictate a task")
            self.primary.set_label("Start microphone")
            if self.devices:
                self.message.set_text("One spoken request, transcribed locally. Review the text before sending.")
        else:
            self.title.set_text("Connect your desktop")
            if self.devices:
                self.message.set_text("Choose how to control Ubuntu.")
            self.primary.set_label("Desktop + microphone")

    def send_text(self):
        if self.current or self.task.get_visible():
            return
        text = self.entry.get_text().strip()
        if self.mode.get_selected() == 4:
            self.start_job("Offline demo")
            return
        if not text:
            return
        self.start_job(text)
        if self.job or self.requesting:
            self.entry.set_text("")

    def idle(self, message):
        self.indicate("Sharing" if self.grant else "")
        self.activity.set_visible(False)
        self.current = None
        self.state.set_text("Sharing · Mic off" if self.grant else "Mic off")
        self.tray.set_visible(False)
        self.title.set_text("How can I help?")
        self.footer.set_text("Enter sends to Codex with screen, keyboard and mouse access")
        self.text_panel.set_visible(True)
        self.select_mode()
        self.entry.grab_focus()
        self.message.set_text(message)
        self.inputs.set_visible(True)
        self.meter.set_visible(False)
        self.heard.set_visible(False)
        self.heard.set_text("")
        self.meter.set_value(0)
        for bar, height in self.bars:
            bar.set_size_request(7, height)
        self.task.set_text("")
        self.task.set_visible(False)
        self.disclosure.set_visible(True)
        self.primary.set_label("Desktop + microphone")
        self.scope.set_visible(False)
        self.language.set_visible(False)
        self.desktop_only.set_visible(False)
        self.secondary.set_label("Back")
        self.secondary.remove_css_class("destructive-action")

    def refresh(self):
        selected = self.mic.get_selected()
        previous = self.devices[selected] if selected < len(self.devices) else None
        self.devices = []
        try:
            info = microphones()
            default = pulse("get-default-source")
            # Respect a real default source. Prefer the digital mic if it is a monitor.
            self.devices = sorted(info, key=lambda name: (
                info[name]["mute"], name != default, name.startswith("bluez_"),
                "digital microphone" not in info[name]["description"].lower()))
            if not self.devices:
                raise RuntimeError("No input found. Connect a microphone and press Refresh.")
            names = [info[k]["description"] + (" (muted)" if info[k]["mute"] else "")
                     for k in self.devices]
            self.mic.set_model(Gtk.StringList.new(names))
            self.mic.set_selected(self.devices.index(previous) if previous in self.devices else 0)
        except (ValueError, RuntimeError) as error:
            self.devices = []
            self.mic.set_model(None)
            self.message.set_text(f"Voice unavailable — {error}")
        self.primary.set_sensitive(bool(self.devices))

    def start_online(self, mode):
        device = self.devices[self.mic.get_selected()]
        drive = self.mode.get_selected() == 0
        bus = self.window.get_application().get_dbus_connection()
        def emit(event, value):
            GLib.idle_add(self.online_update, run, event, value)
        run = self.online_request = OnlineVoice(device, mode, emit, Session().unlocked)
        self.dictation = run.stop
        subscription = subscribe_stop(bus, run.stop)
        self.language.set_visible(False)
        self.inputs.set_visible(False)
        self.primary.set_sensitive(False)
        self.primary.set_label("Finish speaking")
        self.secondary.set_label("Cancel")
        self.message.set_text("Starting the microphone…")
        self.indicate("Starting mic")

        def finish(spoken, error):
            bus.signal_unsubscribe(subscription)
            self.online_request = self.dictation = None
            if self.closing:
                self.window.close()
                return False
            visible = self.task.get_visible()
            text = self.task.get_text().strip() if visible else run.text
            approved = run.submit.is_set() or (spoken and text == run.text)
            if run.stop.is_set() or not run.unlocked():
                self.idle("Online voice cancelled.")
            elif text and drive and approved and not error:
                self.idle("Starting your task…")
                if spoken and not run.submit.is_set():
                    self.start_job(text, voice=run)
                else:
                    self.start_job(text)
                if not self.job and not self.requesting:
                    self.entry.set_text(text)
            else:
                self.idle(error or "Review the words, then press Enter to send.")
                if text:
                    self.entry.set_text(text)
                    self.entry.set_position(-1)
            return False

        def worker():
            spoken, error = False, ""
            try:
                if run.record() and drive and not run.stop.is_set():
                    spoken = run.confirm()
            except Exception as exc:
                error = str(exc) if isinstance(exc, RuntimeError) else "Online voice unavailable. Check Codex and the microphone."
            GLib.idle_add(finish, spoken, error)
        threading.Thread(target=worker, name="opensky-online-voice").start()

    def online_update(self, run, event, value):
        if self.online_request is not run or run.stop.is_set():
            return False
        if event == "listening":
            self.state.set_text("Mic on")
            self.title.set_text("Listening…")
            self.indicate("Listening…")
            self.message.set_text("Pause for a second when you finish speaking.")
            self.primary.set_sensitive(not run.finish.is_set())
            self.meter.set_visible(True)
            self.meter.set_value(value)
        elif event == "sending":
            self.meter.set_visible(False)
            self.state.set_text("Mic off")
            status = "Translating…" if value == TRANSLATE else "Transcribing…"
            self.indicate(status)
            self.title.set_text(status)
            self.message.set_text("Waiting for OpenAI. No desktop action has started.")
            self.primary.set_sensitive(False)
            self.primary.set_label("Please wait")
        elif event == "preview":
            self.state.set_text("Local mic on")
            self.indicate("Say confirm")
            self.title.set_text("Review your task")
            self.message.set_text("Say “confirm” or “cancel” in English within 20 seconds. You can also edit the text and press Enter.")
            self.disclosure.set_text("Drive can see and control your desktop. Spoken confirmation keeps local voice controls on during the task and for 15 seconds after.")
            self.footer.set_text("Run task uses text only  ·  Ctrl+Alt+X stops")
            self.primary.set_label("Run task")
            self.primary.set_sensitive(True)
            self.task.set_text(value)
            self.task.set_visible(True)
            self.window.present()
            run.reviewed.set()
        return False

    def dictate(self):
        from voice import Decoder, listen
        from contextlib import closing
        device = self.devices[self.mic.get_selected()]
        language = list(LANGUAGES.values())[self.language.get_selected()]
        self.language.set_visible(False)
        self.indicate("Starting mic")
        stop = self.dictation = threading.Event()
        bus = self.window.get_application().get_dbus_connection()
        sub = subscribe_stop(bus, stop)
        self.inputs.set_visible(False)
        self.primary.set_sensitive(False)
        self.secondary.set_label("Cancel")
        self.message.set_text("Loading local speech recognition…")
        def finish(text, message):
            bus.signal_unsubscribe(sub)
            self.dictation = None
            if self.closing:
                self.window.close()
                return False
            self.idle("Cancelled." if stop.is_set() else message)
            if text and not stop.is_set():
                self.entry.set_text(text)
            return False
        def record():
            end = time.monotonic() + 30
            cancelled = lambda: stop.is_set() or time.monotonic() >= end
            text = ""
            message = "No clear speech. Try again."
            try:
                decoder = Decoder(cancelled, language)
                decoder.reset(True)
                with closing(listen(device, cancelled)) as blocks:
                    first = True
                    for block in blocks:
                        if first:
                            GLib.idle_add(self.indicate, "Dictating…")
                            GLib.idle_add(self.state.set_text, "Mic on")
                            GLib.idle_add(self.message.set_text, "Listening for your task…")
                            first = False
                        result = decoder.feed(block)
                        if result:
                            if result[1] >= .55 and not result[0].startswith("["):
                                text = result[0]
                                message = "Review your words, then press Enter to send."
                            break
            except Exception as exc:
                message = str(exc)
            GLib.idle_add(finish, text, message)
        threading.Thread(target=record, name="opensky-dictate").start()

    def activate(self):
        if self.online_request:
            if self.task.get_visible():
                if not self.task.get_text().strip():
                    return
                self.online_request.submit.set()
            else:
                self.online_request.finish.set()
            self.primary.set_sensitive(False)
            return
        if self.language.get_visible():
            choice = list(LANGUAGES.values())[self.language.get_selected()]
            if choice in (TRANSCRIBE, TRANSLATE):
                self.start_online(choice)
                return
            if self.mode.get_selected() != 0 or self.language.get_selected() != 0:
                self.dictate()
                return
        if self.task.get_visible():
            task = self.task.get_text().strip()
            if task and task.isprintable():
                self.start_job(task)
            return
        if self.current:
            if self.resume_visible and self.current.session.paused.is_set():
                self.primary.set_sensitive(False)
                self.current.resume.set()
            else:
                self.current.pause()
            return
        if not shortcut():
            self.message.set_text("Stop shortcut missing. Check Ctrl+Alt+X and rerun ./install.sh.")
            return
        device = self.devices[self.mic.get_selected()]
        try:
            run = VoiceSession(lambda event, value: GLib.idle_add(self.update, run, event, value), device)
        except Exception as error:
            self.message.set_text(str(error))
            return
        self.language.set_visible(False)
        run.transfer = True
        run.session.remember = True
        if self.grant:
            run.session, self.grant = self.grant, None
            self.release.set_visible(False)
        self.desktop_only.set_visible(False)
        self.scope.set_visible(False)
        self.current = run
        self.indicate("Starting mic")
        self.text_panel.set_visible(False)
        self.resume_visible = False
        self.inputs.set_visible(False)
        self.disclosure.set_visible(False)
        self.title.set_text("Starting voice control")
        self.state.set_text("Starting")
        self.message.set_text("Loading local speech recognition. Microphone off.")
        self.primary.set_label("Pause")
        self.primary.set_sensitive(False)
        self.secondary.set_label("Stop sharing")
        self.secondary.add_css_class("destructive-action")
        threading.Thread(target=run.run, name="opensky-voice", daemon=False).start()

    def cancel(self):
        if self.dictation:
            self.dictation.set()
            return
        if self.current:
            self.primary.set_sensitive(False)
            self.current.review = ""
            self.current.confirmed_task = ""
            self.current.stop()
            self.state.set_text("Stopping")
        elif self.task.get_visible():
            self.idle("Request discarded. Microphone and sharing are off.")
        else:
            self.idle("Type a task or tap the microphone to speak.")

    def close(self, *_):
        if self.dictation:
            self.closing = True
            self.dictation.set()
            return True
        if self.requesting:
            self.closing = True
            self.requesting.closed.set()
            return True
        if self.grant:
            self.end_access()
        if self.job:
            self.closing = True
            self.stop_job()
            return True
        if self.current:
            self.closing = True
            self.cancel()
            return True
        return False

    def update(self, run, event, value):
        if self.current is not run:
            return False
        if event in ("review", "off", "confirmed"):
            if self.closing:
                run.session.close()
                self.current = None
                self.window.close()
                return False
            if event == "confirmed":
                if not run.confirmed_task or run.session.closed.is_set():
                    run.session.close()
                    self.idle("Request cancelled.")
                    return False
                self.grant = run.session
                self.start_job(value, voice=run)
                return False
            else:
                self.idle(value if event == "off" else
                      "Review before sending this text to Codex. Its normal account limits apply. "
                      "Voice and screen sharing are off. Codex can request a new screen session.")
            if event == "review" and run.review:
                self.text_panel.set_visible(False)
                self.inputs.set_visible(False)
                self.disclosure.set_visible(False)
                self.tray.set_visible(True)
                self.title.set_text("Review your task")
                self.footer.set_text("Microphone and sharing are off")
                self.task.set_text(value)
                self.task.set_visible(True)
                self.primary.set_sensitive(True)
                self.primary.set_label("Send to Codex")
                self.secondary.set_label("Discard")
                self.window.present()
            return False
        if run.session.closed.is_set():
            return False
        if event == "permission":
            self.indicate("Connecting…")
            self.state.set_text("Waiting for Ubuntu")
            self.message.set_text(value)
        elif event == "meter":
            peak, partial = value
            self.meter.set_value(peak)
            for bar, height in self.bars:
                bar.set_size_request(7, int(height * (0.65 + peak)))
            self.heard.set_text(partial.replace("[unk]", "…") or "Listening for speech…")
        else:
            self.indicate({"task_preview": "Say confirm", "preview": "Say confirm",
                           "paused": "Paused", "action": topbar.LOCAL.get(value, "Command sent"),
                           "dictate": "Dictating…",
                           "show": "Listening…"}.get(event, "Listening…"))
            paused = event == "paused"
            self.title.set_text("Paused" if paused else "Listening…")
            self.resume_visible = paused
            self.meter.set_visible(not paused)
            self.heard.set_visible(not paused)
            self.state.set_text("Paused" if paused else "Mic on  •  English")
            self.primary.set_label("Resume microphone" if paused else "Pause")
            self.primary.set_sensitive(True)
            if event in ("preview", "task_preview", "dictate", "show"):
                self.window.present()
            if event == "task_preview":
                value = f"Send to Codex? “{value}”  Say “confirm” or “cancel” within 20 seconds."
            elif event == "preview":
                site = "YouTube" if run.request and run.request.kind == "search youtube" else "Google"
                value = f"Search {site} for “{value}”? Say “confirm” or “cancel”."
            elif event == "dictate":
                value = ("Say your task now. Review it before sending to Codex." if value == "ask codex"
                         else "Say your search now, then wait for the preview.")
            elif event == "action":
                value = "Command sent  •  " + value
                GLib.timeout_add(1800, self.after_action, run, value)
            self.message.set_text(value)
        return False

    def after_action(self, run, message):
        if self.current is run and self.message.get_text() == message:
            self.indicate("Listening…")
        return False


def main():
    GLib.set_application_name("OpenSky")
    GLib.set_prgname("opensky")
    app = Gtk.Application(application_id="org.opensky.Voice")
    def show(application):
        if not application.get_windows():
            application.panel = Panel(application)
            panel = application.panel
            panel.bar = topbar.TopBar(panel.window.present, panel.bar_stop)
            application.connect("shutdown", lambda *_: panel.bar.close())
        application.panel.window.present()
    app.connect("activate", show)
    return app.run(None)


if __name__ == "__main__":
    sys.exit(main())
