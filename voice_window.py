"""Consent and live status UI for OpenSky. Opening the window never starts capture."""
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib, Gio

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from interrupt import shortcut
from voice import VoiceSession, microphones, pulse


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


def terminal(task):
    if not shutil.which("codex"):
        raise RuntimeError("Install and sign in to Codex for AI tasks.")
    terminal_path = shutil.which("xdg-terminal-exec") or shutil.which("gnome-terminal")
    if not terminal_path:
        raise RuntimeError("Install xdg-terminal-exec or gnome-terminal for AI tasks.")
    # The reviewed request is a single argument, never a shell command or CLI flag.
    subprocess.Popen([terminal_path, "--", str(ROOT / "OpenSky"), "--task", task],
                     cwd=Path.home(), start_new_session=True)


class Panel:
    def __init__(self, app):
        self.current = None
        self.resume_visible = False
        self.closing = False
        self.window = Gtk.ApplicationWindow(application=app, title="OpenSky")
        self.window.set_default_size(520, -1)
        self.window.connect("close-request", self.close)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=13)
        for side in ("top", "bottom", "start", "end"):
            getattr(col, "set_margin_" + side)(22)
        self.window.set_child(col)
        header = Gtk.Box(spacing=12)
        icon = Gtk.Image.new_from_icon_name("audio-input-microphone-symbolic")
        icon.set_pixel_size(28)
        header.append(icon)
        header.append(label("OpenSky", "title-1"))
        self.state = label("Off", "heading")
        self.state.set_hexpand(True)
        self.state.set_xalign(1)
        header.append(self.state)
        col.append(header)
        self.message = label("")
        col.append(self.message)
        self.inputs = Gtk.Box(spacing=8)
        self.mic = Gtk.DropDown()
        self.mic.set_hexpand(True)
        self.inputs.append(self.mic)
        self.inputs.append(button("Refresh", self.refresh))
        col.append(self.inputs)
        self.meter = Gtk.LevelBar(min_value=0, max_value=1)
        col.append(self.meter)
        self.heard = label("", "dim-label")
        col.append(self.heard)
        self.task = Gtk.Entry(placeholder_text="Review the task before opening Codex")
        col.append(self.task)
        self.disclosure = label("Allow the selected microphone and one screen with keyboard and "
                                "mouse control. Audio and screen analysis stay on this device. "
                                "Nearby voices can issue commands. Hide private content first.", "dim-label")
        col.append(self.disclosure)
        actions = Gtk.Box(spacing=10, homogeneous=True)
        self.primary = button("Allow microphone & continue", self.activate, "suggested-action")
        self.secondary = button("Cancel", self.cancel)
        actions.append(self.primary)
        actions.append(self.secondary)
        col.append(actions)
        col.append(Gtk.Separator())
        col.append(label("Say “Sky” before each command", "heading"))
        for example, purpose in [
            ("Sky open calculator", "Also Files, Brave, Settings or Text Editor"),
            ("Sky switch window", "Next tab, scroll down or zoom in"),
            ("Sky search YouTube", "Speak a query, then say “Sky confirm”"),
            ("Sky ask Codex", "Dictate a task and review it first"),
            ("Sky pause  /  Sky stop", "Pause input or end both permissions"),
        ]:
            row = Gtk.Box(spacing=12)
            phrase = label(example)
            phrase.set_width_chars(20)
            row.append(phrase)
            row.append(label(purpose, "dim-label"))
            col.append(row)
        col.append(label("Ctrl+Alt+X stops sharing. Moving the mouse pauses voice control.", "caption"))
        self.idle("Choose a microphone. Ubuntu will ask you to share a screen next.")

    def idle(self, message):
        self.current = None
        self.state.set_text("Off")
        self.message.set_text(message)
        self.inputs.set_visible(True)
        self.meter.set_visible(False)
        self.heard.set_visible(False)
        self.heard.set_text("")
        self.meter.set_value(0)
        self.task.set_text("")
        self.task.set_visible(False)
        self.disclosure.set_visible(True)
        self.primary.set_label("Allow microphone & continue")
        self.secondary.set_label("Close")
        self.secondary.remove_css_class("destructive-action")
        self.refresh()

    def refresh(self):
        self.devices = []
        try:
            info = microphones()
            default = pulse("get-default-source")
            # Prefer a local mic over Bluetooth loopbacks that can route to playback.
            self.devices = sorted(info, key=lambda name: (
                name.startswith("bluez_"), name != default and not default.startswith("bluez_"),
                "digital microphone" not in info[name]["description"].lower(), name != default))
            if not self.devices:
                raise RuntimeError("No input found. Connect a microphone and press Refresh.")
            names = [info[k]["description"] + (" (muted)" if info[k]["mute"] else "")
                     for k in self.devices]
            self.mic.set_model(Gtk.StringList.new(names))
            self.mic.set_selected(0)
        except (ValueError, RuntimeError) as error:
            self.message.set_text(str(error))
            self.devices = []
            self.mic.set_model(None)
        self.primary.set_sensitive(bool(self.devices))

    def activate(self):
        if self.task.get_visible():
            task = self.task.get_text().strip()
            if task and task.isprintable():
                try:
                    terminal(task)
                except (OSError, RuntimeError) as error:
                    self.message.set_text(str(error))
                else:
                    self.idle("Codex opened in Terminal. Microphone off.")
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
        self.current = run
        self.resume_visible = False
        self.inputs.set_visible(False)
        self.disclosure.set_visible(False)
        self.state.set_text("Starting")
        self.message.set_text("Loading local speech recognition. Microphone off.")
        self.primary.set_label("Pause")
        self.primary.set_sensitive(False)
        self.secondary.set_label("Stop sharing")
        self.secondary.add_css_class("destructive-action")
        threading.Thread(target=run.run, name="opensky-voice", daemon=False).start()

    def cancel(self):
        if self.current:
            self.primary.set_sensitive(False)
            self.current.review = ""
            self.current.stop()
            self.state.set_text("Stopping")
        elif self.task.get_visible():
            self.idle("Request discarded. Microphone and sharing are off.")
        else:
            self.window.close()

    def close(self, *_):
        if self.current:
            self.closing = True
            self.cancel()
            return True
        return False

    def update(self, run, event, value):
        if self.current is not run:
            return False
        if event in ("review", "off"):
            if self.closing:
                self.current = None
                self.window.close()
                return False
            self.idle(value if event == "off" else
                      "Review before sending this text to Codex. Its normal account limits apply. "
                      "Voice and screen sharing are off. Codex can request a new screen session.")
            if event == "review" and run.review:
                self.inputs.set_visible(False)
                self.disclosure.set_visible(False)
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
            self.state.set_text("Waiting for Ubuntu")
            self.message.set_text(value)
        elif event == "meter":
            peak, partial = value
            self.meter.set_value(peak)
            self.heard.set_text(partial.replace("[unk]", "…") or "Listening for speech…")
        else:
            paused = event == "paused"
            self.resume_visible = paused
            self.meter.set_visible(not paused)
            self.heard.set_visible(not paused)
            self.state.set_text("Paused" if paused else "Mic on  •  English")
            self.primary.set_label("Resume microphone" if paused else "Pause")
            self.primary.set_sensitive(True)
            if event in ("preview", "dictate", "show"):
                self.window.present()
            if event == "preview":
                site = "YouTube" if run.request and run.request.kind == "search youtube" else "Google"
                value = f"Search {site} for “{value}”? Say “Sky confirm” or “Sky cancel”."
            elif event == "dictate":
                value = ("Say your task now. Review it before sending to Codex." if value == "ask codex"
                         else "Say your search now, then wait for the preview.")
            elif event == "action":
                value = "Command sent  •  " + value
            self.message.set_text(value)
        return False


def main():
    GLib.set_application_name("OpenSky")
    GLib.set_prgname("opensky")
    app = Gtk.Application(application_id="org.opensky.Voice")
    def show(application):
        if not application.get_windows():
            application.panel = Panel(application)
        application.panel.window.present()
    app.connect("activate", show)
    return app.run(None)


if __name__ == "__main__":
    sys.exit(main())
