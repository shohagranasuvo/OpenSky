"""Consent and live status UI for OpenSky. Automatic translation is an explicit per-user preference."""
from pathlib import Path
from contextlib import suppress
import json
import os
import signal
import subprocess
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
import theme
import topbar
import activity
import agent_door
from model_info import AUDIO_MODEL, DRIVE_MODEL, model_name, save_model, selected_model, valid_id
import speech_models
from online_voice import OnlineVoice, TRANSCRIBE, TRANSLATE
from background import Job, ShortcutJob
import elements
import fastdrive
import connection_page
import connections
import settings_window
import speech_out
from antigravity import AntigravityJob
from fastdrive import FastJob
from continuous import ContinuousVoice, control, MAX_WAIT, CORRECTION
from conversation import Conversation, wants_resume
from linux_engine import LinuxJob, MODES, ENGINE, PROVIDERS, validate
from voice_control import VoiceJob
from voice import VoiceSession, direct_request, direct_requests, microphones, pulse, replacement, scroll_command, navigation_command


def label(text, css=None):
    widget = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=44)
    if css:
        widget.add_css_class(css)
    return widget


def one_line(widget):
    """Shorten instead of wrapping, without asking the window to grow."""
    widget.set_wrap(False)
    widget.set_ellipsize(3)
    widget.set_max_width_chars(1)


def icon(name, title, callback, style="flat"):
    widget = Gtk.Button(icon_name=name, tooltip_text=title)
    widget.add_css_class(style)
    widget.connect("clicked", lambda *_: callback())
    return widget


def button(title, fn, css=None):
    widget = Gtk.Button(label=title)
    widget.connect("clicked", lambda *_: fn())
    if css:
        widget.add_css_class(css)
    return widget


MODE_NOTES = ("Uses your real mouse and keyboard. Move to take over.",
              "Explains, points and draws. You do the clicking; it never acts.",
              "Shows what it would do. Nothing is clicked.",
              "Acts in one running app while you keep working. Your pointer stays put.",
              "A scripted demo on a simulated screen. No account or microphone needed.")


def worker_of(job):
    return job.worker if isinstance(job, VoiceJob) else job


def clear_box(box):
    while child := box.get_first_child():
        box.remove(child)


def glyph(state):
    """A step's mark: done, active, waiting, failed."""
    mark = Gtk.CenterBox(width_request=18, height_request=18, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    mark.set_css_classes(["glyph", state])
    if state in ("done", "failed"):
        image = Gtk.Image.new_from_icon_name("object-select-symbolic" if state == "done" else "window-close-symbolic")
        image.set_pixel_size(9)
        mark.set_center_widget(image)
    elif state == "active":
        inner = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        inner.add_css_class("spinner")
        mark.set_center_widget(inner)
    return mark


def ago(at):
    seconds = max(0, time.time() - at)
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} m"
    return f"{int(seconds // 3600)} h" if seconds < 86400 else time.strftime("%a", time.localtime(at))


def ellipsized(picker):
    """A dropdown that shortens long names instead of widening the window."""
    def factory(in_list):
        maker = Gtk.SignalListItemFactory()

        def setup(_maker, item):
            row = Gtk.Box(spacing=8)
            words = Gtk.Label(xalign=0, ellipsize=3, hexpand=True, max_width_chars=40 if in_list else 1)
            row.append(words)
            if in_list:
                mark = Gtk.Image.new_from_icon_name("object-select-symbolic")
                item.bind_property("selected", mark, "opacity", GObject.BindingFlags.SYNC_CREATE,
                                   lambda _binding, on: 1.0 if on else 0.0)
                row.append(mark)
            item.set_child(row)

        def bind(_maker, item):
            item.get_child().get_first_child().set_text(item.get_item().get_string())
        maker.connect("setup", setup)
        maker.connect("bind", bind)
        return maker
    picker.set_factory(factory(False))
    picker.set_list_factory(factory(True))
    return picker


LANGUAGES = {"English commands": "en", "Hands-free · Original language": TRANSCRIBE,
             "Hands-free · Translate to English": TRANSLATE, "English dictation": "en",
             "বাংলা · Bengali": "bn", "Hindi": "hi", "Español": "es", "Français": "fr",
             "Deutsch": "de", "Português": "pt", "Italiano": "it", "Arabic": "ar",
             "Chinese": "zh", "Japanese": "ja", "Korean": "ko", "Russian": "ru"}


class Panel:
    def __init__(self, app):
        self.bar = None
        self.overlay = activity.Hub(app.get_dbus_connection(), self.overlay_command)
        self.agent = agent_door.Door(self, app.get_dbus_connection())   # tasks from other AI apps
        self.queued_instruction = None
        self.audio_model = ""
        self.selected_audio_model = selected_model("voice", "")
        self.selected_drive_model = selected_model("drive", DRIVE_MODEL)
        self.loading_model_choices = False
        self.online_voice_models = []
        self.last_drive_model = ""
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
        self.quitting = False                 # only Quit ends OpenSky; closing the window hides it
        self.application = app
        self.window = Gtk.ApplicationWindow(application=app, title="OpenSky")
        # However the last window goes, Settings left open must not keep OpenSky alive.
        self.window.connect("destroy", lambda *_: app.quit())
        self.window.set_icon_name("org.opensky.Voice")
        self.window.set_default_size(440, 700)
        self.window.connect("close-request", self.close_window)
        self.window.connect("notify::is-active", self.track_focus)
        self.escape_at = 0
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.escape)
        self.window.add_controller(keys)
        self.window.add_css_class("sky")
        self.theme = theme.apply(self.window.get_display())
        self.syncing_live = False
        self.unfinished = None                # (task, steps) of the last failed or interrupted task
        self.build()
        connections.SignIn.listeners.append(self.show_connection)
        connections.Keys.listeners.append(self.show_connection)
        connections.Antigravity.listeners.append(self.show_connection)
        connections.check_active()
        self.idle("")
        self.mode.connect("notify::selected", self.select_mode)
        self.mode.connect("notify::selected", lambda *_: self.memory.clear())
        self.mode.connect("notify::selected", lambda *_: self.overlay.mode_changed(MODES[self.mode.get_selected()]))
        self.vendor.connect("notify::selected", lambda *_: self.memory.clear())
        for field in (self.provider, self.target):
            field.connect("changed", lambda *_: self.memory.clear())
        self.select_mode()
        self.refresh()
        self.refresh_builtin_models("voice")
        self.refresh_builtin_models("drive")
        threading.Thread(target=lambda: GLib.idle_add(self.show_overlay_state, settings_window.overlay_state()),
                         daemon=True).start()

    def build(self):
        """Top to bottom: title bar, the conversation (your request, OpenSky's steps and answer, or
        recent tasks while idle), and the composer with modes, ask field and hands-free. Everything
        about setup lives in Settings."""
        vertical = Gtk.Orientation.VERTICAL
        col = Gtk.Box(orientation=vertical)
        self.window.set_child(col)

        # ---- title bar
        header = Gtk.Box(spacing=4)
        header.add_css_class("bar")
        logo = Gtk.Image.new_from_file(str(ROOT / "icons/org.opensky.Voice.svg"))
        logo.set_pixel_size(24)
        logo.set_margin_end(5)
        header.append(logo)
        name = label("OpenSky", "name")
        header.append(name)
        status = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER, margin_start=8)
        status.add_css_class("status")
        self.status_dot = Gtk.Box(valign=Gtk.Align.CENTER, width_request=7, height_request=7)
        self.status_dot.add_css_class("dot")
        status.append(self.status_dot)
        self.status_word = Gtk.Label(label="Ready")
        status.append(self.status_word)
        header.append(status)
        header.append(Gtk.Box(hexpand=True))
        self.access_settings = icon("emblem-system-symbolic", "Settings", self.open_settings)
        header.append(self.access_settings)
        header.append(icon("window-minimize-symbolic", "Minimize", self.window.minimize))
        shut = icon("window-close-symbolic", "Close window. OpenSky keeps running", self.window.close)
        shut.add_css_class("close")
        header.append(shut)
        handle = Gtk.WindowHandle()
        handle.set_child(header)
        self.window.set_titlebar(handle)

        # ---- the conversation scrolls; the composer below stays put
        body = Gtk.Box(orientation=vertical, spacing=12, margin_start=16, margin_end=16, margin_top=6, margin_bottom=10)
        self.page = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.page.set_child(body)
        self.page.get_child().set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
        col.append(self.page)
        self.sharing_row = Gtk.Box(spacing=8, visible=False)
        self.sharing_row.add_css_class("notice")
        self.sharing_row.append(self.dot("live"))
        self.sharing_text = label("Your screen is shared with OpenSky", "callout")
        self.sharing_text.set_hexpand(True)
        self.sharing_row.append(self.sharing_text)
        self.release = button("End", self.end_access, "link-button")
        self.sharing_row.append(self.release)
        body.append(self.sharing_row)

        self.overlay_notice = Gtk.Box(spacing=8, visible=False)
        self.overlay_notice.add_css_class("notice")
        self.overlay_text = label("", "callout")
        self.overlay_text.set_hexpand(True)
        self.overlay_text.set_max_width_chars(28)
        self.overlay_notice.append(self.overlay_text)
        self.overlay_fix = button("Update", self.update_overlay)
        self.overlay_fix.set_valign(Gtk.Align.CENTER)
        self.overlay_notice.append(self.overlay_fix)
        body.append(self.overlay_notice)

        self.connection_notice = connection_page.Notice(lambda: self.open_settings("models"))
        body.append(self.connection_notice)

        # ---- while idle: a greeting and recent tasks
        self.home = Gtk.Box(orientation=vertical, spacing=4, margin_top=14)
        self.home.append(label("What should OpenSky do?", "welcome"))
        hint = Gtk.Box(spacing=6, margin_top=2)
        hint.append(label("Type below, or hold", "callout"))
        self.talk_key = label("Super+Alt+Space", "keycap")
        self.talk_key.set_wrap(False)
        hint.append(self.talk_key)
        hint.append(label("and speak", "callout"))
        self.home.append(hint)
        head = Gtk.Box(margin_top=20)
        title = label("Recent", "label")
        title.set_hexpand(True)
        head.append(title)
        head.append(button("See all", lambda: self.open_settings("history"), "link-button"))
        self.home.append(head)
        self.recent_box = Gtk.Box(orientation=vertical)
        self.home.append(self.recent_box)
        body.append(self.home)

        # ---- what is happening now
        self.live_area = Gtk.Box(orientation=vertical, spacing=12)
        body.append(self.live_area)
        self.title = label("", "label")
        self.live_area.append(self.title)
        self.message = label("", "callout")
        self.message.set_wrap_mode(2)
        self.live_area.append(self.message)
        self.wave = Gtk.Box(spacing=5, halign=Gtk.Align.CENTER, height_request=44)
        self.bars = []
        for height in (8, 14, 22, 28, 20, 28, 22, 14, 8):
            bar = Gtk.Box(valign=Gtk.Align.CENTER, width_request=5, height_request=height)
            bar.add_css_class("wave")
            self.bars.append((bar, height))
            self.wave.append(bar)
        self.live_area.append(self.wave)
        self.heard = label("", "body")
        self.heard.set_wrap_mode(2)
        self.heard.set_lines(3)
        self.heard.set_ellipsize(3)
        self.live_area.append(self.heard)

        # Your request as a bubble, then OpenSky's steps and answer
        self.activity = Gtk.Box(orientation=vertical, spacing=14)
        self.command_label = label("", "bubble")
        self.command_label.set_halign(Gtk.Align.END)
        self.command_label.set_max_width_chars(34)
        self.command_label.set_wrap_mode(2)
        self.command_label.set_lines(4)
        self.command_label.set_ellipsize(3)
        self.activity.append(self.command_label)
        reply = Gtk.Box(orientation=vertical, spacing=10)
        reply.add_css_class("card")
        head = Gtk.Box(spacing=8)
        mark = Gtk.Image.new_from_file(str(ROOT / "icons/org.opensky.Voice.svg"))
        mark.set_pixel_size(18)
        head.append(mark)
        self.speaker = label("OpenSky", "label")
        self.speaker.set_hexpand(True)
        head.append(self.speaker)
        self.clock = label("", "mono")
        self.clock.set_wrap(False)
        head.append(self.clock)
        self.stop_pill = button("Stop", self.stop_job, "stop")
        self.stop_pill.set_tooltip_text("Stop the task (Ctrl+Alt+X)")
        head.append(self.stop_pill)
        reply.append(head)
        self.steps_box = Gtk.Box(orientation=vertical, spacing=2)
        reply.append(self.steps_box)
        self.log = label("", "body")
        self.log.set_wrap_mode(2)
        self.log.set_selectable(True)
        self.log.set_valign(Gtk.Align.START)
        self.scroll = Gtk.Box()               # the page scrolls, not the answer in it
        self.scroll.append(self.log)
        reply.append(self.scroll)
        controls = self.controls = Gtk.Box(spacing=8)
        self.pause_button = button("Pause", self.toggle_pause)
        self.stop_button = button("Stop", self.stop_job)
        self.copy_button = button("Copy", lambda: self.window.get_clipboard().set(self.log.get_text()))
        for control_button in (self.pause_button, self.stop_button, self.copy_button):
            controls.append(control_button)
        reply.append(controls)
        self.activity.append(reply)
        self.live_area.append(self.activity)

        # ---- one spoken request, its review, and offline voice control
        self.tray = Gtk.Box(orientation=vertical, spacing=8)
        self.tray.add_css_class("card")
        self.language = Gtk.DropDown.new_from_strings(list(LANGUAGES))
        self.language.connect("notify::selected", self.language_changed)
        self.tray.append(self.language)
        self.task = Gtk.Entry(placeholder_text="Review your task")
        self.task.connect("activate", lambda *_: self.activate())
        self.tray.append(self.task)
        self.disclosure = label("", "caption")
        self.tray.append(self.disclosure)
        self.scope = label("Desktop modes allow screen, keyboard and mouse access. OpenSky asks before sending voice tasks to Codex.", "caption")
        self.tray.append(self.scope)
        alternatives = Gtk.Box(spacing=8, homogeneous=True)
        self.desktop_only = button("Desktop only", self.request_access)
        self.quick_button = button("Quick voice", lambda: self.activate(quick=True))
        self.single_button = button("One request", self.single_online)
        for control_button in (self.desktop_only, self.quick_button, self.single_button):
            alternatives.append(control_button)
        self.tray.append(alternatives)
        actions = Gtk.Box(spacing=8, homogeneous=True)
        self.primary = button("Desktop + microphone", self.activate, "suggested-action")
        self.secondary = button("Back", self.cancel)
        actions.append(self.secondary)
        actions.append(self.primary)
        self.tray.append(actions)
        self.live_area.append(self.tray)
        self.footer = label("", "caption")
        self.live_area.append(self.footer)

        # ---- the composer
        dock = Gtk.Box(orientation=vertical, spacing=8)
        dock.add_css_class("dock")
        col.append(dock)

        # What Dry run and Background need (they use a different planner connection).
        self.options = Gtk.Box(orientation=vertical, spacing=8)
        self.options.add_css_class("card")
        self.target = Gtk.Entry()
        self.options.append(self.target)
        row = Gtk.Box(spacing=8)
        self.vendor = Gtk.DropDown.new_from_strings(["ChatGPT", "OpenAI", "Anthropic", "Gemini",
                                                    "OpenRouter", "Ollama", "LM Studio", "vLLM",
                                                    "Compatible API", "DeepSeek"])
        self.vendor.connect("notify::selected", self.change_provider)
        row.append(self.vendor)
        self.provider = Gtk.Entry(placeholder_text="Default model", hexpand=True, width_chars=8)
        self.provider.set_tooltip_text("Model name only. Never paste an API key here.")
        row.append(self.provider)
        self.options.append(row)
        row = Gtk.Box(spacing=8)
        self.model_picker = ellipsized(Gtk.DropDown.new_from_strings(["Choose an available model…"]))
        self.model_picker.set_hexpand(True)
        self.model_picker.connect("notify::selected", self.select_model)
        row.append(self.model_picker)
        self.model_refresh = button("Refresh models", self.refresh_models)
        row.append(self.model_refresh)
        self.options.append(row)
        dock.append(self.options)

        self.mode_note = label("", "caption")
        dock.append(self.mode_note)
        self.mode = Gtk.DropDown.new_from_strings(["Drive", "Guide", "Dry Run", "Background", "Offline demo"])
        self.modes = Gtk.Box(homogeneous=True, spacing=3)
        self.modes.add_css_class("segments")
        self.mode_buttons = {}
        group = None
        for index, title in ((0, "Drive"), (1, "Guide"), (2, "Dry run"), (3, "Background")):
            toggle = Gtk.ToggleButton(label=title, tooltip_text=MODE_NOTES[index])
            if group:
                toggle.set_group(group)
            group = group or toggle
            toggle.connect("toggled", lambda control, n=index: control.get_active()
                           and self.mode.get_selected() != n and self.pick_mode(n))
            self.modes.append(toggle)
            self.mode_buttons[index] = toggle
        dock.append(self.modes)

        self.ask = Gtk.Box(spacing=4)
        self.ask.add_css_class("ask")
        self.mic_button = icon("audio-input-microphone-symbolic", "Talk: click, speak, click again to send",
                               self.toggle_talk, "talk")
        self.mic_button.set_valign(Gtk.Align.CENTER)
        self.ask.append(self.mic_button)
        self.entry = Gtk.Entry(placeholder_text="Ask OpenSky to do something", hexpand=True)
        self.entry.connect("activate", lambda *_: self.submit())
        self.ask.append(self.entry)
        self.send = icon("go-up-symbolic", "Send", self.submit, "send")
        self.send.set_valign(Gtk.Align.CENTER)
        self.entry.connect("changed", lambda *_: self.show_send())
        self.ask.append(self.send)
        dock.append(self.ask)

        # ---- hands-free with its microphone
        live = Gtk.Box(spacing=10, margin_top=4)
        self.live_dot = self.dot("quiet")
        words = Gtk.Box(orientation=vertical, hexpand=True)
        title = Gtk.Box(spacing=7)
        title.append(label("Hands-free", "label"))
        title.append(self.live_dot)
        words.append(title)
        self.live_note = label("Talk while it watches and acts", "caption")
        words.append(self.live_note)
        live.append(words)
        self.live_switch = Gtk.Switch(valign=Gtk.Align.CENTER, tooltip_text="Hands-free (F8)")
        self.live_switch.update_property([Gtk.AccessibleProperty.LABEL], ["Hands-free"])
        self.live_switch.connect("notify::active", self.switch_live)
        live.append(self.live_switch)
        dock.append(live)
        self.mic_row = Gtk.Box(spacing=4)
        self.mic = ellipsized(Gtk.DropDown(hexpand=True))
        self.mic.add_css_class("quiet")
        self.mic.set_tooltip_text("Microphone OpenSky listens with")
        self.mic.connect("notify::selected", self.choose_mic)
        self.mic_row.append(self.mic)
        self.mic_row.append(icon("view-refresh-symbolic", "Look for microphones again", self.refresh))
        dock.append(self.mic_row)
        self.mic_note = label("", "caption")
        self.mic_note.set_visible(False)
        dock.append(self.mic_note)

        links = Gtk.Box()
        self.planner_link = button("", lambda: self.open_settings("models"), "link-button")
        self.planner_dot = Gtk.Box(valign=Gtk.Align.CENTER, margin_start=8)
        self.planner_dot.add_css_class("dot")
        links.append(self.planner_dot)
        links.append(self.planner_link)
        links.append(Gtk.Box(hexpand=True))
        links.append(button("Quit OpenSky", self.quit_all, "link-button"))
        dock.append(links)

        # ---- controls that live in Settings, and state other code reads. `text_panel` is
        # visible exactly while OpenSky is idle and `inputs` while the microphone may be
        # changed: they are flags with change signals, never shown.
        self.text_panel = Gtk.Box()
        self.inputs = Gtk.Box()
        self.state = label("Mic off")
        self.meter = Gtk.LevelBar(min_value=0, max_value=1)
        self.speech_line, self.drive_line = label(""), label("")
        self.redirect = Gtk.Entry()
        self.redirect_row = Gtk.Box()
        self.voice_status = label("", "caption")
        self.voice_choice = self.model_choice_row("Voice", "voice")
        self.voice_detail()
        self.drive_choice = self.model_choice_row("Model", "drive")
        self.engine_picker = Gtk.DropDown.new_from_strings(["Fast (live screen)", "Classic (Codex)"])
        self.engine_picker.set_selected(0 if fastdrive.settings()["engine"] == "fast" else 1)
        self.engine_picker.connect("notify::selected", self.set_engine)
        self.downloading = None
        self.automic = Gtk.CheckButton(label="Start hands-free when OpenSky opens")
        self.automic.set_active(permissions.auto_listen())
        self.automic.connect("toggled", self.set_automic)

        for widget in (self.text_panel, self.activity, self.tray, self.meter):
            widget.connect("notify::visible", self.layout)
        for widget in (self.title, self.message, self.footer):
            widget.connect("notify::label", self.layout)

    @staticmethod
    def dot(style):
        mark = Gtk.Box(valign=Gtk.Align.CENTER, width_request=6, height_request=6)
        mark.add_css_class("dot")
        mark.add_css_class(style)
        return mark

    def layout(self, *_):
        """Show only the parts that say something in the current state."""
        idle = self.text_panel.get_visible()
        card, tray = self.activity.get_visible(), self.tray.get_visible()
        fast = isinstance(worker_of(self.job), FastJob)
        self.title.set_visible(not idle and not card)
        heading = self.title.get_text()       # the card carries it: "Finished", "Paused", …
        self.speaker.set_text(heading if heading and heading != "Now" else "OpenSky")
        self.message.set_visible(bool(self.message.get_text()) and not (self.job and fast))
        self.wave.set_visible(self.meter.get_visible())
        self.footer.set_visible(tray and bool(self.footer.get_text()))
        self.steps_box.set_visible(bool(self.job and fast))
        self.scroll.set_visible(not (self.job and fast))
        self.stop_pill.set_visible(bool(self.job))
        self.unlock_modes()
        self.clock.set_visible(bool(self.job))
        self.copy_button.set_visible(card and not self.job)
        self.live_area.set_visible(not idle or card or tray or self.message.get_visible())
        self.home.set_visible(idle and not card and not tray)
        self.entry.set_placeholder_text("Tell it something else" if self.job else
                                        "“Continue”, or ask for something else" if self.paused_job else
                                        "Ask OpenSky to do something")

    def unlock_modes(self):
        """The mode can change whenever nothing runs, also while a result or a pause is shown."""
        busy = self.job or self.requesting or self.online_request is not None
        self.modes.set_sensitive(self.text_panel.get_visible() or not busy)

    def pick_mode(self, n):
        if not self.text_panel.get_visible():      # a result or a pause is on show: dismiss it
            self.paused_job, self.can_follow = None, False
            self.mode.set_selected(n)
            self.idle("")
        else:
            self.mode.set_selected(n)

    def show_send(self):
        self.send.set_visible(bool(self.entry.get_text().strip()) or self.mode.get_selected() == 4)

    def show_status(self, status):
        """The dot and word at the top right."""
        pending = self.overlay.pending()
        mic = self.mic_mode()
        if pending:
            word, style = "Waiting for you", "wait"
        elif self.job:
            word, style = ("Pausing", "wait") if self.job.pause.is_set() else ("Working", "live")
        elif self.requesting:
            word, style = "Connecting", "wait"
        elif mic == "listening":
            word, style = ("Hearing you" if status == "Hearing you" else "Listening"), "live"
        elif self.online_request is not None:
            word, style = "Thinking", "live"
        elif status in ("Voice error", "Check OpenSky"):
            word, style = "Check below", "bad"
        elif self.paused_job:
            word, style = "Paused", "wait"
        else:
            word, style = "Ready", "ready"
        self.unlock_modes()
        self.status_word.set_text(word)
        self.status_dot.set_css_classes(["dot", style])
        live = isinstance(self.online_request, ContinuousVoice) and not self.online_request.stop.is_set()
        self.live_dot.set_css_classes(["dot", "live" if live else "quiet"])
        self.syncing_live = True
        self.live_switch.set_active(live)
        self.syncing_live = False
        self.live_note.set_text(
            "Listening. Say “stop listening” to end." if live else
            "Talk while it works. Speech stays on this computer." if
            speech_models.is_local(speech_models.effective(self.selected_audio_model)) else
            "Talk while it works. Your voice goes to OpenAI.")
        self.mic_button.set_css_classes(["talk", "on"] if mic == "listening" else ["talk"])
        self.sharing_row.set_visible(bool(self.grant))
        self.planner_link.set_label(self.planner_name())
        self.show_connection()

    def planner_name(self):
        if fastdrive.settings()["engine"] != "fast":
            return model_name(self.selected_drive_model or DRIVE_MODEL)
        vendor, _, model = fastdrive.provider_spec(self.selected_drive_model or DRIVE_MODEL).partition(":")
        return model_name(model.rsplit("/", 1)[-1]) if model else vendor

    def show_steps(self, job, waiting=""):
        """The Now card: finished steps with a tick and their time, then the current one."""
        worker = worker_of(job)
        rows = []
        for index, (line, outcome) in enumerate(worker.lines):
            state = "done" if outcome in ("ok", "drawn") else "active" if outcome == "…" else "failed"
            seconds = worker.line_seconds.get(index)
            rows.append((state, fastdrive.step_text(line), f"{seconds:.1f} s" if seconds is not None else ""))
        rows = rows[-6:]
        if waiting:
            rows.append(("waiting", waiting, ""))
        elif not rows or rows[-1][0] != "active":
            rows.append(("active", (job.steps[-1] if job.steps else "Starting")[:80], ""))
        clear_box(self.steps_box)
        for state, words, seconds in rows:
            row = Gtk.Box(spacing=10, height_request=28)
            row.append(glyph(state))
            text = label(words, "headline" if state in ("active", "waiting") else "body")
            one_line(text)
            text.set_hexpand(True)
            row.append(text)
            took = label(seconds, "mono")
            took.set_wrap(False)
            row.append(took)
            self.steps_box.append(row)

    def show_recent(self):
        clear_box(self.recent_box)
        tasks = fastdrive.history()["tasks"][:4]
        if not tasks:
            self.recent_box.append(label("Nothing yet. Try “scroll down” or “open Files”.", "callout"))
        for task in tasks:
            row = Gtk.Box(spacing=10)
            row.append(glyph("done" if task.get("outcome") == "finished" else
                             "waiting" if task.get("outcome") == "paused" else "failed"))
            text = label(task["task"], "body")
            one_line(text)
            text.set_hexpand(True)
            row.append(text)
            row.append(label(ago(task.get("at", 0)), "caption"))
            item = Gtk.Button(child=row, tooltip_text="Use this request again")
            item.add_css_class("recent")
            item.connect("clicked", lambda _b, words=task["task"]: self.reuse(words))
            self.recent_box.append(item)

    def reuse(self, words):
        self.entry.set_text(words)
        self.entry.grab_focus()
        self.entry.set_position(-1)

    def submit(self):
        """Enter in the ask field, in any state: start a task, continue one, or redirect it."""
        text = self.entry.get_text().strip()
        if not text and self.mode.get_selected() != 4:
            return
        if wants_resume(text) and not self.job and (self.paused_job or self.unfinished):
            self.entry.set_text("")
            self.resume_last()
            return
        if self.job or self.paused_job or self.online_request is not None:
            ok, message = self.overlay_instruct(text)
            if ok:
                self.entry.set_text("")
            else:
                self.notify(message)
            return
        self.send_text()

    def resume_last(self):
        if self.paused_job:
            if self.overlay.pending():
                self.overlay.resolve("cancel", "Resumed without approval.")
            self.toggle_pause()
        elif self.unfinished:
            task, steps = self.unfinished
            self.start_job(task, steps)

    def notify(self, message):
        self.message.set_text(message)
        self.message.set_visible(bool(message))
        self.live_area.set_visible(True)

    def toggle_talk(self):
        """The microphone in the ask field: click to talk, click again to send."""
        run = self.online_request
        if isinstance(run, ContinuousVoice):
            run.stop.set()
            return
        listening = isinstance(run, OnlineVoice) and run.hold
        ok, message = self.overlay_talk("end" if listening else "start")
        if not ok:
            self.notify(message)

    def switch_live(self, switch, _param):
        if self.syncing_live:
            return
        run = self.online_request
        if not switch.get_active():
            if isinstance(run, ContinuousVoice):
                run.stop.set()
            return
        if run is None and not self.dictation and not self.current and not self.requesting:
            if self.mode.get_selected():
                self.mode.set_selected(0)
            if not self.devices:
                self.refresh()
            if self.devices:
                self.start_online(self.live_language(), hands_free=True)
        elif not isinstance(run, ContinuousVoice):
            self.notify("Finish the current voice request first.")
        self.show_status("")

    def live_language(self):
        choice = list(LANGUAGES.values())[self.language.get_selected()]
        return choice if choice in (TRANSCRIBE, TRANSLATE) else TRANSLATE

    def show_overlay_state(self, state):
        """Old shell extension with a new OpenSky: hold-to-talk and Private mode silently fail."""
        self.overlay_notice.set_visible(state in ("old", "missing"))
        self.overlay_text.set_text(
            "The floating assistant is out of date, so hold-to-talk may not work." if state == "old" else
            "Install the floating assistant for hold-to-talk and live steps on screen.")
        settings = settings_window.overlay_settings()
        if settings:
            self.talk_key.set_text(settings_window.shortcut_label((settings.get_strv("hold-to-talk") or [""])[0]))
        self.overlay_fix.set_label("Update" if state == "old" else "Install")
        return False

    def check_connection(self, words):
        """A task failed: say so at the model's name when the account or key is the reason."""
        vendor = connections.active_vendor()
        if vendor in fastdrive.KEYS:
            why = connections.problem(vendor, 400, {"error": {"message": words}})
            if why.title in ("Out of credit", "Key rejected"):
                connections.Keys.publish(vendor, why)
                return
        connections.check_active()

    def show_connection(self, *_):
        """The dot next to the model's name: can the next task be planned? A notice when it cannot."""
        check = self.connection_notice.refresh()
        self.planner_dot.set_css_classes(["dot", connection_page.DOTS.get(check.state, "")])
        self.planner_link.set_tooltip_text(f"{connections.NAMES.get(connections.active_vendor(), '')}: {check.title}. "
                                           "Click to change the account, key or model.")

    def update_overlay(self):
        self.overlay_fix.set_sensitive(False)

        def work():
            problem = settings_window.install_overlay()
            GLib.idle_add(done, problem)

        def done(problem):
            self.overlay_fix.set_sensitive(True)
            self.overlay_fix.set_visible(bool(problem))
            self.overlay_text.set_text(problem or "Updated. Log out and back in once to finish.")
            return False
        threading.Thread(target=work, daemon=True).start()

    def set_automic(self, control):
        try:
            permissions.set_auto_listen(control.get_active())
        except OSError:
            self.message.set_text("Could not save the microphone preference.")
            if control.get_active() != permissions.auto_listen():
                control.set_active(permissions.auto_listen())

    def listen_on_open(self):
        if (os.environ.get("OPENSKY_QUIET") or not self.automic.get_active() or self.closing or not self.text_panel.get_visible()
                or self.mode.get_selected() != 0):
            return False
        self.language.set_selected(2)
        self.refresh()
        if self.devices:
            self.start_online(TRANSLATE, hands_free=True)
        return False

    def track_focus(self, *_):
        if (self.window.is_active() and not self.job and self.online_request is None
                and self.current is None and not self.dictation):
            self.refresh()  # a microphone plugged in while away shows up
        if self.job and not isinstance(self.job, LinuxJob):
            worker = self.job.worker if isinstance(self.job, VoiceJob) else self.job
            if self.window.is_active():
                worker.panel_focused.set()
            else:
                worker.panel_focused.clear()

    def model_lines(self, status):
        run, job = self.online_request, self.job
        if isinstance(job, VoiceJob) and isinstance(job.voice, OnlineVoice):
            run = job.voice
        online = isinstance(run, (ContinuousVoice, OnlineVoice))
        listening = isinstance(run, ContinuousVoice) and run.ready and not run.stop.is_set()
        busy = (listening and run.processing) or (online and status in ("Translating…", "Transcribing…"))
        speech_id = model_name(self.audio_model or speech_models.effective(self.selected_audio_model) or AUDIO_MODEL)
        if not online and (self.current or isinstance(job, VoiceJob) or self.dictation):
            speech = "Speech  ·  Local Whisper + Vosk"
        elif busy:
            speech = f"Speech  ·  {speech_id}  ·  " + ("Translating" if run.mode == TRANSLATE else "Transcribing")
        elif online:
            state = "Speech detected" if listening and run.hearing else "Listening"
            speech = f"{state}  ·  {speech_id}"
        else:
            speech = f"Voice  ·  {speech_id}  ·  Idle"
        if listening:
            speech += f"  ·  {run.clips_sent} sent"
        if isinstance(job, ShortcutJob) or (not job and status in (*topbar.LOCAL.values(), "Opening app")):
            planner = "Local action  ·  No planner"
        elif isinstance(job, LinuxJob):
            vendor, _, model = job.provider.partition(":")
            planner = ("Offline demo  ·  Scripted" if job.mode == "demo" else
                       f"Planner  ·  {vendor}  ·  {valid_id(model) or 'Provider default'}")
        elif job:
            worker = job.worker if isinstance(job, VoiceJob) else job
            self.last_drive_model = worker.model
            planner = f"Drive  ·  {model_name(worker.model)}  ·  Working"
        elif self.mode.get_selected() == 4:
            planner = "Offline demo  ·  Scripted"
        elif self.mode.get_selected():
            planner = "Planner  ·  " + PROVIDERS[self.vendor.get_selected()] + "  ·  Idle"
        else:
            planner = f"Drive  ·  {model_name(self.last_drive_model or DRIVE_MODEL)}  ·  Idle"
        if self.memory.enabled and not self.mode.get_selected():
            planner += f"  ·  {len(self.memory.rows)} in memory"
        return speech, planner

    def mic_mode(self):
        run = self.online_request
        if isinstance(run, ContinuousVoice):
            return "listening" if run.ready and not run.stop.is_set() else "off"
        if run is not None and self.meter.get_visible() and not self.task.get_visible():
            return "listening"
        if self.current is not None and not self.current.session.closed.is_set():
            return "muted" if self.resume_visible else "listening"
        return "off"

    def surface(self):
        """Approval prompts appear in the overlay when one is connected; else in this window."""
        if not self.overlay.subscribers:
            self.show_window()

    def indicate(self, status=""):
        self.overlay.microphone(self.mic_mode())
        self.overlay.status(status)
        models = self.model_lines(status)
        self.speech_line.set_text(models[0])
        self.drive_line.set_text(models[1])
        self.show_status(status)
        if self.bar:
            run = self.online_request
            live = isinstance(run, ContinuousVoice) and run.ready and not run.stop.is_set()
            job = self.job
            working = job and not isinstance(job, ShortcutJob) and status in (
                *topbar.STEPS.values(), "Starting task", "Working…")
            speech = ""
            if live and (job or self.requesting):
                speech = "Hearing you" if run.hearing else "Transcribing" if run.processing else ""
            active_model = ""
            if working and not isinstance(job, LinuxJob):
                active_model = model_name(self.last_drive_model)
            elif run and (status in ("Transcribing…", "Translating…") or (live and run.processing)):
                active_model = model_name(self.audio_model) if self.audio_model else ""
            self.bar.update(status, models=models, active_model=active_model, live=live, waiting=len(run.pending) if live else 0,
                            sharing=bool(self.grant or (job and job.scope[0] == "drive")),
                            activity=topbar.goal(job.task) if working else "",
                            number=len(job.steps) if working else 0, speech=speech,
                            elapsed=int(time.monotonic() - self.started) if working else 0)

    def bar_cancel(self):
        run = self.online_request
        if isinstance(run, ContinuousVoice) and not run.stop.is_set():
            self.interrupt_voice(run, time.monotonic(), False)

    def interrupt_voice(self, run, stamp, redirect):
        run.stalled_task = None
        run.discard_before = max(stamp, run.discard_before)
        run.pending.clear()
        if self.job:
            if redirect and not self.job.cancel.is_set() and not getattr(self.job, "forget_result", False):
                self.memory.remember(self.job.scope, self.job.task,
                                     self.last_progress(self.job), interrupted=True,
                                     plan=self.job.plan, progress=self.job.steps)
            self.job.cancel.set()
        if self.requesting:
            run.replacing_access = self.requesting
            self.requesting.closed.set()
        run.transcript = run.translation = ""
        self.render_transcript(run)
        self.live_view(run, "Listening for the replacement…" if redirect else
                       "Cancelled. Listening for the next command.")
        status = "Switching tasks" if redirect else "Cancelled"
        self.indicate(status)
        GLib.timeout_add(1500, self.live_status, run, status)

    def show_window(self):
        """Bring the window back from the tray, the desktop icon or a second launch."""
        if self.quitting:
            return False
        if self.window.is_suspended() and not self.window.is_active():
            self.window.set_visible(False)    # Wayland cannot unminimize; showing it again does
        self.window.unminimize()
        self.window.present()
        # GNOME only lets a click inside an app raise its window. The tray and the desktop icon
        # are outside it, so ask the shell extension to bring this process's window forward.
        self.overlay.publish("window.raise", timeline=False, pid=os.getpid())
        self.overlay.last_key = None
        return False

    def reachable(self):
        """Whether something on screen can bring a hidden window back."""
        return bool(self.overlay.subscribers or (self.bar and self.bar.ready))

    def close_window(self, *_):
        """The window's close button. OpenSky keeps running, with its task and hands-free voice:
        the desktop icon and the tray icon stay and bring the window back. Only Quit ends it."""
        if self.quitting:
            return self.close()
        if self.reachable():
            self.window.set_visible(False)
            return True
        self.quit_all()  # no tray and no desktop icon: a hidden window would be lost
        return True

    def quit_all(self):
        """Quit: stop listening, the task, dictation and screen sharing, then exit."""
        if self.quitting:
            return False
        self.quitting = True
        # The icon and the window leave at once. Workers may need a moment to end.
        self.window.set_visible(False)
        self.overlay.closing()
        if self.bar:
            self.bar.close()
        speech_out.stop()
        if isinstance(self.online_request, ContinuousVoice):
            self.online_request.stop.set()
        if self.current is not None:
            self.current.review = ""
            self.current.confirmed_task = ""
        self.overlay.idle()
        if not self.close():  # close() stops each activity and finishes closing when it ends
            self.application.quit()
        else:
            # Never hang on a stuck worker: leave after a few seconds regardless.
            GLib.timeout_add_seconds(6, lambda: self.application.quit() or False)
        return False

    def bar_stop(self):
        if isinstance(self.online_request, ContinuousVoice):
            self.cancel()
        elif self.job:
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
        self.model_picker.set_model(Gtk.StringList.new(["Choose an available model…"]))
        self.model_picker.set_selected(0)
        self.refresh_models()

    def select_model(self, *_):
        selected = self.model_picker.get_selected()
        model = self.model_picker.get_model()
        if selected and model:
            self.provider.set_text(model.get_string(selected))

    def refresh_models(self):
        if self.vendor.get_selected() not in range(len(PROVIDERS)):
            return
        vendor = PROVIDERS[self.vendor.get_selected()]
        self.model_refresh.set_sensitive(False)
        self.model_refresh.set_label("Loading…")

        def load():
            python = ENGINE.parent / "python/bin/python3"
            script = ROOT / "model_catalog.py"
            try:
                result = subprocess.run([str(python), "-I", str(script), vendor],
                                        capture_output=True, text=True, timeout=35, check=False)
                data = json.loads(result.stdout)
                if result.returncode or not isinstance(data, list):
                    raise RuntimeError(data.get("error", "Could not load models.") if isinstance(data, dict)
                                       else "Could not load models.")
            except Exception as exc:
                data = {"error": str(exc)[:180]}
            GLib.idle_add(self.models_loaded, vendor, data)

        threading.Thread(target=load, daemon=True).start()

    def models_loaded(self, vendor, result):
        self.model_refresh.set_sensitive(True)
        self.model_refresh.set_label("Refresh models")
        if vendor != PROVIDERS[self.vendor.get_selected()]:
            return False
        if isinstance(result, list):
            values = ["Choose an available model…", *result]
            self.model_picker.set_model(Gtk.StringList.new(values))
            self.model_picker.set_selected(0)
            self.model_picker.set_tooltip_text(f"{len(result)} available models")
        else:
            self.model_picker.set_model(Gtk.StringList.new(["Choose an available model…"]))
            self.model_picker.set_selected(0)
            self.model_picker.set_tooltip_text(result.get("error", "Could not load models."))
        return False

    def model_choice_row(self, title, kind):
        row = Gtk.Box(spacing=8)
        label = Gtk.Label(label=title, xalign=0, width_chars=7)
        row.append(label)
        picker = Gtk.DropDown.new_from_strings(["Automatic"])
        picker.set_hexpand(True)
        picker.set_tooltip_text("Speech recognition model" if kind == "voice" else
                                "AI model that plans and runs Drive tasks")
        picker.connect("notify::selected", lambda *_: self.choose_model(kind, picker))
        row.append(picker)
        if kind == "voice":
            names = ["Auto language", "English", "বাংলা"]
            self.speech_language = Gtk.DropDown.new_from_strings(names)
            self.speech_language.set_tooltip_text("Spoken language. Choosing one makes on-device recognition about twice as fast.")
            current = selected_model("voice_language", "")
            self.speech_language.set_selected(("", "en", "bn").index(current) if current in ("", "en", "bn") else 0)
            self.speech_language.connect("notify::selected", self.choose_language)
            row.append(self.speech_language)
        refresh = icon("view-refresh-symbolic", "Refresh model list", lambda: self.refresh_builtin_models(kind))
        row.append(refresh)
        setattr(self, f"{kind}_model_picker", picker)
        setattr(self, f"{kind}_model_ids", [""])
        if kind == "voice":
            self.voice_rows([])
        return row

    def choose_language(self, *_):
        save_model("voice_language", ("", "en", "bn")[self.speech_language.get_selected()])
        if not self.downloading:
            self.voice_rows(self.online_voice_models)  # Automatic may now pick another model
        self.warm_voice()
        self.indicate()

    def voice_rows(self, online):
        """Every voice model: on-device Whisper (downloaded or not) and online audio models."""
        rows = speech_models.catalog(online)
        best = speech_models.effective("")
        auto = "Automatic · " + (model_name(best) if best else "online speech")
        picker = self.voice_model_picker
        self.voice_model_ids = ["", *(r[0] for r in rows)]
        self.voice_model_ready = [True, *(r[3] for r in rows)]
        self.loading_model_choices = True
        picker.set_model(Gtk.StringList.new([auto, *(r[1] for r in rows)]))
        current = self.selected_audio_model
        picker.set_selected(self.voice_model_ids.index(current) if current in self.voice_model_ids else 0)
        self.loading_model_choices = False
        self.voice_detail()

    def voice_detail(self, text=None):
        if text is None:
            choice = speech_models.effective(self.selected_audio_model)
            if speech_models.is_local(choice):
                model = speech_models.BY_ID[choice]
                text = model.note + " Audio stays on this PC."
            elif choice or self.selected_audio_model == "":
                text = "Online speech. Audio clips go to OpenAI."
            else:
                text = "Download an on-device model to use voice without an online audio model."
        self.voice_status.set_text(text)
        choice = getattr(self, "voice_choice", None)
        self.voice_status.set_visible(bool(text) and (choice is None or choice.get_visible()))

    def choose_model(self, kind, picker):
        if self.loading_model_choices:
            return
        ids = getattr(self, f"{kind}_model_ids", None)
        index = picker.get_selected()
        model = picker.get_model()
        if model is None or index >= model.get_n_items():
            return
        if ids and index < len(ids):
            value = ids[index]
        else:
            value = "" if index == 0 else model.get_string(index)
        if kind == "voice" and speech_models.is_local(value) and not self.voice_model_ready[index]:
            self.download_voice(value)
            return
        save_model(kind, value)
        if kind == "voice":
            self.selected_audio_model = value
            self.voice_detail()
            self.warm_voice()
        else:
            self.selected_drive_model = value
            self.last_drive_model = value
        self.memory.clear()
        self.indicate()

    def warm_voice(self):
        choice = speech_models.effective(self.selected_audio_model)
        if speech_models.is_local(choice):
            def load():
                try:
                    speech_models.LocalTranscriber(choice).warm()
                except Exception:
                    pass
            threading.Thread(target=load, daemon=True, name="opensky-voice-warm").start()

    def download_voice(self, model_id):
        if self.downloading:
            self.voice_rows(self.online_voice_models)
            return
        model = speech_models.BY_ID[model_id]
        cancel = threading.Event()
        self.downloading = cancel
        self.voice_model_picker.set_sensitive(False)
        self.voice_detail(f"Downloading {model.label}… 0%")

        def progress(done, total):
            GLib.idle_add(self.voice_detail, f"Downloading {model.label}… {100 * done // total}%  "
                                             f"({done // 1048576} of {total // 1048576} MB)")

        def work():
            error = ""
            try:
                speech_models.install(model_id, progress, cancel.is_set)
            except Exception as exc:
                error = str(exc)[:200] or "Download failed."
            GLib.idle_add(self.voice_downloaded, model_id, error)

        threading.Thread(target=work, daemon=True, name="opensky-voice-download").start()

    def voice_downloaded(self, model_id, error):
        self.downloading = None
        self.voice_model_picker.set_sensitive(True)
        if not error:
            save_model("voice", model_id)
            self.selected_audio_model = model_id
        self.voice_rows(self.online_voice_models)
        if error:
            self.voice_detail("Download failed: " + error)
        else:
            self.warm_voice()
            self.indicate()
        return False

    def refresh_builtin_models(self, kind):
        capability = "audio" if kind == "voice" else "drive"
        picker = getattr(self, f"{kind}_model_picker")
        picker.set_tooltip_text("Loading available models…")

        def load():
            python = Path(sys.executable)
            try:
                result = subprocess.run([str(python), "-I", str(ROOT / "model_catalog.py"),
                                         "chatgpt", capability], capture_output=True, text=True,
                                        timeout=35, check=False)
                data = json.loads(result.stdout)
                if result.returncode or not isinstance(data, list):
                    raise RuntimeError(data.get("error", "Could not load models.") if isinstance(data, dict)
                                       else "Could not load models.")
            except Exception as exc:
                data = {"error": str(exc)[:180]}
            GLib.idle_add(self.builtin_models_loaded, kind, data)

        threading.Thread(target=load, daemon=True).start()

    def builtin_models_loaded(self, kind, result):
        picker = getattr(self, f"{kind}_model_picker")
        if kind == "voice":
            # The account may list no audio model. On-device models are always offered.
            self.online_voice_models = result if isinstance(result, list) else []
            if not self.downloading:
                self.voice_rows(self.online_voice_models)
            return False
        current = self.selected_drive_model
        if isinstance(result, list):
            self.drive_model_ids = ["", *result]
            labels = ["Automatic · " + model_name(DRIVE_MODEL) if DRIVE_MODEL else "Automatic",
                      *(model_name(m) for m in result)]
            self.loading_model_choices = True
            picker.set_model(Gtk.StringList.new(labels))
            picker.set_selected(self.drive_model_ids.index(current) if current in self.drive_model_ids else 0)
            self.loading_model_choices = False
            picker.set_tooltip_text(f"{len(result)} models on your ChatGPT plan")
        else:
            picker.set_tooltip_text(result.get("error", "Could not load models."))
        return False

    def escape(self, controller, key, code, state):
        if key == Gdk.KEY_F8:
            self.live_switch.set_active(not self.live_switch.get_active())
            return True
        if key != Gdk.KEY_Escape:
            self.escape_at = 0
            return False
        now = time.monotonic()
        double = now - self.escape_at <= .7
        self.escape_at = now
        if not double:
            return False
        if isinstance(self.online_request, ContinuousVoice):
            self.cancel()
        elif self.job:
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
        if n in self.mode_buttons:
            self.mode_buttons[n].set_active(True)
        else:
            for toggle in self.mode_buttons.values():
                toggle.set_active(False)
        # Guide on the Fast engine uses the same planner as Drive, so it needs no setup here.
        fast_guide = n == 1 and fastdrive.fast()
        external = n in (1, 2, 3) and not fast_guide
        self.options.set_visible(external)
        self.target.set_placeholder_text("The running app to work in" if n == 3 else
                                         "Only this app (optional)")
        if external:
            self.refresh_models()
        self.entry.set_visible(n != 4)
        self.mic_button.set_visible(n != 4)
        if n == 4:
            self.send.set_label("Run the offline demo")
        else:
            self.send.set_icon_name("go-up-symbolic")
        self.send.set_hexpand(n == 4)
        self.show_send()
        self.mode_note.set_text(MODE_NOTES[n])
        self.message.set_text("Install this mode with ./install-engine.sh in the OpenSky folder."
                              if n and not ENGINE.is_file() else "")
        if not self.job and not self.online_request:
            self.indicate("Sharing" if self.grant else "")

    def set_engine(self, picker, _param):
        engine = "fast" if picker.get_selected() == 0 else "classic"
        try:
            fastdrive.save_settings(engine=engine)
        except (OSError, ValueError) as exc:
            self.message.set_text(str(exc))
            return
        if engine == "fast" and not fastdrive.BRAIN.available():
            self.message.set_text("Fast Drive needs the Freefall engine: run ./install-engine.sh. Classic is used until then.")
        else:
            self.message.set_text("Drive uses the " + ("Fast" if engine == "fast" else "Classic") + " engine.")

    def open_settings(self, page=None):
        """Models, Voice, Shortcuts, Privacy and Planner diagnostics (Phase 3)."""
        if getattr(self, "settings_window", None) is None:
            self.settings_window = settings_window.Settings(self, page or "models")
        self.settings_window.present(page)

    def keys_dialog(self):
        """Planner and API keys now live on the Models page of Settings."""
        self.open_settings("models")

    def permissions_dialog(self):
        dialog = Gtk.Window(title="Sharing permissions", transient_for=self.window, modal=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                      margin_top=22, margin_bottom=22, margin_start=22, margin_end=22)
        dialog.set_child(box)
        box.append(label("Remembered access", "heading"))
        box.append(label("A running task has no time limit. Between tasks, Drive keeps your shared screen for up to "
                         "5 idle minutes. Ubuntu may remember the selection across sessions. "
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
        self.state.set_text("Sharing · Mic off")
        GLib.timeout_add(400, self.check_access, session)

    def end_access(self):
        self.indicate()
        if self.grant:
            session, self.grant = self.grant, None
            session.close()
        self.state.set_text("Mic off")
        available = self.language.get_visible() and self.language.get_selected() == 0 and not self.mode.get_selected()
        self.desktop_only.set_visible(available)
        self.quick_button.set_visible(available and bool(self.devices))
        if self.activity.get_visible():
            self.footer.set_text("Sharing ended")
        self.message.set_text("Sharing ended. Saved access can be reused on your next task.")
        if isinstance(self.online_request, ContinuousVoice):
            self.live_view(self.online_request, "Screen sharing ended. Still listening.")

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
        self.idle("")
        self.requesting = session
        self.indicate("Connecting…")
        self.text_panel.set_visible(False)
        self.title.set_text("Connecting")
        self.message.set_text("Ubuntu may ask which screen to share. Pick it and allow remote control.")
        self.footer.set_text("Ctrl+Alt+X cancels the request")
        if isinstance(self.online_request, ContinuousVoice):
            self.state.set_text("Mic on")
            self.render_transcript(self.online_request)
            self.meter.set_visible(True)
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
        if error or session.expired() or self.closing:
            self.agent.refused(error)
        if self.closing:
            session.close()
            self.application.quit()
        elif isinstance(self.online_request, ContinuousVoice) and self.online_request.replacing_access is session:
            session.close()
            run = self.online_request
            run.replacing_access = None
            self.live_view(run, "Previous request cancelled. Listening…")
            self.dispatch_next(run)
        elif isinstance(self.online_request, ContinuousVoice) and (session.expired() or error or self.online_request.stop.is_set()):
            session.close()
            run = self.online_request
            run.pending.clear()
            run.discard_before = time.monotonic()
            self.live_view(run, error or "Sharing cancelled. Still listening.")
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
                self.idle("")
                self.hold_access(session)
        return False

    def start_job(self, text, history=(), voice=None):
        if self.job:
            return
        mode = MODES[self.mode.get_selected()]
        # Guide on the Fast engine draws on this screen through the overlay, like Freefall's app.
        fast_guide = mode == "guide" and fastdrive.fast()
        external = mode != "drive" and not fast_guide
        quick = navigation_command(text) if not external and not history else None
        if not external and not history:
            target = direct_requests(text)
            if target:
                self.launch_direct(target, text)
                return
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
        self.unfinished = None
        self.idle("")
        self.text_panel.set_visible(False)
        self.activity.set_visible(True)
        self.redirect_row.set_visible(False)
        self.redirect.set_text("")
        self.command_label.set_text(text)
        self.command_label.set_tooltip_text(text)
        self.log.set_text("Checking the current state…" if history else "Waiting for the first step…")
        self.title.set_text("Now")
        self.footer.set_text("Ctrl+Alt+X stops the task")
        self.pause_button.set_visible(not external)
        self.pause_button.set_label("Pause")
        self.pause_button.remove_css_class("suggested-action")
        self.pause_button.set_sensitive(True)
        self.stop_button.set_sensitive(True)
        self.stop_button.set_visible(False)   # the Stop pill at the top of the card
        self.paused_job = None
        self.can_follow = False
        def emit(kind, value):
            GLib.idle_add(self.job_event, job, kind, value)
        if external:
            job = LinuxJob(text, emit, mode, provider, target)
        elif quick:
            job = ShortcutJob(text, emit, quick, voice)
        else:
            engine = AntigravityJob if connections.active_vendor() == "antigravity" else FastJob if fastdrive.fast() else Job
            if fast_guide:
                engine = lambda task, emit, history=(): FastJob(task, emit, history, mode="guide")
            job = VoiceJob(text, emit, voice, engine) if voice else engine(text, emit, history)
        if isinstance(voice, OnlineVoice):
            voice.session = session
        if isinstance(job, VoiceJob):
            self.footer.set_text("Say “stop”, “pause” or “actually…” to change tasks")
        job.scope = (mode, provider, target) if external else (mode,)
        worker = job.worker if isinstance(job, VoiceJob) else job
        worker.desktop = session
        if not quick:
            worker.context = self.memory.hint(job.scope)
            if isinstance(worker, FastJob):
                worker.earlier = self.memory.requests(job.scope)
        self.access_settings.set_sensitive(False)
        self.job = job
        self.agent.started(job)
        if isinstance(worker, FastJob):
            self.show_steps(job)
        self.layout()
        if isinstance(self.online_request, ContinuousVoice):
            self.render_transcript(self.online_request)
        self.started = time.monotonic()
        self.overlay.task_started(text, controlling=session is not None and not external)
        self.indicate(topbar.navigation_status(quick) if quick else "Starting task")
        if not external:
            self.track_focus()
            if self.window.is_active() or (self.bar and self.bar.ready):
                self.window.minimize()
        self.subscription = subscribe_stop(self.window.get_application().get_dbus_connection(), job.cancel)
        self.tick(job)
        GLib.timeout_add(500, self.tick, job)
        threading.Thread(target=job.run, daemon=False, name="opensky-background").start()

    def tick(self, job):
        if self.job is not job:
            return False
        minutes, seconds = divmod(int(time.monotonic() - self.started), 60)
        self.clock.set_text(f"{minutes}:{seconds:02d}")
        if self.bar and self.bar.last:
            self.indicate(self.bar.last)
        listening = isinstance(job, VoiceJob) or isinstance(self.online_request, ContinuousVoice)
        mode = "Mic on" if listening else "Running"
        if isinstance(job, VoiceJob) and job.follow_until and not job.pending:
            left = max(0, int(job.follow_until - time.monotonic() + .99))
            self.state.set_text(f"Mic on  ·  {left}s left")
            return True
        self.state.set_text(f"{mode}  ·  {minutes}:{seconds:02d}")
        return True

    def job_event(self, job, kind, value):
        if job is not self.job:
            return False
        if kind == "action":
            if not job.cancel.is_set() and not job.pause.is_set():
                self.overlay.action(*value)
                if isinstance(worker_of(job), FastJob):
                    self.show_steps(job)
            return False
        if kind == "draw":
            if not job.cancel.is_set():
                self.overlay.draw(value)
            return False
        if kind == "target":
            if not job.cancel.is_set() and not job.pause.is_set():
                self.overlay.companion(*value)
            return False
        if kind == "consent":
            self.overlay.approval("access", "Allow this recipient for future tasks?", value)
            self.indicate("Review access")
            if not job.cancel.is_set():
                self.title.set_text("Allow sharing?")
                self.message.set_text("Allow this recipient for future tasks, or stop to decline.")
                self.log.set_text(value)
                self.page.get_vadjustment().set_value(0)
                self.pause_button.set_visible(True)
                self.pause_button.set_label("Allow & remember")
                self.surface()
            return False
        if kind == "follow":
            if not job.pending and not job.cancel.is_set():
                self.overlay.say(value, waiting=True)
                self.indicate("Listening…")
                self.title.set_text("Result")
                self.message.set_text("Say “now…” followed by your next task.")
                self.log.set_text(value)
                self.pause_button.set_label("Finish listening")
                self.stop_button.set_visible(False)
                self.footer.set_text("Microphone turns off after 15 seconds")
            return False
        if kind == "switching":
            if not job.cancel.is_set() and not job.pause.is_set():
                self.indicate("Switching tasks")
                self.title.set_text("Switching…")
                self.message.set_text("Waiting for the current task to stop.")
                self.log.set_text(value)
                self.page.get_vadjustment().set_value(0)
                self.stop_button.set_visible(True)
                self.footer.set_text("")
                self.pause_button.set_label("Cancel switch")
            return False
        if kind == "progress":
            if not job.cancel.is_set() and not job.pause.is_set():
                self.overlay.progress(value)
                self.indicate(topbar.navigation_status(job.action) if isinstance(job, ShortcutJob)
                              else topbar.step(value))
                worker = job.worker if isinstance(job, VoiceJob) else job
                if isinstance(worker, FastJob):
                    self.show_steps(job)
                    return False
                self.message.set_text(value[:115])
                plan = [f"{i}.  {step}" for i, step in enumerate(worker.plan, 1)]
                recent = ["•  " + step for step in job.steps[-8:]]
                self.log.set_text("\n".join((["Plan", *plan, "", "Activity"] if plan else []) + recent))
                GLib.idle_add(self.scroll_end, job)
            return False
        self.window.get_application().get_dbus_connection().signal_unsubscribe(self.subscription)
        self.job = None
        self.access_settings.set_sensitive(True)
        worker = job.worker if isinstance(job, VoiceJob) else job
        if kind in ("failed", "paused") and job.scope[0] == "drive" and not getattr(job, "forget_result", False):
            self.unfinished = (job.task, list(job.steps[-10:]) or ["Interrupted before the first step."])
        session, worker.returned = worker.returned, None
        if session:
            if self.closing or job.cancel.is_set() or session.expired():
                session.close()
            else:
                self.hold_access(session)
        if self.closing:
            self.application.quit()
            return False
        if job.cancel.is_set():
            kind, value = "stopped", "Task stopped. Completed actions were not undone."
        if kind == "replace" and job.pause.is_set():
            kind, value = "paused", "Switch cancelled."
        self.agent.ended(job, kind, value)
        if self.queued_instruction and kind != "replace":
            text, self.queued_instruction = self.queued_instruction, None
            if kind != "finished":
                self.memory.remember(job.scope, job.task, self.last_progress(job), interrupted=True)
            self.overlay.finished("stopped" if kind == "paused" else kind, value)
            self.start_job(text)
            return False
        if kind != "replace":
            self.overlay.finished("paused" if kind == "paused" else kind, value)
        if kind == "replace":
            done = job.outcome[0] == "finished"
            summary = job.outcome[1] if done else self.last_progress(job)
            self.memory.remember(job.scope, job.task, summary, interrupted=not done)
            self.record(job, "finished" if done else "replaced", summary)
            self.start_job(value, voice=job.voice)
            return False
        live = isinstance(self.online_request, ContinuousVoice)
        if kind == "finished" and not getattr(job, "forget_result", False) and (live or not isinstance(job, ShortcutJob)):
            self.memory.remember(job.scope, job.task, value, plan=worker.plan, progress=worker.steps)
        elif kind == "failed" or (live and kind == "paused"):
            # "Go to my profile" after a failed "Go to Instagram" still needs to mean Instagram.
            if not getattr(job, "forget_result", False):
                self.memory.remember(job.scope, job.task, self.last_progress(job), interrupted=True)
        self.pause_button.set_visible(True)
        if not getattr(job, "forget_result", False):
            self.record(job, kind, value)
        if live:
            run = self.online_request
            if not run.stop.is_set():
                if (kind == "finished" and isinstance(job, ShortcutJob) and self.memory.enabled
                        and not getattr(job, "forget_result", False)):
                    run.last_action = job.action
                if kind in ("failed", "paused"):
                    run.pending.clear()
                    run.discard_before = time.monotonic()
                if kind == "paused" and worker.stalled and self.memory.enabled and not getattr(job, "forget_result", False):
                    history = ["Unverified plan: " + " / ".join(worker.plan), *worker.steps[-10:]]
                    run.stalled_task = (job.task, history, time.monotonic())
                    value = "Planner timed out. Say “resume task” to check the screen and continue."
                elif kind == "paused":
                    if self.memory.enabled and not getattr(job, "forget_result", False):
                        run.stalled_task = (job.task, list(job.steps[-10:]) or ["Interrupted early."], time.monotonic())
                    value = "You took over, so I paused. Say “continue”, or ask for something else."
                elif kind == "failed" and self.memory.enabled and not getattr(job, "forget_result", False):
                    run.stalled_task = (job.task, list(job.steps[-10:]) or ["Interrupted early."], time.monotonic())
                self.live_view(run, value)
                status = {"finished": "Task ended", "failed": "Check OpenSky",
                          "stopped": "Cancelled", "paused": "Task interrupted"}.get(kind)
                if status:
                    if kind == "paused" and worker.stalled:
                        status = "Planner timed out"
                    self.indicate(status)
                    GLib.timeout_add(2400, self.live_status, run, status)
                self.dispatch_next(run)
                return False
        if kind == "failed" and "not signed in" in value:
            value = "ChatGPT is signed out, so nothing could be planned. Sign in at the top of the window, then ask again."
        if kind == "failed":
            self.check_connection(value)
        title = {"paused": "Paused", "stopped": "Stopped", "finished": "Answer",
                 "failed": "What happened"}[kind]
        self.indicate({"finished": "Task ended", "stopped": "Stopped", "paused": "Paused",
                       "failed": "Check OpenSky"}[kind])
        if kind == "finished" and value and fastdrive.settings()["speak"]:
            speech_out.say(value, on_level=lambda level: GLib.idle_add(self.overlay.speech, level) and None)
        self.title.set_text(title)
        self.message.set_text("")
        self.state.set_text("Sharing · Mic off" if self.grant else "Mic off")
        self.footer.set_text("Sharing stays connected for your next task" if self.grant else "OpenSky")
        self.log.set_text(value)
        self.page.get_vadjustment().set_value(0)
        self.pause_button.set_sensitive(True)
        self.stop_button.set_sensitive(True)
        self.can_follow = (kind == "finished" and not isinstance(job, ShortcutJob)
                           and self.memory.enabled and job.scope[0] != "demo")
        self.stop_button.set_visible(kind != "finished" or self.can_follow)
        if kind == "paused":
            self.paused_job = job
            self.redirect_row.set_visible(True)
            self.pause_button.set_label("Continue")
            self.pause_button.add_css_class("suggested-action")
            self.stop_button.set_label("Stop")
            self.footer.set_text("Sharing connected · Input paused" if self.grant else "Sharing ended. Resume only when you are ready.")
        elif self.can_follow:
            self.pause_button.set_label("Dismiss")
            self.stop_button.set_label("Forget context")
        else:
            self.pause_button.set_label("Dismiss")
            self.stop_button.set_label("Edit request")
        self.layout()
        self.show_status(self.bar.last if self.bar else "")
        self.show_recent()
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
            adj = self.page.get_vadjustment()
            adj.set_value(adj.get_upper())
        return False

    def toggle_pause(self):
        if isinstance(self.job, LinuxJob):
            self.job.accepted.set()
            self.pause_button.set_visible(False)
            self.title.set_text("Now")
            self.message.set_text("Waiting for the Linux client…")
            return
        if self.job:
            if isinstance(self.online_request, ContinuousVoice):
                self.online_request.stop.set()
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
            self.idle("")

    def stop_job(self):
        speech_out.stop()
        if self.job:
            if isinstance(self.online_request, ContinuousVoice):
                self.online_request.stop.set()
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
            self.language.set_selected(2)
        self.voice_setup(online=True)
        if self.devices:
            self.primary.grab_focus()

    def voice_setup(self, online=False):
        if not online and not self.mode.get_selected() and self.language.get_selected() in (1, 2):
            self.language.set_selected(0)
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
        self.primary.add_css_class("suggested-action")
        dictating = self.mode.get_selected() != 0 or self.language.get_selected() != 0
        self.quick_button.set_visible(not dictating and not self.grant)
        self.scope.set_visible(not dictating)
        self.desktop_only.set_visible(not dictating and not self.grant)
        self.disclosure.set_visible(not dictating)
        online = list(LANGUAGES.values())[self.language.get_selected()]
        self.single_button.set_visible(online in (TRANSCRIBE, TRANSLATE) and not self.mode.get_selected())
        if online in (TRANSCRIBE, TRANSLATE):
            self.title.set_text("Hands-free voice")
            if self.devices:
                self.message.set_text("Speak in any language for an English command." if online == TRANSLATE
                                      else "Speak naturally. Keep your words in the original language.")
            self.disclosure.set_visible(True)
            if not self.mode.get_selected():
                self.online_disclosure()
                self.primary.set_label("Start hands-free")
            else:
                self.disclosure.set_text("Sends audio clips to OpenAI using your Codex sign-in. Account limits apply.")
                self.footer.set_text("Up to 18 seconds  ·  No screen needed for transcription")
                self.primary.set_label("Start online")
            return
        self.footer.set_text("Ctrl+Alt+X stops sharing")
        self.disclosure.set_text("Quick voice opens apps and sites without confirmation or screen sharing." if not self.grant else
                                 "Supported apps, sites and shortcuts run without confirmation.")
        if dictating:
            self.title.set_text("Dictate a task")
            self.primary.set_label("Start microphone")
            if self.devices:
                self.message.set_text("One spoken request, transcribed locally. Review the text before sending.")
        else:
            self.title.set_text("Voice control")
            if self.devices:
                self.message.set_text("Wait for “Listening…” and say “Open YouTube in Brave”.")
            if not self.grant:
                self.primary.remove_css_class("suggested-action")
            self.primary.set_label("Desktop + microphone")

    def live(self):
        """Hands-free is on."""
        return isinstance(self.online_request, ContinuousVoice) and not self.online_request.stop.is_set()

    def open_for_agent(self, target, text):
        """An app or site another AI app asked for. Returns how it ended."""
        try:
            if not Session().unlocked():
                return "failed", "The screen is locked."
            target.execute()
        except (GLib.Error, RuntimeError, OSError) as exc:
            return "failed", str(exc)
        result = target.words() + (" in " + target.browser.title() if target.browser else "")
        self.memory.remember(("drive",), text, result + " requested. Verify current screen.")
        if self.live():
            self.live_view(self.online_request, result)
        else:
            self.message.set_text(result + "…")
        return "finished", result + ". Requested; the screen was not checked."

    def launch_direct(self, target, text):
        """Drive only. A launch needs neither a desktop grant nor a Codex turn."""
        try:
            if not Session().unlocked() or self.closing:
                self.idle("Launch cancelled.")
                return
            target.execute()
        except (GLib.Error, RuntimeError, OSError) as exc:
            self.idle(str(exc))
            self.entry.set_text(text)
            return
        status = topbar.LOCAL.get("Open " + target.name, "Opening app")
        result = target.words() + (" in " + target.browser.title() if target.browser else "")
        self.memory.remember(("drive",), text, result + " requested. Verify current screen.")
        self.idle(result + "…")
        if self.entry.get_text().strip() == text:
            self.entry.set_text("")
        self.indicate(status)
        def clear():
            if self.bar and self.bar.last == status and not (self.current or self.job or self.dictation):
                self.indicate("Sharing" if self.grant else "")
            return False
        GLib.timeout_add(1800, clear)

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
        if self.overlay.pending():
            self.overlay.resolve("cancel", "Request closed.")
        self.indicate("Sharing" if self.grant else "")
        self.activity.set_visible(False)
        self.current = None
        self.state.set_text("Sharing · Mic off" if self.grant else "Mic off")
        self.tray.set_visible(False)
        GLib.idle_add(self.overlay_idle)
        self.text_panel.set_visible(True)
        self.select_mode()
        self.show_recent()
        self.entry.grab_focus()
        self.message.set_text(message)
        self.inputs.set_visible(True)
        self.meter.set_visible(False)
        self.heard.set_visible(False)
        self.heard.set_text("")
        self.heard.set_tooltip_text(None)
        self.meter.set_value(0)
        for bar, height in self.bars:
            bar.set_size_request(4, height)
        self.task.set_text("")
        self.task.set_visible(False)
        self.disclosure.set_visible(True)
        self.primary.set_label("Desktop + microphone")
        self.primary.add_css_class("suggested-action")
        self.scope.set_visible(False)
        self.language.set_visible(False)
        self.desktop_only.set_visible(False)
        self.quick_button.set_visible(False)
        self.single_button.set_visible(False)
        self.secondary.set_label("Back")
        self.secondary.remove_css_class("destructive-action")

    def choose_mic(self, *_):
        """Remember the chosen input for every voice path (hands-free, quick voice, hold-to-talk)."""
        selected = self.mic.get_selected()
        if getattr(self, "refreshing_mics", False) or not 0 <= selected < len(self.devices):
            return
        device = self.devices[selected]
        with suppress(OSError):
            folder = permissions.private_dir(permissions.root())
            (folder / "microphone").write_text(device)
            (folder / "microphone").chmod(0o600)
        busy = self.online_request is not None or self.current is not None or self.dictation
        self.mic_note.set_text("Used the next time the microphone starts." if busy else "")
        self.mic_note.set_visible(bool(busy))

    def saved_mic(self):
        try:
            return (permissions.root() / "microphone").read_text().strip()
        except OSError:
            return ""

    def refresh(self):
        selected = self.mic.get_selected()
        current = self.devices[selected] if selected < len(self.devices) else None
        # The saved choice wins: a headset that was away for a while is picked again when it returns.
        wanted = (self.saved_mic(), current)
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
            names = [info[k]["description"] + (" (system default)" if k == default else "")
                     + (" (muted)" if info[k]["mute"] else "") for k in self.devices]
            self.refreshing_mics = True
            try:
                self.mic.set_model(Gtk.StringList.new(names))
                self.mic.set_selected(next((self.devices.index(name) for name in wanted if name in self.devices), 0))
            finally:
                self.refreshing_mics = False
        except (ValueError, RuntimeError) as error:
            self.devices = []
            self.mic.set_model(None)
            self.message.set_text(f"Voice unavailable — {error}")
        self.primary.set_sensitive(bool(self.devices))
        self.quick_button.set_sensitive(bool(self.devices))
        self.single_button.set_sensitive(bool(self.devices))

    def online_disclosure(self):
        if speech_models.is_local(speech_models.effective(self.selected_audio_model)):
            self.disclosure.set_text("Speech is recognized on this computer. Unclear phrases and other languages "
                                     "are sent as text to OpenAI to translate. Commands run automatically. "
                                     "Say “cancel” or “actually…” to interrupt.")
        else:
            self.disclosure.set_text("Audio clips, including background sounds and nearby voices, go to OpenAI. "
                                     "Commands run automatically. Say “cancel” or “actually…” to interrupt.")
        self.footer.set_text("Say “stop listening” or press Ctrl+Alt+X  ·  18 seconds per command")

    def live_view(self, run, message):
        if run is not self.online_request or run.stop.is_set() or self.requesting or self.job:
            return
        self.activity.set_visible(False)
        self.text_panel.set_visible(False)
        self.tray.set_visible(False)          # the hands-free switch is the control
        self.inputs.set_visible(False)
        self.language.set_visible(False)
        self.single_button.set_visible(False)
        self.primary.set_sensitive(True)
        self.primary.set_label("Finish speaking")
        self.secondary.set_label("Stop listening")
        self.secondary.add_css_class("destructive-action")
        self.online_disclosure()
        if run.mode == TRANSLATE:
            self.footer.set_text("Bangla + English  ·  Say “stop listening” or press Ctrl+Alt+X")
        self.state.set_text("Sharing · Mic on" if self.grant else "Mic on")
        self.meter.set_visible(True)
        self.title.set_text("Hearing you…" if run.hearing else "Listening…")
        self.message.set_text(message[:180])
        self.indicate("Hearing you" if run.hearing else "Listening…")

    def render_transcript(self, run):
        source, command = run.transcript, run.translation
        text = "You said “" + source[:180] + "”" if source else ""
        if text and command and source.casefold().strip(" .!?") != command.casefold().strip(" .!?"):
            text += "\n→ " + command[:180]
        self.heard.set_text(text)
        self.heard.set_tooltip_text(text or None)
        self.heard.set_visible(bool(text))

    def live_event(self, run, event, value):
        if self.online_request is not run:
            return False
        if event == "stopping":
            run.pending.clear()
            if self.job:
                self.job.cancel.set()
            if self.requesting:
                self.requesting.closed.set()
            if self.grant:
                self.end_access()
            self.state.set_text("Mic off")
            self.indicate("Stopping…")
            return False
        if event == "ended":
            self.window.get_application().get_dbus_connection().signal_unsubscribe(run.subscription)
            self.online_request = self.dictation = None
            self.overlay.microphone("off")
            self.memory.continuous = False
            if self.closing:
                self.application.quit()
            elif self.paused_job:
                self.indicate("Paused")
            elif not self.job and not self.requesting:
                self.idle(value)
                if value != "Voice control stopped. Microphone off.":
                    self.indicate("Voice error")
                    self.show_window()
            return False
        if run.stop.is_set() or self.closing:
            return False
        busy = self.job or self.requesting
        if event == "level":
            self.overlay.level(value)
            if not run.ready:
                run.ready = True
                self.overlay.microphone("listening")
                self.live_view(run, "Speak in Bangla or English. Pause briefly to send." if run.mode == TRANSLATE
                               else "Speak a command. You can keep talking while I work.")
            self.meter.set_value(value)
            return False
        if event == "model":
            self.audio_model = valid_id(value)
            self.indicate(self.bar.last if self.bar else "Listening…")
            return False
        if event == "uploaded":
            run.clips_sent += 1
            self.indicate(self.bar.last if self.bar else "Listening…")
            return False
        if event == "partial":
            if run.hearing or not run.transcript:
                self.overlay.partial(value)
                if not busy:
                    self.message.set_text("“" + value + "”")
            return False
        if event == "transcript":
            stamp, original, translated = value
            if stamp >= max(run.discard_before, run.interrupt_at) and time.monotonic() - stamp <= MAX_WAIT:
                run.transcript, run.translation = original, translated
                self.render_transcript(run)
                self.overlay.final(translated or original)
            return False
        if event == "hearing":
            run.hearing = value
            if busy:
                self.indicate(self.bar.last if self.bar else "Working…")
            elif value:
                self.title.set_text("Hearing you…")
                self.indicate("Hearing you")
            return False
        if event == "processed":
            run.processing = False
            if run.hearing and not busy:
                self.title.set_text("Hearing you…")
                self.indicate("Hearing you")
            elif self.bar:
                self.indicate(self.bar.last)
            return False
        if event == "interrupt":
            stamp, redirect = value
            if stamp >= run.discard_before:
                self.interrupt_voice(run, stamp, redirect)
            return False
        if event == "waiting":
            if not busy:
                self.live_view(run, value)
            return False
        if event == "sending":
            run.processing = True
            if busy and self.bar:
                self.indicate(self.bar.last)
            if not busy:
                self.title.set_text("Translating…" if value == TRANSLATE else "Transcribing…")
                self.message.set_text("Listening for your next command…")
                self.indicate("Mic on · Translating" if value == TRANSLATE else "Mic on · Transcribing")
            return False
        if event == "notice":
            self.live_view(run, value)
            if busy:
                self.footer.set_text("Mic on  ·  " + value[:110])
            else:
                self.overlay.warn(value)
                self.indicate("Voice error")
                GLib.timeout_add(3000, self.live_status, run, "Voice error")
            return False
        if event != "instruction":
            return False
        stamp, text = value
        if stamp < max(run.discard_before, run.interrupt_at) or time.monotonic() - stamp > MAX_WAIT:
            self.live_view(run, "Skipped an earlier request. Listening…")
            return False
        correction = CORRECTION.match(text)
        if correction:
            source = run.transcript
            self.interrupt_voice(run, stamp, True)
            run.transcript, run.translation = source, text
            text = correction[1].strip()
        action = control(text)
        if action == "ignore":
            self.live_view(run, "No clear command. Please repeat it." if not text else "Listening for a command…")
            return False
        if action == "stop":
            run.stop.set()
            return False
        if action == "models":
            answer = (f"Speech recognition uses {model_name(self.audio_model or speech_models.effective(self.selected_audio_model) or AUDIO_MODEL)}. "
                      f"Drive uses {self.planner_name()}.")
            if busy:
                self.footer.set_text(answer)
            else:
                self.live_view(run, answer)
            self.indicate("Model info" if not busy else (self.bar.last if self.bar else "Working…"))
            GLib.timeout_add(3500, self.live_status, run, "Model info")
            return False
        if action == "clear":
            run.browser = run.last_action = ""
            self.memory.clear()
            self.recent.clear()
            run.transcript = run.translation = ""
            self.render_transcript(run)
            if self.job:
                self.job.forget_result = True
            run.pending.clear()
            run.stalled_task = None
            self.live_view(run, "Recent context cleared.")
            return False
        if action == "cancel":
            self.interrupt_voice(run, stamp, False)
            return False
        if not run.transcript:
            run.transcript = run.translation = text
        self.render_transcript(run)
        if len(run.pending) >= 8:
            self.message.set_text("Task queue full. Repeat the last command later.")
            return False
        run.pending.append((stamp, text))
        if busy:
            if self.bar:
                self.indicate(self.bar.last or "Working…")
            self.footer.set_text(f"Mic on  ·  {len(run.pending)} waiting  ·  Say “cancel” to clear")
        else:
            self.dispatch_next(run)
        return False

    def dispatch_next(self, run):
        if run is not self.online_request or run.stop.is_set() or self.closing or self.job or self.requesting:
            return
        while run.pending:
            stamp, text = run.pending.pop(0)
            if time.monotonic() - stamp > MAX_WAIT or stamp < max(run.discard_before, run.interrupt_at):
                self.live_view(run, "Old command skipped. Please repeat it.")
                continue
            try:
                run.check()
                if run.stop.is_set() or stamp < run.interrupt_at:
                    return
                if not self.memory.enabled:
                    run.browser = run.last_action = ""
                words = "resume task" if wants_resume(text) else text.strip(" .!?").lower()
                stalled = getattr(run, "stalled_task", None)
                run.stalled_task = None
                if stalled and words in ("go ahead", "please go ahead", "go ahead please"):
                    words = "resume task"        # without a paused task it answers the planner's question
                if words in ("resume", "resume task", "resume the task", "continue"):
                    if stalled and self.memory.enabled and time.monotonic() - stalled[2] < 300:
                        self.start_job(*stalled[:2])
                        return
                    if stalled or words in ("resume task", "resume the task"):
                        self.live_view(run, "There is no unfinished task to continue. Say what you want done.")
                        continue
                if words in ("again", "do it again", "one more time", "repeat that"):
                    if not run.last_action:
                        self.live_view(run, "Please name the action to repeat.")
                        continue
                    text = run.last_action
                target = direct_requests(text, run.browser)
                if target:
                    target.execute()
                    if self.memory.enabled:
                        if target.browser or target.name in ("brave", "firefox"):
                            run.browser = target.browser or target.name
                        run.last_action = text
                    status = topbar.LOCAL.get("Open " + target.name, "Opening app")
                    result = target.words() + (" in " + target.browser.title() if target.browser else "")
                    self.memory.remember(("drive",), text, result + " requested. Verify current screen.")
                    self.recent.append((text, "drive · launch requested", result, 0))
                    self.recent = self.recent[-12:]
                    self.live_view(run, result)
                    self.indicate(status)
                    GLib.timeout_add(1400, self.live_status, run, status)
                    continue
                run.last_action = ""
                self.start_job(text)
                if not self.job and not self.requesting:
                    self.live_view(run, self.message.get_text())
                return
            except (RuntimeError, OSError, GLib.Error) as exc:
                self.live_view(run, str(exc))
                self.indicate("Check OpenSky")
                GLib.timeout_add(3000, self.live_status, run, "Check OpenSky")

    def live_status(self, run, status):
        if (self.online_request is run and self.bar and self.bar.last == status
                and not run.hearing and not run.processing and not run.stop.is_set() and not self.job and not self.requesting):
            self.indicate("Listening…")
        return False

    def single_online(self):
        self.start_online(list(LANGUAGES.values())[self.language.get_selected()])

    def start_online(self, mode, *, hands_free=False):
        if self.online_request is not None or self.dictation is not None or self.closing:
            return
        drive = self.mode.get_selected() == 0
        if hands_free and drive and not shortcut():
            self.message.set_text("Stop shortcut missing. Run ./install.sh to restore Ctrl+Alt+X.")
            return
        device = self.devices[self.mic.get_selected()]
        bus = self.window.get_application().get_dbus_connection()
        self.language.set_visible(False)
        self.inputs.set_visible(False)
        self.single_button.set_visible(False)
        self.primary.set_sensitive(False)
        self.primary.set_label("Finish speaking")
        if hands_free and drive:
            def live_emit(event, value):
                GLib.idle_add(self.live_event, run, event, value)
            run = self.online_request = ContinuousVoice(device, mode, live_emit, Session().unlocked,
                                                           self.selected_audio_model)
            self.dictation = run.stop
            run.subscription = subscribe_stop(bus, run.stop)
            self.memory.continuous = True
            self.online_disclosure()
            self.secondary.set_label("Stop listening")
            self.secondary.add_css_class("destructive-action")
            self.message.set_text("Starting the microphone…")
            self.indicate("Starting mic")
            threading.Thread(target=run.run, name="opensky-live-voice").start()
            return
        def emit(event, value):
            GLib.idle_add(self.online_update, run, event, value)
        run = self.online_request = OnlineVoice(device, mode, emit, Session().unlocked,
                                                 self.selected_audio_model)
        self.dictation = run.stop
        subscription = subscribe_stop(bus, run.stop)
        self.text_panel.set_visible(False)
        self.tray.set_visible(True)
        for extra in (self.scope, self.desktop_only, self.quick_button):
            extra.set_visible(False)
        self.title.set_text("Listening")
        self.secondary.set_label("Cancel")
        self.disclosure.set_text("OpenAI processes your request, spoken confirmation and voice controls.")
        self.footer.set_text("Up to 18 seconds  ·  Ctrl+Alt+X cancels")
        self.message.set_text("Starting the microphone…")
        self.indicate("Starting mic")

        def finish(spoken, target, error):
            bus.signal_unsubscribe(subscription)
            self.online_request = self.dictation = None
            if self.closing:
                self.application.quit()
                return False
            visible = self.task.get_visible()
            text = self.task.get_text().strip() if visible else run.text
            approved = run.submit.is_set() or (spoken and text == run.text)
            if run.stop.is_set() or not run.unlocked():
                self.idle("Online voice stopped. Microphone off.")
            elif target and drive and not error and not visible:
                self.launch_direct(target, text)
            elif drive and not visible and not error and scroll_command(text):
                self.start_job(text, voice=run)
            elif text and not error and ((drive and approved) or (run.submit.is_set() and self.mode.get_selected() == 1)):
                self.idle("Starting your task…")
                if spoken and not run.submit.is_set():
                    self.start_job(text, voice=run)
                else:
                    self.start_job(text)
                if not self.job and not self.requesting and not direct_request(text):
                    self.entry.set_text(text)
            else:
                self.idle(error or "Review the words, then press Enter to send.")
                if text:
                    self.entry.set_text(text)
                    self.entry.set_position(-1)
            return False

        def worker():
            spoken, error = False, ""
            target = None
            try:
                spoken, target = run.next_request(drive)
            except Exception as exc:
                error = str(exc) if isinstance(exc, RuntimeError) else "Online voice unavailable. Check Codex and the microphone."
            GLib.idle_add(finish, spoken, target, error)
        threading.Thread(target=worker, name="opensky-online-voice").start()

    def online_update(self, run, event, value):
        if self.online_request is not run or run.stop.is_set():
            return False
        if event == "model":
            self.audio_model = valid_id(value)
            self.indicate(self.bar.last if self.bar else "Transcribing…")
            return False
        if event == "listening":
            self.overlay.level(value)
            self.state.set_text("Mic on")
            self.title.set_text("Listening…")
            self.indicate("Listening…")
            self.message.set_text("Pause briefly when you finish speaking.")
            self.primary.set_label("Finish speaking")
            self.primary.set_sensitive(not run.finish.is_set())
            self.meter.set_visible(True)
            self.meter.set_value(value)
        elif event == "sending":
            self.heard.set_visible(False)
            self.meter.set_visible(False)
            self.state.set_text("Mic off")
            status = "Translating…" if value == TRANSLATE else "Transcribing…"
            self.indicate(status)
            self.title.set_text(status)
            self.message.set_text("Waiting for OpenAI. Ctrl+Alt+X cancels.")
            self.primary.set_sensitive(False)
            self.primary.set_label("Please wait")
        elif event == "preview":
            self.state.set_text("Online mic on")
            self.indicate("Say confirm")
            self.title.set_text("Review your task")
            self.message.set_text("Say “confirm” or “cancel” in English within 20 seconds. You can also edit the text and press Enter.")
            self.disclosure.set_text("OpenAI processes confirmation and follow-up audio during the task and for 15 seconds after.")
            self.footer.set_text("Run task uses text only  ·  Ctrl+Alt+X stops")
            self.primary.set_label("Run task")
            self.primary.set_sensitive(True)
            self.task.set_text(value)
            self.task.set_visible(True)
            self.overlay.approval("online_preview", f"Run “{value}”?", "You can also edit it in OpenSky.")
            self.surface()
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
                self.application.quit()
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

    def activate(self, quick=False):
        if self.online_request:
            if self.task.get_visible():
                if not self.online_request.reviewed.is_set() or not self.task.get_text().strip():
                    return
                self.online_request.submit.set()
            else:
                self.online_request.finish.set()
            self.primary.set_sensitive(False)
            return
        if self.language.get_visible():
            choice = list(LANGUAGES.values())[self.language.get_selected()]
            if choice in (TRANSCRIBE, TRANSLATE):
                self.start_online(choice, hands_free=self.mode.get_selected() == 0)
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
        if quick and (self.grant or self.mode.get_selected() != 0):
            return
        device = self.devices[self.mic.get_selected()]
        try:
            run = VoiceSession(lambda event, value: GLib.idle_add(self.update, run, event, value), device,
                               quick=quick)
        except Exception as error:
            self.message.set_text(str(error))
            return
        self.language.set_visible(False)
        run.transfer = True
        self.primary.add_css_class("suggested-action")
        run.session.remember = True
        if self.grant:
            run.session, self.grant = self.grant, None
        self.desktop_only.set_visible(False)
        self.quick_button.set_visible(False)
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
        self.secondary.set_label("Stop listening" if quick else "Stop sharing")
        if quick:
            self.footer.set_text("Apps and sites only  ·  Say “stop” or press Ctrl+Alt+X")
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
            self.idle("")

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
                self.application.quit()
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
                self.overlay.approval("text_review", f"Send “{value}” to Codex?",
                                      "Voice and screen sharing are off. Codex can request a new screen session.")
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
                self.surface()
            return False
        if run.session.closed.is_set():
            return False
        if event == "permission":
            self.indicate("Connecting…")
            self.state.set_text("Waiting for Ubuntu")
            self.message.set_text(value)
        elif event == "meter":
            peak, partial = value
            self.overlay.level(peak)
            if partial and not partial.startswith("Very low input"):
                self.overlay.partial(partial.replace("[unk]", "…"))
            self.meter.set_value(peak)
            for bar, height in self.bars:
                bar.set_size_request(4, int(height * (0.65 + peak)))
            self.heard.set_text(partial.replace("[unk]", "…") or "Listening for speech…")
        else:
            if (event == "listening" and not run.quick and self.bar and self.bar.ready
                    and self.state.get_text() == "Waiting for Ubuntu"):
                self.window.minimize()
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
            if event == "task_preview":
                self.overlay.final(value)
                self.overlay.approval("voice_preview", f"Run “{value}”?", "Say “confirm” or “cancel” within 20 seconds.")
            elif event == "preview":
                site = "YouTube" if run.request and run.request.kind == "search youtube" else "Google"
                self.overlay.approval("voice_preview", f"Search {site} for “{value}”?",
                                      "Say “confirm” or “cancel” within 20 seconds.")
            elif self.overlay.pending() and self.overlay.pending()["kind"] == "voice_preview":
                self.overlay.resolve("cancel", "Request closed.")
            if event in ("preview", "task_preview"):
                self.surface()
            elif event in ("dictate", "show"):
                self.show_window()
            if event == "task_preview":
                value = f"Send to Codex? “{value}”  Say “confirm” or “cancel” within 20 seconds."
            elif event == "preview":
                site = "YouTube" if run.request and run.request.kind == "search youtube" else "Google"
                value = f"Search {site} for “{value}”? Say “confirm” or “cancel”."
            elif event == "dictate":
                value = ("Say your task now. Review it before sending to Codex." if value == "ask codex"
                         else "Say your search now, then wait for the preview.")
            elif event == "action":
                value = topbar.LOCAL.get(value, "Command sent  •  " + value)
                GLib.timeout_add(1800, self.after_action, run, value)
            self.message.set_text(value)
        return False

    # ---- live desktop overlay ---------------------------------------------------------
    def overlay_idle(self):
        if not (self.job or self.current or self.requesting or self.paused_job or self.online_request):
            self.overlay.idle()
        return False

    def overlay_command(self, action, argument):
        """Commands from the overlay. They run the same code as this window's controls."""
        if self.closing:
            return False, "OpenSky is closing."
        if action == "show":
            self.show_window()
            return True, ""
        if action == "quit":
            GLib.idle_add(self.quit_all)  # after this call has been answered
            return True, ""
        if action in ("approve", "reject", "cancel"):
            request = self.overlay.pending(argument)
            if not request:
                return False, "That request is no longer waiting."
            return self.answer_approval(request, action)
        if action == "stop":
            if self.job or self.online_request or self.current or self.requesting or self.dictation:
                self.bar_stop()
                return True, "Stopping…"
            if self.paused_job:
                self.stop_job()
                return True, "Task stopped."
            return False, "Nothing is running."
        if action == "pause":
            if self.job and not isinstance(self.job, LinuxJob) and not self.job.pause.is_set() and not self.overlay.pending():
                self.toggle_pause()
                return True, "Pausing…"
            return False, "Nothing to pause."
        if action == "resume":
            if not self.job and self.paused_job and not self.requesting:
                if self.overlay.pending():
                    self.overlay.resolve("cancel", "Resumed without approval.")
                self.overlay.resumed()
                self.toggle_pause()
                return True, "Resuming…"
            return False, "Nothing to resume."
        if action == "instruct":
            return self.overlay_instruct(" ".join(argument.split()))
        if action in ("mic", "voice"):
            return self.overlay_mic(toggle=action == "mic")
        if action == "talk":
            return self.overlay_talk(argument)
        if action == "window":
            return elements.report_windows(argument), ""
        if action == "mode":
            return self.overlay_mode(argument)
        return False, "Unknown command."

    def answer_approval(self, request, action):
        kind, job, hub = request["kind"], self.job, self.overlay
        stale = (False, "That request is no longer waiting.")
        if kind == "access":
            if not isinstance(job, LinuxJob) or job.cancel.is_set():
                return stale
            hub.resolve(action, "Allowed." if action == "approve" else "Declined.")
            self.toggle_pause() if action == "approve" else self.stop_job()
        elif kind == "voice_preview":
            if self.current is None or self.current.session.closed.is_set():
                return stale
            hub.resolve(action, "Confirmed." if action == "approve" else "Request cancelled.")
            self.current.answer(action == "approve")
        elif kind in ("online_preview", "text_review"):
            if not self.task.get_visible():
                return stale
            if action == "approve":
                hub.resolve("approve", "Sending…")
                self.activate()
            else:
                hub.resolve(action, "Discarded.")
                self.cancel()
        else:
            return stale
        return True, ""

    def overlay_instruct(self, text):
        if not text or not text.isprintable():
            return False, "Type an instruction first."
        if len(text) > 1000:
            return False, "That instruction is too long."
        run = self.online_request
        if isinstance(run, ContinuousVoice) and not run.stop.is_set():
            self.live_event(run, "instruction", (time.monotonic(), text))
            return True, "Queued." if self.job else "Sent."
        if self.current is not None or run is not None or self.dictation or self.requesting:
            return False, "Finish the current voice request first."
        pending = self.overlay.pending()
        if pending:
            return False, "Answer the waiting request first."
        if self.job:
            if isinstance(self.job, LinuxJob) or self.job.cancel.is_set():
                return False, "Wait for the current task to stop."
            # Same as “actually…”: pause the task, keep the desktop session, then run this.
            self.queued_instruction = text
            if not self.job.pause.is_set():
                self.toggle_pause()
            return True, "Switching to your new instruction…"
        if self.paused_job:
            self.redirect.set_text(text)
            self.change_task()
            return True, "Sent."
        if self.task.get_visible():
            return False, "Finish the review in OpenSky first."
        self.entry.set_text(text)
        self.send_text()
        return True, "Sent."

    def overlay_mic(self, toggle):
        run = self.online_request
        if isinstance(run, ContinuousVoice):
            if toggle and not run.stop.is_set():
                run.stop.set()  # Same as saying “stop listening”.
                return True, "Microphone off."
            return True, "Already listening."
        if self.current is not None:
            if self.resume_visible and self.current.session.paused.is_set():
                self.activate()
                return True, "Microphone on."
            if toggle:
                self.current.pause()
                return True, "Microphone muted."
            return True, "Already listening."
        if run is not None:
            if toggle and not run.finish.is_set():
                run.finish.set()
                return True, "Finishing…"
            return False, "Voice request in progress."
        if self.dictation or self.requesting or self.task.get_visible():
            return False, "Finish the current request first."
        choice = list(LANGUAGES.values())[self.language.get_selected()]
        self.start_online(choice if choice in (TRANSCRIBE, TRANSLATE) else TRANSLATE,
                          hands_free=self.mode.get_selected() == 0)
        if self.online_request is None:
            return False, self.message.get_text() or "Voice could not start."
        return True, "Starting the microphone…"

    def run_saved(self, task, mode="drive"):
        """Run a request again from History or a routine: planned afresh on today's screen."""
        if self.job or self.requesting or self.current is not None or self.online_request is not None:
            return False, "Finish or stop the current task first."
        if mode in ("drive", "guide"):
            self.mode.set_selected(MODES.index(mode))
        self.start_job(task)
        return True, ""

    def overlay_mode(self, mode):
        """The overlay's Drive / Guide switch."""
        if mode not in ("drive", "guide"):
            return False, "Unknown mode."
        if self.job or self.online_request is not None or self.current is not None:
            return False, "Finish or stop the current task first."
        self.mode.set_selected(MODES.index(mode))
        return True, "Guide: OpenSky shows you where, and never clicks." if mode == "guide" else \
            "Drive: OpenSky does the task for you."

    def overlay_talk(self, phase):
        """Hold-to-talk from the overlay shortcut: start on press, send on release (Freefall's
        voice gesture). Pauses while holding do not end the clip; releasing submits it."""
        run = self.online_request
        if phase == "start":
            if run is not None or self.current is not None or self.dictation or self.requesting:
                return False, "Voice is already in use."
            if self.task.get_visible():
                return False, "Finish the review in OpenSky first."
            if self.job:
                return False, "A task is running. Type a new instruction or stop it first."
            choice = list(LANGUAGES.values())[self.language.get_selected()]
            self.start_online(choice if choice in (TRANSCRIBE, TRANSLATE) else TRANSLATE, hands_free=False)
            run = self.online_request
            if not isinstance(run, OnlineVoice):
                return False, self.message.get_text() or "Voice could not start."
            run.hold = True
            self.footer.set_text("Release the shortcut to send  ·  Ctrl+Alt+X cancels")
            return True, "Listening while you hold the shortcut…"
        if phase == "end":
            if isinstance(run, OnlineVoice) and run.hold and not run.finish.is_set():
                run.submit.set()  # releasing on purpose is the confirmation
                run.finish.set()
                return True, "Sending…"
            return False, "Not listening."
        return False, "Unknown talk command."

    def after_action(self, run, message):
        if self.current is run and self.message.get_text() == message:
            self.indicate("Listening…")
        return False


def start_overlay_window(hub):
    """The GTK 3 fallback overlay, only where the GNOME Shell extension cannot run."""
    if activity.backend() != "window" or hub.registration == 0:
        return None
    script = str(Path(__file__).with_name("overlay_window.py"))
    try:  # An overlay left from a moment ago reconnects instead of a second one starting.
        reply = hub.connection.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "GetConnectionUnixProcessID", GLib.Variant("(s)", ("org.opensky.Overlay",)),
            GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 500, None)
        pid = reply.unpack()[0]
        if script in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0"):
            hub.trusted_pids.add(pid)
            return None
    except (GLib.Error, OSError):
        pass
    try:
        child = subprocess.Popen(["/usr/bin/python3", "-I", script],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    except OSError:
        return None
    hub.trusted_pids.add(child.pid)
    return child


def main():
    GLib.set_application_name("OpenSky")
    GLib.set_prgname("opensky")
    app = Gtk.Application(application_id="org.opensky.Voice")
    def show(application):
        if not application.get_windows():
            application.panel = Panel(application)
            panel = application.panel
            panel.bar = topbar.TopBar(panel.show_window, panel.bar_stop, panel.bar_cancel, panel.quit_all,
                                      lambda: panel.show_window() or panel.open_settings() or False)
            panel.overlay_window = start_overlay_window(panel.overlay)
            panel.indicate()
            GLib.idle_add(panel.listen_on_open)
            if fastdrive.BRAIN.available() and not fastdrive.settings()["onboarded"]:
                GLib.idle_add(lambda: (settings_window.Onboarding(panel).present(), False)[1])
            if fastdrive.fast():
                spec = fastdrive.provider_spec(panel.selected_drive_model or DRIVE_MODEL)
                threading.Thread(target=fastdrive.warm, args=(spec,), daemon=True, name="opensky-brain").start()

            def shutdown(*_):
                panel.bar.close()
                panel.overlay.close()
                panel.agent.close()
                if panel.overlay_window and panel.overlay_window.poll() is None:
                    panel.overlay_window.terminate()
                with suppress(Exception):
                    # Give the name up now, so the capsule sees OpenSky gone before anything slower.
                    application.get_dbus_connection().call_sync(
                        "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ReleaseName",
                        GLib.Variant("(s)", ("org.opensky.Voice",)), None, Gio.DBusCallFlags.NONE, 500, None)
                    settings_window.dismiss_overlay()
                fastdrive.BRAIN.close(final=True)
            application.connect("shutdown", shutdown)
        if application.panel.quitting:
            application.relaunch = True  # opened again while the last run still winds down
        application.panel.show_window()
    app.connect("activate", show)

    def ended(*_):
        # Logging out, "kill" or Ctrl+C: the same clean exit as Quit, so no planner stays behind.
        panel = getattr(app, "panel", None)
        panel.quit_all() if panel else app.quit()
        return GLib.SOURCE_REMOVE
    try:
        from gi.repository import GLibUnix
        watch = GLibUnix.signal_add
    except (ImportError, AttributeError):     # GLib before 2.80
        watch = GLib.unix_signal_add
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        watch(GLib.PRIORITY_HIGH, number, ended)
    app.relaunch = False
    status = app.run(None)
    if app.relaunch:
        os.execv(sys.executable, [sys.executable, "-I", str(Path(__file__).resolve())])
    return status


if __name__ == "__main__":
    sys.exit(main())
