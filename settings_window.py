"""Settings and first-run setup (Phase 3), after Freefall's Settings and onboarding.

Pages: Models, Voice, Shortcuts, Privacy, Planner. Keys go to the login keyring and only to
the local planner process; nothing here sends anything over the network except Codex's
own sign-in, which the user starts.
"""
import json
import shlex
import shutil
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

import fastdrive  # noqa: E402
import speech_out  # noqa: E402

EXTENSION = "opensky-activity@opensky.local"
SCHEMA = "org.gnome.shell.extensions.opensky-activity"
SHORTCUTS = (("hold-to-talk", "Hold to talk"), ("voice-input", "Start voice input"),
             ("toggle-mic", "Microphone on or off"), ("toggle-panel", "Open or close the panel"),
             ("toggle-overlay", "Show or hide the assistant"), ("stop-task", "Stop OpenSky"))
VENDOR_NAMES = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Google Gemini",
                "openrouter": "OpenRouter", "deepseek": "DeepSeek"}


def text(value, css=None, wrap=True, selectable=False):
    widget = Gtk.Label(label=value, xalign=0, wrap=wrap, selectable=selectable)
    if css:
        widget.add_css_class(css)
    return widget


def action(title, callback, css=None):
    widget = Gtk.Button(label=title)
    widget.connect("clicked", lambda *_: callback())
    if css:
        widget.add_css_class(css)
    return widget


def column(spacing=10):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


class Page(Gtk.Box):
    """A settings page. A heading starts a section: its explanation stays under the heading and
    its controls go into one card."""
    def __init__(self, title):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=4, margin_bottom=28,
                         margin_start=20, margin_end=28)
        self.add_css_class("page")
        super().append(text(title, "title-2"))
        self.title, self.card, self.fresh = title, None, False

    def append(self, widget):
        if isinstance(widget, Gtk.Label):         # an empty message takes no room
            widget.set_visible(bool(widget.get_text()))
            widget.connect("notify::label", lambda own, _p: own.set_visible(bool(own.get_text())))
        if widget.has_css_class("heading"):
            if widget.get_text() != self.title:   # the page's name is already above
                widget.set_margin_top(16)
                super().append(widget)
            self.card, self.fresh = None, True
        elif self.fresh and isinstance(widget, Gtk.Label) and not widget.get_selectable() and widget.get_text()[:1] != "•":
            widget.add_css_class("about")
            super().append(widget)
            self.fresh = False
        else:
            self.fresh = False
            if self.card is None:
                self.card = column(12)
                self.card.add_css_class("card")
                self.card.set_margin_top(4)
                super().append(self.card)
            self.card.append(widget)


def later(function, *args):
    GLib.idle_add(lambda: (function(*args), False)[1])


# ---------------------------------------------------------------- overlay shortcuts

def overlay_folder():
    return Path(GLib.get_user_data_dir()) / "gnome-shell/extensions" / EXTENSION


def overlay_state():
    """"current", "old" (updated OpenSky, older overlay installed), "missing", or "" when this
    desktop has no GNOME Shell to install it into."""
    if not shutil.which("gnome-shell"):
        return ""
    ours, installed = Path(__file__).with_name("overlay") / "gnome" / EXTENSION, overlay_folder()
    if not (installed / "extension.js").is_file():
        return "missing"
    for name in ("extension.js", "orb.js", "stylesheet.css", "opensky.svg"):
        try:
            if (ours / name).read_bytes() != (installed / name).read_bytes():
                return "old"
        except OSError:
            return "old"
    return "current"


def install_overlay():
    """Copy the overlay into GNOME Shell's folder. "" when done, else the problem in words."""
    try:
        done = subprocess.run([str(Path(__file__).with_name("overlay") / "install-extension.sh")],
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Could not update the overlay: {exc}"
    if done.returncode:
        return "Could not update the overlay: " + ((done.stderr or done.stdout).strip().splitlines() or ["unknown error"])[-1][:200]
    return ""


def overlay_settings():
    """The overlay extension's settings, from the installed copy or the one in this folder
    (same schema and path, so both edit the same values). An installed overlay older than
    OpenSky lacks newer keys, and reading a missing key makes GLib abort the whole app: such
    a schema is skipped."""
    folders = (Path(GLib.get_user_data_dir()) / "gnome-shell/extensions" / EXTENSION / "schemas",
               Path(__file__).with_name("overlay") / "gnome" / EXTENSION / "schemas")
    for folder in folders:
        if not (folder / "gschemas.compiled").is_file():
            continue
        try:
            source = Gio.SettingsSchemaSource.new_from_directory(
                str(folder), Gio.SettingsSchemaSource.get_default(), False)
        except GLib.Error:
            continue
        schema = source.lookup(SCHEMA, False)
        if schema and all(schema.has_key(key) for key, _ in SHORTCUTS):
            return Gio.Settings.new_full(schema, None, None)
    return None


def dismiss_overlay():
    """OpenSky is closing: take the capsule off the screen. Overlays up to version 1 stay up once
    the user opened them; hiding and re-allowing makes those forget it, without a new login."""
    settings = overlay_settings()
    if settings is None or not settings.get_boolean("visible"):
        return
    settings.set_boolean("visible", False)
    Gio.Settings.sync()
    time.sleep(.25)                     # two separate changes, or the shell sees none
    settings.set_boolean("visible", True)
    Gio.Settings.sync()


def app_notes():
    """Freefall's own per-app notes store, in the planner's data folder. None without the engine."""
    if fastdrive.freefall_parser(fastdrive.BRAIN.engine) is None:
        return None
    try:
        from freefall.app_notes import AppNotes
    except ImportError:
        return None
    return AppNotes.in_data_dir(fastdrive.notes_dir())


def shortcut_problem(accel):
    """None when `accel` is a usable global shortcut, else why not."""
    ok, key, mods = Gtk.accelerator_parse(accel or "")
    if not ok or not key:
        return "Use a shortcut like <Super><Alt>space."
    if not mods & (Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
        return "Add Super, Ctrl or Alt so typing never triggers it."
    return None


def shortcut_label(accel):
    ok, key, mods = Gtk.accelerator_parse(accel or "")
    return Gtk.accelerator_get_label(key, mods) if ok and key else "Off"


# ---------------------------------------------------------------- ChatGPT plan (Codex)

def codex_status(timeout=8):
    """(signed_in, words). Runs `codex login status`; never reads Codex's files."""
    codex = fastdrive.codex_binary()
    if not codex:
        return False, "Codex is not installed. Install it, or use an API key."
    try:
        done = subprocess.run([codex, "login", "status"], capture_output=True, text=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False, "Codex did not answer. Try again."
    words = (done.stdout or done.stderr).strip().splitlines()
    if done.returncode == 0:
        return True, "Signed in to ChatGPT through Codex."
    if not words or "not logged in" in words[-1].lower():
        return False, "ChatGPT is signed out."
    return False, words[-1][:160]


class SignIn:
    """One ChatGPT sign-in at a time, shared by every window.

    `codex login` signs the user out before it opens the browser, and a second one cancels the
    first. Starting one per click left three browser pages that Codex rejected and a user who
    was signed out. So: never while signed in, never twice, and the state is always shown."""
    LIMIT = 300
    process = None
    starting = False
    listeners = []
    state = ("checking", "Checking ChatGPT sign-in…")

    @classmethod
    def publish(cls, state, words):
        cls.state = (state, words)
        for listener in list(cls.listeners):
            listener(state, words)

    @classmethod
    def check(cls):
        """Look up the sign-in without changing it."""
        def work():
            signed_in, words = codex_status()
            if not cls.running():
                later(cls.publish, "in" if signed_in else "out", words)
        threading.Thread(target=work, daemon=True).start()

    @classmethod
    def running(cls):
        return cls.starting or (cls.process is not None and cls.process.poll() is None)

    @classmethod
    def start(cls):
        """Begin a sign-in unless one is open or the user already is signed in."""
        if cls.running():
            return
        codex = fastdrive.codex_binary()
        if not codex:
            cls.publish("missing", "Codex is not installed. Use an API key instead.")
            return
        cls.starting = True
        cls.publish("waiting", "Opening your browser…")

        def work():
            signed_in, words = codex_status()
            if signed_in:
                cls.starting = False
                later(cls.publish, "in", words)
                return
            try:
                cls.process = process = subprocess.Popen(
                    [codex, "login"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError as exc:
                cls.starting = False
                later(cls.publish, "out", f"Sign-in could not start: {exc}")
                return
            cls.starting = False
            later(cls.publish, "waiting", "Finish signing in on the page that just opened in your browser.")
            try:
                process.wait(timeout=cls.LIMIT)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait()
            if cls.process is not process:
                return                       # cancelled: cancel() already said so
            cls.process = None
            signed_in, words = codex_status()
            if signed_in and fastdrive.BRAIN.status()["provider"].startswith("chatgpt"):
                fastdrive.BRAIN.close()      # the next task starts a planner that is signed in
            later(cls.publish, "in" if signed_in else "out",
                  words if signed_in else "Sign-in did not finish. Try again, and use only the newest browser page.")
        threading.Thread(target=work, daemon=True).start()

    @classmethod
    def cancel(cls):
        process, cls.process = cls.process, None
        if process and process.poll() is None:
            process.terminate()
        cls.publish("out", "Sign-in cancelled.")


class SignInRow(Gtk.Box):
    """The state in words and the one button that makes sense for it."""
    def __init__(self):
        super().__init__(spacing=8)
        self.words = text("", "dim-label")
        self.words.set_hexpand(True)
        self.words.set_max_width_chars(28)
        self.append(self.words)
        self.button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.button.connect("clicked", lambda *_: SignIn.cancel() if SignIn.state[0] == "waiting" else SignIn.start())
        self.append(self.button)
        self.connect("map", lambda *_: SignIn.listeners.append(self.show) or self.show(*SignIn.state))
        self.connect("unmap", lambda *_: SignIn.listeners.remove(self.show) if self.show in SignIn.listeners else None)
        self.show(*SignIn.state)

    def show(self, state, words):
        self.words.set_text(words)
        # A second quick click must not land on Cancel: offer it only once the page had time to open.
        self.button.set_visible(state == "out")
        if state == "waiting":
            GLib.timeout_add_seconds(6, lambda: self.button.set_visible(SignIn.state[0] in ("out", "waiting")) or False)
        self.button.set_label("Cancel" if state == "waiting" else "Sign in to ChatGPT")
        (self.button.add_css_class if state == "out" else self.button.remove_css_class)("suggested-action")


class PlannerPicker:
    """Radio list of planner choices: the ChatGPT plan, Freefall's tested picks, or any
    vendor:model. Shared by the Models page and onboarding."""
    def __init__(self, engine):
        self.box = column(6)
        self.choices = fastdrive.model_choices(engine)
        current = fastdrive.settings()["provider"]
        self.buttons = []
        group = None
        matched = False
        for choice in self.choices:
            title = choice["title"] if not choice["spec"] else f"{choice['title']}  ·  {choice['spec']}"
            radio = Gtk.CheckButton(label=title)
            if group:
                radio.set_group(group)
            group = group or radio
            if choice["spec"] == current:
                radio.set_active(True)
                matched = True
            self.buttons.append(radio)
            self.box.append(radio)
            if not choice["note"].startswith("Not measured"):
                note = text(choice["note"], "dim-label")
                note.set_margin_start(28)
                self.box.append(note)
        self.other = Gtk.CheckButton(label="Another model")
        self.other.set_group(group)
        self.box.append(self.other)
        self.entry = Gtk.Entry(placeholder_text="vendor:model, e.g. anthropic:claude-sonnet-5-5")
        self.entry.set_margin_start(28)
        self.box.append(self.entry)
        if current and not matched:
            self.other.set_active(True)
            self.entry.set_text(current)
        elif not current:
            self.buttons[0].set_active(True)
        self.entry.connect("changed", lambda *_: self.other.set_active(True) if self.entry.get_text() else None)

    def spec(self):
        if self.other.get_active():
            return self.entry.get_text().strip()
        for radio, choice in zip(self.buttons, self.choices):
            if radio.get_active():
                return choice["spec"]
        return ""

    def vendor(self):
        spec = self.spec()
        return spec.split(":", 1)[0] if spec else "chatgpt"


# ---------------------------------------------------------------- settings window

class Settings:
    PAGES = (("models", "Models", "applications-science-symbolic"),
             ("voice", "Voice", "audio-input-microphone-symbolic"),
             ("shortcuts", "Shortcuts", "input-keyboard-symbolic"),
             ("notes", "App notes", "document-edit-symbolic"), ("history", "History", "document-open-recent-symbolic"),
             ("agents", "AI apps", "application-x-addon-symbolic"),
             ("privacy", "Privacy", "preferences-system-privacy-symbolic"),
             ("brain", "Planner", "computer-symbolic"))

    def __init__(self, panel, page="models"):
        self.panel = panel
        self.window = Gtk.Window(title="OpenSky settings", transient_for=panel.window,
                                 default_width=820, default_height=660)
        self.window.add_css_class("sky")
        self.hosted = []
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True, vexpand=True)
        bar = Gtk.HeaderBar()
        self.window.set_titlebar(bar)
        self.pages = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, width_request=196)
        self.pages.add_css_class("pages")
        body = Gtk.Box()
        body.append(self.pages)
        body.append(self.stack)
        self.window.set_child(body)
        builders = {"models": self.models, "voice": self.voice, "shortcuts": self.shortcuts,
                    "notes": self.notes, "history": self.history, "agents": self.agents, "privacy": self.privacy, "brain": self.brain}
        for name, title, symbol in self.PAGES:
            content = Page(title)
            builders[name](content)
            scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
            scroll.set_child(content)
            self.stack.add_titled(scroll, name, title)
            row = Gtk.Box(spacing=11)
            row.append(Gtk.Image.new_from_icon_name(symbol))
            row.append(text(title, wrap=False))
            item = Gtk.ListBoxRow(child=row)
            item.page = name
            self.pages.append(item)
        self.pages.connect("row-selected", lambda _list, row: row and self.stack.set_visible_child_name(row.page))
        self.select(page)
        self.timer = GLib.timeout_add_seconds(1, self.refresh_brain)
        self.window.connect("close-request", self.closed)
        self.refresh_brain()

    def present(self, page=None):
        if page:
            self.select(page)
        self.window.present()

    def select(self, page):
        index = [name for name, *_ in self.PAGES].index(page)
        self.pages.select_row(self.pages.get_row_at_index(index))

    def closed(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        for _page, widget in self.hosted:   # the panel keeps its pickers for next time
            widget.get_parent().remove(widget)
        self.hosted = []
        if getattr(self.panel, "settings_window", None) is self:
            self.panel.settings_window = None
        return False

    def host(self, page, name):
        """Show one of the panel's own controls here, so there is one of each."""
        widget = getattr(self.panel, name, None)
        if isinstance(widget, Gtk.Widget) and widget.get_parent() is None:
            page.append(widget)
            self.hosted.append((page, widget))

    def busy(self):
        panel = self.panel
        return bool(getattr(panel, "job", None) or getattr(panel, "requesting", False))

    # ---- Models ------------------------------------------------------------------------
    def models(self, page):
        page.append(text("Drive engine", "heading"))
        engine = Gtk.DropDown.new_from_strings(["Fast (Freefall brain, live screen)",
                                                "Classic (Codex, one screenshot per step)"])
        engine.set_selected(0 if fastdrive.settings()["engine"] == "fast" else 1)
        picker = getattr(self.panel, "engine_picker", None)
        engine.connect("notify::selected", lambda *_: picker.set_selected(engine.get_selected()) if picker
                       else fastdrive.save_settings(engine="fast" if engine.get_selected() == 0 else "classic"))
        page.append(engine)

        page.append(text("Planner", "heading"))
        page.append(text("The model that plans Fast Drive and Guide. Freefall's benchmark picks are "
                         "marked. A Claude Pro or Max plan is not an API key: Anthropic needs a key "
                         "from console.anthropic.com."))
        self.planner = PlannerPicker(fastdrive.BRAIN.engine)
        page.append(self.planner.box)
        page.append(text("Model used on the ChatGPT plan", "heading"))
        self.host(page, "drive_choice")
        page.append(SignInRow())
        SignIn.check()

        page.append(text("API keys", "heading"))
        page.append(text("Stored in your login keyring. Only the local planner process receives them."))
        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        self.key_entries, self.key_states = {}, {}
        for row_index, (vendor, name) in enumerate(VENDOR_NAMES.items()):
            grid.attach(text(name, wrap=False), 0, row_index, 1, 1)
            entry = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
            entry.set_property("placeholder-text", "Paste key to save")
            self.key_entries[vendor] = entry
            grid.attach(entry, 1, row_index, 1, 1)
            self.key_states[vendor] = text("…", "dim-label", wrap=False)
            grid.attach(self.key_states[vendor], 2, row_index, 1, 1)
            grid.attach(action("Remove", lambda v=vendor: self.remove_key(v)), 3, row_index, 1, 1)
        page.append(grid)
        self.models_info = text("")
        page.append(self.models_info)
        actions = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        actions.append(action("Run setup again", self.setup_again))
        actions.append(action("Save", self.save_models, "suggested-action"))
        page.append(actions)
        threading.Thread(target=self.show_saved_keys, daemon=True).start()

    def show_saved_keys(self):
        found = fastdrive.saved_keys(timeout=5)
        for vendor, env in fastdrive.KEYS.items():
            if vendor in self.key_states:
                later(self.key_states[vendor].set_text, "Saved" if env in found else "Not set")

    def remove_key(self, vendor):
        def work():
            with suppress(Exception):
                fastdrive.clear_key(vendor)
            fastdrive.BRAIN.forget_keys()
            later(self.key_states[vendor].set_text, "Not set")
        threading.Thread(target=work, daemon=True).start()

    def save_models(self):
        spec = self.planner.spec()
        values = {v: e.get_text() for v, e in self.key_entries.items() if e.get_text().strip()}
        vendor = self.planner.vendor()
        if vendor in VENDOR_NAMES and vendor not in values and self.key_states[vendor].get_text() != "Saved":
            self.models_info.set_text(f"Paste a {VENDOR_NAMES[vendor]} key first, or pick the ChatGPT plan.")
            return
        try:
            fastdrive.save_settings(provider=spec)
        except (OSError, ValueError) as exc:
            self.models_info.set_text(str(exc))
            return
        for entry in self.key_entries.values():
            entry.set_text("")

        def store():
            problems = []
            for name, value in values.items():
                try:
                    fastdrive.save_key(name, value)
                    later(self.key_states[name].set_text, "Saved")
                except Exception as exc:  # locked keyring, bad paste
                    problems.append(f"{VENDOR_NAMES[name]}: {exc}")
            fastdrive.BRAIN.forget_keys()
            later(self.models_info.set_text, "; ".join(problems) or "Saved. The planner restarts on the next task.")
        threading.Thread(target=store, daemon=True).start()

    def setup_again(self):
        Onboarding(self.panel).present()

    # ---- Voice -------------------------------------------------------------------------
    def voice(self, page):
        page.append(text("Listening", "heading"))
        page.append(text("The model that turns your speech into text, and the language you speak. "
                         "On-device models keep your voice on this computer."))
        self.host(page, "voice_choice")
        self.host(page, "voice_status")
        self.host(page, "automic")
        page.append(text("Spoken replies", "heading"))
        row = Gtk.Box(spacing=12)
        row.append(text("Speak OpenSky's answers aloud", wrap=False))
        self.speak = Gtk.Switch(halign=Gtk.Align.END, hexpand=True, valign=Gtk.Align.CENTER)
        self.speak.set_active(fastdrive.settings()["speak"])
        self.speak.set_sensitive(speech_out.available())
        self.speak.connect("notify::active", self.set_speak)
        row.append(self.speak)
        page.append(row)
        page.append(text("Ubuntu's speech-dispatcher reads them on this computer; OpenSky sends nothing "
                         "online for it. Off by default. Hands-free listening stays quiet so OpenSky "
                         "never hears itself." if speech_out.available() else
                         "Install speech-dispatcher (sudo apt install speech-dispatcher) to hear replies."))
        test = action("Test voice", lambda: speech_out.say("This is how OpenSky answers you."))
        test.set_halign(Gtk.Align.START)
        page.append(test)
        page.append(text("Talking to OpenSky", "heading"))
        talk = overlay_settings()
        hold = shortcut_label((talk.get_strv("hold-to-talk") or [""])[0]) if talk else "Super+Alt+Space"
        page.append(text(f"Hold {hold} in any app, speak, and let go to send. Or click the microphone in the "
                         "ask field, speak, and click it again."))
        if hasattr(self.panel, "voice_setup"):
            offline = action("Offline voice commands…", lambda: (self.window.close(), self.panel.voice_setup(),
                                                                 self.panel.window.present()))
            offline.set_halign(Gtk.Align.START)
            page.append(offline)

    def set_speak(self, switch, _param):
        try:
            fastdrive.save_settings(speak=switch.get_active())
        except (OSError, ValueError):
            return
        if not switch.get_active():
            speech_out.stop()

    # ---- Shortcuts ---------------------------------------------------------------------
    def shortcuts(self, page):
        page.append(text("Shortcuts", "heading"))
        settings = overlay_settings()
        if settings is None:
            page.append(text("Install the floating assistant (overlay/install-extension.sh) to use these shortcuts."))
            return
        page.append(text("These work in every app while the floating assistant is installed. Type a shortcut such as "
                         "<Super><Alt>space and press Enter."))
        grid = Gtk.Grid(column_spacing=10, row_spacing=8)
        self.shortcut_info = text("")
        for row_index, (key, title) in enumerate(SHORTCUTS):
            current = (settings.get_strv(key) or [""])[0]
            grid.attach(text(title, wrap=False), 0, row_index, 1, 1)
            entry = Gtk.Entry(text=current, hexpand=True)
            shown = text(shortcut_label(current), "dim-label", wrap=False)
            grid.attach(entry, 1, row_index, 1, 1)
            grid.attach(shown, 2, row_index, 1, 1)

            def apply(_entry, key=key, entry=entry, shown=shown):
                value = entry.get_text().strip()
                problem = shortcut_problem(value)
                if problem:
                    self.shortcut_info.set_text(problem)
                    return
                settings.set_strv(key, [value])
                shown.set_text(shortcut_label(value))
                self.shortcut_info.set_text("Saved. The overlay uses it right away.")

            def reset(key=key, entry=entry, shown=shown):
                settings.reset(key)
                value = (settings.get_strv(key) or [""])[0]
                entry.set_text(value)
                shown.set_text(shortcut_label(value))
            entry.connect("activate", apply)
            grid.attach(action("Reset", reset), 3, row_index, 1, 1)
        page.append(grid)
        page.append(self.shortcut_info)
        page.append(text("Ctrl+Alt+X always stops OpenSky. It is a system shortcut that ./install.sh sets."))

    # ---- App notes ---------------------------------------------------------------------
    def notes(self, page):
        page.append(text("App notes", "heading"))
        page.append(text("Short instructions the planner follows in one app only, for example "
                         "“Text Editor: write in British English”. They reach the model only while that "
                         "app is in front, never change the safety rules, and stay on this computer. Up to "
                         "10 apps, 5 notes each."))
        store = app_notes()
        if store is None:
            page.append(text("Needs the Freefall engine (./install-engine.sh)."))
            return
        row = Gtk.Box(spacing=8)
        running = sorted({w["app"] for w in __import__("elements").windows()[0] if w["app"]})
        self.note_app = Gtk.ComboBoxText.new_with_entry()
        for name in running:
            self.note_app.append_text(name)
        self.note_app.get_child().set_placeholder_text("App name, as GNOME shows it")
        self.note_line = Gtk.Entry(placeholder_text="The note", hexpand=True)
        row.append(self.note_app)
        row.append(self.note_line)
        row.append(action("Add", self.add_note, "suggested-action"))
        page.append(row)
        self.notes_info = text("")
        page.append(self.notes_info)
        self.notes_list = column(6)
        page.append(self.notes_list)
        self.show_notes()

    def show_notes(self):
        child = self.notes_list.get_first_child()
        while child:
            self.notes_list.remove(child)
            child = self.notes_list.get_first_child()
        store = app_notes()
        try:
            notes = store.all() if store else {}
        except Exception as exc:
            self.notes_info.set_text(str(exc)[:200])
            return
        if not notes:
            self.notes_list.append(text("No notes yet.", "dim-label"))
        for app, lines in notes.items():
            head = Gtk.Box(spacing=8)
            head.append(text(app, "heading", wrap=False))
            head.append(Gtk.Box(hexpand=True))
            head.append(action("Remove", lambda a=app: (store.remove(a), self.show_notes())))
            self.notes_list.append(head)
            for line in lines:
                self.notes_list.append(text(f"• {line}"))

    def add_note(self):
        store = app_notes()
        app = self.note_app.get_child().get_text().strip()
        line = self.note_line.get_text().strip()
        try:
            stored, _ = store.add(app, line)
        except Exception as exc:  # AppNotesError: limits, empty text, duplicates
            self.notes_info.set_text(str(exc)[:200])
            return
        self.note_line.set_text("")
        self.notes_info.set_text(f"Saved for {stored}. Used from the next task.")
        self.show_notes()

    # ---- History and routines ----------------------------------------------------------
    def history(self, page):
        page.append(text("Routines", "heading"))
        page.append(text("Saved requests you run by name. Each run is planned again on the current "
                         "screen, so it adapts when the app changed."))
        self.routine_list = column(6)
        page.append(self.routine_list)
        page.append(text("Recent tasks", "heading"))
        self.task_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.task_list.add_css_class("boxed-list")
        self.task_list.connect("row-selected", self.show_task)
        tasks = Gtk.ScrolledWindow(max_content_height=230, propagate_natural_height=True)
        tasks.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        tasks.set_child(self.task_list)
        page.append(tasks)
        self.task_detail = column(6)
        page.append(self.task_detail)
        buttons = Gtk.Box(spacing=8)
        self.routine_name = Gtk.Entry(placeholder_text="Routine name", hexpand=True)
        buttons.append(self.routine_name)
        buttons.append(action("Save as routine", self.save_routine))
        buttons.append(action("Run again", self.run_selected, "suggested-action"))
        buttons.append(action("Clear history", self.clear_history, "destructive-action"))
        page.append(buttons)
        self.history_info = text("")
        page.append(self.history_info)
        memory = getattr(self.panel, "memory", None)
        if memory is not None:
            context = Gtk.CheckButton(label="Let follow-ups use my recent requests (“it”, “there”, “continue”)")
            context.set_active(memory.enabled)
            context.connect("toggled", lambda control: memory.enable(control.get_active()))
            page.append(context)
        self.show_history()

    def show_history(self):
        data = fastdrive.history()
        self.tasks = data["tasks"]
        for box in (self.routine_list,):
            child = box.get_first_child()
            while child:
                box.remove(child)
                child = box.get_first_child()
        if not data["routines"]:
            self.routine_list.append(text("No routines yet. Pick a task below and save it.", "dim-label"))
        for routine in data["routines"]:
            row = Gtk.Box(spacing=8)
            name = text(f"{routine['name']}  ·  {routine['task'][:70]}", wrap=False)
            name.set_ellipsize(3)
            name.set_hexpand(True)
            row.append(name)
            row.append(action("Run", lambda r=routine: self.run(r["task"], r.get("mode", "drive"))))
            row.append(action("Delete", lambda r=routine: (fastdrive.delete_routine(r["name"]), self.show_history())))
            self.routine_list.append(row)
        self.task_list.remove_all()
        for task in self.tasks:
            when = time.strftime("%d %b %H:%M", time.localtime(task.get("at", 0)))
            title = f"{when}   {task.get('outcome', '')}   {task.get('seconds', 0)} s   {task['task'][:60]}"
            row = text(title, wrap=False)
            row.set_ellipsize(3)
            self.task_list.append(row)
        if not self.tasks:
            self.task_list.append(text("No Fast Drive tasks yet.", "dim-label"))

    def selected_task(self):
        row = self.task_list.get_selected_row()
        index = row.get_index() if row else -1
        return self.tasks[index] if 0 <= index < len(self.tasks) else None

    def show_task(self, *_):
        child = self.task_detail.get_first_child()
        while child:
            self.task_detail.remove(child)
            child = self.task_detail.get_first_child()
        task = self.selected_task()
        if not task:
            return
        self.task_detail.append(text(task["task"], "heading"))
        where = f"  ·  Private: {task['target']}" if task.get("target") else ""
        self.task_detail.append(text(f"{task.get('mode', 'drive').title()}{where}  ·  {task.get('result', '')}"))
        timings = task.get("timings") or {}
        if timings:
            self.task_detail.append(text("  ·  ".join(f"{k.replace('_', ' ')} {v} s" for k, v in timings.items()),
                                         "dim-label"))
        grid = Gtk.Grid(column_spacing=12, row_spacing=4)
        heads = ("Step", "Result") + tuple(fastdrive.CLOCK_KEYS)
        tips = {"obs": "frame age", "net": "network", "inf": "model", "disp": "dispatch",
                "app": "app response", "fb": "feedback"}
        for column_index, head in enumerate(heads):
            label = text(head, "dim-label", wrap=False)
            if head in tips:
                label.set_tooltip_text(tips[head] + " (ms)")
            grid.attach(label, column_index, 0, 1, 1)
        for row_index, step in enumerate(task.get("steps", []), 1):
            grid.attach(text(step.get("line", "")[:48], wrap=False, selectable=True), 0, row_index, 1, 1)
            grid.attach(text(step.get("outcome", ""), wrap=False), 1, row_index, 1, 1)
            clocks = step.get("clocks") or {}
            for k, key in enumerate(fastdrive.CLOCK_KEYS):
                value = clocks.get(key)
                grid.attach(text("—" if value is None else f"{value:.0f}", wrap=False), 2 + k, row_index, 1, 1)
        self.task_detail.append(grid)

    def run(self, task, mode):
        runner = getattr(self.panel, "run_saved", None)
        ok, message = runner(task, mode) if runner else (False, "Open OpenSky first.")
        self.history_info.set_text(message or "Started.")
        if ok:
            self.window.close()

    def run_selected(self):
        task = self.selected_task()
        if not task:
            self.history_info.set_text("Pick a task first.")
            return
        self.run(task["task"], task.get("mode", "drive"))

    def save_routine(self):
        task = self.selected_task()
        if not task:
            self.history_info.set_text("Pick a task first.")
            return
        try:
            fastdrive.save_routine(self.routine_name.get_text() or task["task"][:40], task["task"],
                                   task.get("mode", "drive"))
        except (OSError, ValueError) as exc:
            self.history_info.set_text(str(exc))
            return
        self.routine_name.set_text("")
        self.history_info.set_text("Routine saved.")
        self.show_history()

    def clear_history(self):
        fastdrive.clear_history()
        self.show_history()
        self.show_task()
        self.history_info.set_text("History cleared. Routines are kept.")

    # ---- AI apps -----------------------------------------------------------------------
    def agents(self, page):
        page.append(text("Let AI apps use OpenSky", "heading"))
        row = Gtk.Box(spacing=12)
        row.append(text("Claude Code, Codex and others can give OpenSky a task (MCP)", wrap=False))
        allow = Gtk.Switch(halign=Gtk.Align.END, hexpand=True, valign=Gtk.Align.CENTER)
        allow.set_active(fastdrive.settings()["agents"])
        allow.connect("notify::active", lambda switch, _p: fastdrive.save_settings(agents=switch.get_active()))
        row.append(allow)
        page.append(row)
        page.append(text("They describe a task in words and OpenSky does it on your desktop, without asking you "
                         "before a step. They can stop their own task, never yours. Move the mouse to pause, or "
                         "press Ctrl+Alt+X to stop."))
        page.append(text("Connect an app", "heading"))
        page.append(text("Copy the line for your app and run it once in a terminal, then restart that app."))
        launcher = str(Path(__file__).resolve().with_name("OpenSky"))
        self.agents_info = text("")
        for name, words in (("Claude Code", f"claude mcp add --scope user opensky -- {shlex.quote(launcher)} --mcp-app"),
                            ("Codex", f"codex mcp add opensky -- {shlex.quote(launcher)} --mcp-app"),
                            ("Other apps", json.dumps({"mcpServers": {"opensky": {
                                "command": launcher, "args": ["--mcp-app"]}}}))):
            page.append(text(name))
            line = Gtk.Box(spacing=8)
            shown = text(words, selectable=True)
            shown.set_hexpand(True)
            line.append(shown)
            line.append(action("Copy", lambda words=words, name=name: (
                self.window.get_clipboard().set(words), self.agents_info.set_text(f"Copied for {name}."))))
            page.append(line)
        page.append(self.agents_info)

    # ---- Privacy -----------------------------------------------------------------------
    def privacy(self, page):
        page.append(text("Private mode", "heading"))
        row = Gtk.Box(spacing=12)
        row.append(text("Work only in the app that is in front when a task starts", wrap=False))
        private = Gtk.Switch(halign=Gtk.Align.END, hexpand=True, valign=Gtk.Align.CENTER)
        private.set_active(fastdrive.settings()["private"])
        private.connect("notify::active", lambda switch, _p: fastdrive.save_settings(private=switch.get_active()))
        row.append(private)
        page.append(row)
        page.append(text("The planner sees only that app's windows: everything else, including windows "
                         "on top of it, is blacked out before a frame leaves this computer. Clicks land "
                         "only inside it, keys go to it only while it is in front, and no other app or "
                         "folder is opened. Needs the floating assistant (it knows where windows are)."))
        page.append(text("What leaves this computer", "heading"))
        for line in (
                "• Fast Drive and Guide: changed frames of the screen you shared, your request and the "
                "focused control's role and name go to the planner you picked (OpenAI through Codex, "
                "or the vendor of your API key). Typed text and field values are never reported.",
                "• Keys stay in your login keyring and go only to the local planner process.",
                "• The planner listens on 127.0.0.1 only and serves only this OpenSky, proven by a "
                "secret made for each run.",
                "• Your request is the permission: OpenSky does not ask before a step. Stop with Ctrl+Alt+X.",
                "• Spoken replies are made on this computer.",
                "• History keeps your requests, results, timings and the steps run (typed text only as "
                "its length) on this computer. Never screenshots."):
            page.append(text(line))
        page.append(text("Stored on this computer", "heading"))
        runs = Path(fastdrive.BRAIN.status()["runs"])
        page.append(text(f"Planner run logs: {runs}", selectable=True))
        self.privacy_info = text("")
        buttons = Gtk.Box(spacing=8)
        buttons.append(action("Delete run logs", lambda: self.delete_runs(runs)))
        buttons.append(action("Remove all API keys", self.remove_all_keys, "destructive-action"))
        if hasattr(self.panel, "permissions_dialog"):
            buttons.append(action("Sharing permissions…", self.panel.permissions_dialog))
        page.append(buttons)
        page.append(self.privacy_info)

    def delete_runs(self, runs):
        if self.busy():
            self.privacy_info.set_text("Stop the current task first.")
            return
        removed = 0
        if runs.is_dir() and not runs.is_symlink():
            for item in runs.iterdir():
                with suppress(OSError):
                    if item.is_dir() and not item.is_symlink():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                    removed += 1
        self.privacy_info.set_text(f"Deleted {removed} run log{'s' if removed != 1 else ''}.")

    def remove_all_keys(self):
        def work():
            for vendor in fastdrive.KEYS:
                with suppress(Exception):
                    fastdrive.clear_key(vendor)
            fastdrive.BRAIN.forget_keys()
            for state in getattr(self, "key_states", {}).values():
                later(state.set_text, "Not set")
            later(self.privacy_info.set_text, "All API keys removed from the keyring.")
        threading.Thread(target=work, daemon=True).start()

    # ---- Planner (brain diagnostics) ----------------------------------------------------
    def brain(self, page):
        page.append(text("Planner status", "heading"))
        grid = Gtk.Grid(column_spacing=14, row_spacing=6)
        self.brain_values = {}
        for row_index, (key, title) in enumerate((("state", "State"), ("provider", "Model"),
                                                  ("pid", "Process"), ("port", "Address"),
                                                  ("since", "Running since"), ("engine", "Engine"))):
            grid.attach(text(title, "dim-label", wrap=False), 0, row_index, 1, 1)
            self.brain_values[key] = text("…", selectable=True)
            grid.attach(self.brain_values[key], 1, row_index, 1, 1)
        page.append(grid)
        page.append(text("Recent planner output", "heading"))
        self.brain_log = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                      cursor_visible=False)
        frame = Gtk.ScrolledWindow(min_content_height=180, vexpand=True)
        frame.set_child(self.brain_log)
        page.append(frame)
        self.brain_info = text("")
        buttons = Gtk.Box(spacing=8)
        if hasattr(self.panel, "mode"):
            buttons.append(action("Offline demo", lambda: (self.panel.mode.set_selected(4), self.window.close())))
        buttons.append(action("Restart planner", self.restart_brain, "suggested-action"))
        buttons.append(action("Copy output", self.copy_log))
        buttons.append(action("Open run logs", self.open_runs))
        page.append(buttons)
        page.append(self.brain_info)

    def refresh_brain(self):
        if not hasattr(self, "brain_values"):
            return True
        status = fastdrive.BRAIN.status()
        words = ("Not installed: run ./install-engine.sh" if not status["installed"]
                 else "Running" if status["running"] else "Stopped (starts with the next task)")
        values = {"state": words, "provider": status["provider"] or "—",
                  "pid": str(status["pid"] or "—"),
                  "port": f"127.0.0.1:{status['port']}" if status["port"] else "—",
                  "since": time.strftime("%H:%M:%S", time.localtime(status["since"])) if status["since"] else "—",
                  "engine": status["engine"]}
        for key, value in values.items():
            if self.brain_values[key].get_text() != value:
                self.brain_values[key].set_text(value)
        tail = fastdrive.BRAIN.tail(4000) or "No output yet."
        buffer = self.brain_log.get_buffer()
        if buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False) != tail:
            buffer.set_text(tail)
        return True

    def restart_brain(self):
        if self.busy():
            self.brain_info.set_text("Stop the current task first.")
            return
        spec = fastdrive.provider_spec(getattr(self.panel, "selected_drive_model", "") or "")
        self.brain_info.set_text(f"Restarting {spec}…")

        def work():
            started = time.monotonic()
            try:
                fastdrive.BRAIN.restart(spec)
                later(self.brain_info.set_text, f"Planner ready in {time.monotonic() - started:.1f} s.")
            except Exception as exc:
                later(self.brain_info.set_text, str(exc)[:300])
        threading.Thread(target=work, daemon=True).start()

    def copy_log(self):
        self.window.get_clipboard().set(fastdrive.BRAIN.tail(20000) or "")
        self.brain_info.set_text("Planner output copied.")

    def open_runs(self):
        runs = Path(fastdrive.BRAIN.status()["runs"])
        runs.mkdir(mode=0o700, parents=True, exist_ok=True)
        with suppress(GLib.Error):
            Gio.AppInfo.launch_default_for_uri(runs.as_uri(), None)


# ---------------------------------------------------------------- first-run setup

class Onboarding:
    """Four steps: planner, screen sharing, microphone, a real planner check."""
    STEPS = ("model", "screen", "mic", "check")

    def __init__(self, panel):
        self.panel = panel
        self.window = Gtk.Window(title="Set up OpenSky", transient_for=panel.window, modal=True,
                                 default_width=580, default_height=600)
        self.window.add_css_class("sky")
        self.window.set_titlebar(Gtk.HeaderBar())
        outer = column(14)
        for side in ("top", "bottom", "start", "end"):
            getattr(outer, f"set_margin_{side}")(24)
        self.progress = text("", "dim-label")
        outer.append(self.progress)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, vexpand=True)
        outer.append(self.stack)
        for name in self.STEPS:
            page = column(12)
            getattr(self, f"step_{name}")(page)
            self.stack.add_named(page, name)
        nav = Gtk.Box(spacing=8)
        self.back = action("Back", lambda: self.go(-1))
        self.skip = action("Set up later", self.finish)
        self.next = action("Next", lambda: self.go(1), "suggested-action")
        nav.append(self.back)
        nav.append(Gtk.Box(hexpand=True))
        nav.append(self.skip)
        nav.append(self.next)
        outer.append(nav)
        self.window.set_child(outer)
        self.window.connect("close-request", lambda *_: (self.mark_done(), False)[1])
        self.index = 0
        self.show()

    def present(self):
        self.window.present()

    def show(self):
        self.stack.set_visible_child_name(self.STEPS[self.index])
        self.progress.set_text(f"Step {self.index + 1} of {len(self.STEPS)}")
        self.back.set_sensitive(self.index > 0)
        self.next.set_label("Finish" if self.index == len(self.STEPS) - 1 else "Next")

    def go(self, step):
        if step > 0 and self.STEPS[self.index] == "model" and not self.save_model():
            return
        if step > 0 and self.index == len(self.STEPS) - 1:
            self.finish()
            return
        self.index = max(0, min(len(self.STEPS) - 1, self.index + step))
        self.show()

    def mark_done(self):
        with suppress(OSError, ValueError):
            fastdrive.save_settings(onboarded=True)

    def finish(self):
        self.mark_done()
        self.window.close()

    # ---- step 1: the planner ------------------------------------------------------------
    def step_model(self, page):
        page.append(text("Choose how OpenSky plans", "title-2"))
        page.append(text("OpenSky watches the screen you share and acts with your permission. Pick "
                         "the model that plans its steps. You can change this later in Settings."))
        self.picker = PlannerPicker(fastdrive.BRAIN.engine)
        page.append(self.picker.box)
        self.key = Gtk.PasswordEntry(show_peek_icon=True)
        self.key.set_property("placeholder-text", "API key for the model above (not needed for the ChatGPT plan)")
        page.append(self.key)
        page.append(SignInRow())
        SignIn.check()
        self.model_info = text("", "dim-label")
        page.append(self.model_info)

    def save_model(self):
        spec, vendor, key = self.picker.spec(), self.picker.vendor(), self.key.get_text().strip()
        try:
            fastdrive.save_settings(provider=spec)
        except (OSError, ValueError) as exc:
            self.model_info.set_text(str(exc))
            return False
        if key and vendor in fastdrive.KEYS:
            self.key.set_text("")

            def store():
                try:
                    fastdrive.save_key(vendor, key)
                    fastdrive.BRAIN.forget_keys()
                    later(self.model_info.set_text, f"{VENDOR_NAMES.get(vendor, vendor)} key saved to your keyring.")
                except Exception as exc:
                    later(self.model_info.set_text, f"Could not save the key: {exc}")
            threading.Thread(target=store, daemon=True).start()
        return True

    # ---- step 2: screen sharing ---------------------------------------------------------
    def step_screen(self, page):
        page.append(text("Share your screen", "title-2"))
        page.append(text("When your first task starts, Ubuntu asks which screen OpenSky may see and "
                         "control. Choose your screen and allow remote control. Ubuntu can remember the "
                         "choice, so it asks again only when you forget it."))
        page.append(text("While OpenSky works, a violet pointer shows where it acts. Move the mouse or "
                         "type to take over: it pauses. Ctrl+Alt+X or Quit in the top bar stops "
                         "everything."))
        self.screen_info = text("", "dim-label")
        if hasattr(self.panel, "request_access"):
            share = action("Share screen now", self.share)
            share.set_halign(Gtk.Align.START)
            page.append(share)
        page.append(self.screen_info)

    def share(self):
        try:
            self.panel.request_access()
            self.screen_info.set_text("Ubuntu is asking. Pick your screen in its dialog.")
        except Exception as exc:
            self.screen_info.set_text(f"Sharing could not start: {exc}")

    # ---- step 3: microphone -------------------------------------------------------------
    def step_mic(self, page):
        page.append(text("Microphone (optional)", "title-2"))
        page.append(text("Hold Super+Alt+Space in any app and speak, or type instead. The microphone "
                         "starts only when you ask."))
        names = []
        picker = getattr(self.panel, "mic", None)
        model = picker.get_model() if picker else None
        if model is not None:
            names = [model.get_string(i) for i in range(model.get_n_items())]
        self.mic = Gtk.DropDown.new_from_strings(names or ["No microphone found"])
        if picker and names:
            self.mic.set_selected(picker.get_selected())
            self.mic.connect("notify::selected", lambda *_: picker.set_selected(self.mic.get_selected()))
        page.append(self.mic)
        self.level = Gtk.LevelBar(min_value=0, max_value=1)
        page.append(self.level)
        self.mic_info = text("", "dim-label")
        test = action("Test microphone", self.test_mic)
        test.set_halign(Gtk.Align.START)
        test.set_sensitive(bool(names) and bool(getattr(self.panel, "devices", None)))
        page.append(test)
        page.append(self.mic_info)

    def test_mic(self):
        devices = getattr(self.panel, "devices", None) or []
        index = self.mic.get_selected()
        if index >= len(devices):
            return
        self.mic_info.set_text("Say something for two seconds…")

        def work():
            from voice import listen
            peak, deadline = 0, time.monotonic() + 2
            try:
                for block in listen(devices[index], lambda: time.monotonic() >= deadline):
                    level = max(map(abs, memoryview(block).cast("h")), default=0) / 32768
                    peak = max(peak, level)
                    later(self.level.set_value, min(1, level * 3))
            except Exception as exc:
                later(self.mic_info.set_text, f"The microphone could not start: {exc}")
                return
            later(self.mic_info.set_text, "OpenSky can hear you." if peak > .03 else
                  "Very quiet. Check the input volume in Ubuntu Settings > Sound.")
        threading.Thread(target=work, daemon=True).start()

    # ---- step 4: a real planner check ---------------------------------------------------
    def step_check(self, page):
        page.append(text("Check the planner", "title-2"))
        page.append(text("OpenSky starts the planner on this computer with your choice and confirms it "
                         "is ready. Nothing on your screen is touched."))
        self.check_info = text("", "dim-label")
        check = action("Check now", self.check, "suggested-action")
        check.set_halign(Gtk.Align.START)
        page.append(check)
        page.append(self.check_info)
        page.append(text("Then try: “scroll down” (instant, no model), “Show me where the Wi-Fi "
                         "settings are” in Guide, or “Open the calculator and compute 12 × 7” in Drive."))

    def check(self):
        if not fastdrive.BRAIN.available():
            self.check_info.set_text("The Freefall engine is missing. Run ./install-engine.sh, or use Classic.")
            return
        spec = fastdrive.provider_spec(getattr(self.panel, "selected_drive_model", "") or "")
        self.check_info.set_text(f"Starting {spec}…")

        def work():
            started = time.monotonic()
            try:
                fastdrive.BRAIN.restart(spec)
                later(self.check_info.set_text, f"Ready in {time.monotonic() - started:.1f} s with {spec}.")
            except Exception as exc:
                later(self.check_info.set_text, str(exc)[:300])
        threading.Thread(target=work, daemon=True).start()
