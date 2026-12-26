"""Settings > AI connection: the ChatGPT account, API keys and local models, each with its live state."""
from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import antigravity  # noqa: E402
import model_info  # noqa: E402
import connections  # noqa: E402
import fastdrive  # noqa: E402
from connections import SERVER, Check, Keys, SignIn  # noqa: E402

THINKING = "More thinking helps with hard tasks, and every step takes longer."
NO_LEVELS = ("OpenSky cannot set a level for this model. Use a ChatGPT or Antigravity account below "
             "to choose Low, Medium, High or Extra high.")
LEVELS = {"": "Model's own", "low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra high", "max": "Maximum"}
DOTS = {"ok": "ready", "checking": "live", "warn": "warn", "bad": "bad"}


def text(value="", css=None, wrap=True):
    widget = Gtk.Label(label=value, xalign=0, wrap=wrap, wrap_mode=Pango.WrapMode.WORD_CHAR)
    if css:
        widget.add_css_class(css)
    return widget


def button(title, callback, css=None):
    widget = Gtk.Button(label=title, valign=Gtk.Align.CENTER)
    widget.connect("clicked", lambda *_: callback())
    if css:
        widget.add_css_class(css)
    return widget


def sure(title, question, callback):
    """A button that asks once more in its own place. The question goes away by itself."""
    widget = button(title, lambda: None, "quiet-danger")
    widget.timer = 0

    def reset():
        widget.timer = 0
        widget.set_label(title)
        widget.remove_css_class("destructive-action")
        return False

    def clicked(*_):
        if widget.timer:
            GLib.source_remove(widget.timer)
            reset()
            callback()
        else:
            widget.set_label(question)
            widget.add_css_class("destructive-action")
            widget.timer = GLib.timeout_add_seconds(5, reset)
    widget.connect("clicked", clicked)
    widget.connect("unrealize", lambda *_: (GLib.source_remove(widget.timer), reset()) if widget.timer else None)
    return widget


def row(*widgets, spacing=8):
    box = Gtk.Box(spacing=spacing)
    for widget in widgets:
        box.append(widget)
    return box


def column(*widgets, spacing=10):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for widget in widgets:
        box.append(widget)
    return box


def tell(label, words):
    label.set_text(words or "")
    label.set_visible(bool(words))


def on_screen(widget, listeners, callback, first):
    """Listen only while the widget is shown, so a closed window leaves nothing behind."""
    def shown(*_):
        if callback not in listeners:
            listeners.append(callback)
        first()
    widget.connect("map", shown)
    widget.connect("unmap", lambda *_: listeners.remove(callback) if callback in listeners else None)


class Chip(Gtk.Box):
    """A coloured dot and one or two words."""
    def __init__(self):
        super().__init__(spacing=7, valign=Gtk.Align.CENTER)
        self.add_css_class("status")
        self.dot = Gtk.Box(valign=Gtk.Align.CENTER)
        self.spin = Gtk.Box(valign=Gtk.Align.CENTER, visible=False)
        self.spin.add_css_class("spinner")
        self.words = text(wrap=False)
        for widget in (self.dot, self.spin, self.words):
            self.append(widget)

    def show_check(self, check):
        busy = check.state == "checking"
        self.dot.set_visible(not busy)
        self.spin.set_visible(busy)
        self.dot.set_css_classes(["dot", DOTS.get(check.state, "")])
        self.words.set_text(check.title)


def tile(letter):
    widget = Gtk.Label(label=letter, valign=Gtk.Align.CENTER)
    widget.add_css_class("tile")
    return widget


class Page:
    """Fills a settings page. `panel` is the main window: it is told when the choice changes."""
    def __init__(self, page, panel, host, setup_again, ai_apps):
        self.panel = panel
        self.page = page
        page.append(text("In use now", "heading"))
        self.now_tile, self.now_name, self.now_words, self.now_chip = tile(""), text(css="headline"), text(css="caption"), Chip()
        middle = column(self.now_name, self.now_words, spacing=2)
        middle.set_hexpand(True)
        self.now_test = button("Check now", self.check_now)
        page.append(row(self.now_tile, middle, self.now_chip, self.now_test, spacing=12))
        self.levels, self.filling = [], False
        self.thinking = Gtk.DropDown.new_from_strings([""])
        self.thinking.connect("notify::selected", self.pick_level)
        name = text("Thinking", "label", wrap=False)
        note = self.thinking_note = text(THINKING, "caption")
        both = column(name, note, spacing=1)
        both.set_hexpand(True)
        self.thinking_row = row(both, self.thinking, spacing=12)
        page.append(self.thinking_row)

        page.append(text("ChatGPT account", "heading"))
        page.append(text("Uses your ChatGPT plan through Codex, no key needed. Online speech uses this account too."))
        self.account = Account(self, host)
        page.append(self.account)

        page.append(text("Other accounts", "heading"))
        self.antigravity = Antigravity(self)
        self.claude = Claude(self, ai_apps)
        page.append(column(self.antigravity, self.claude, spacing=0))

        page.append(text("API keys", "heading"))
        page.append(text("Kept in your login keyring. A key goes only to its own service and to the planner on this "
                         "computer. A Claude Pro or Max plan is not an API key."))
        self.rows = {}
        choices = {c["vendor"]: c for c in fastdrive.model_choices(fastdrive.BRAIN.engine)}
        self.keys = column(spacing=0)
        for vendor in fastdrive.KEYS:
            if vendor != SERVER:
                self.rows[vendor] = Vendor(self, vendor, choices.get(vendor, {}))
                self.keys.append(self.rows[vendor])
        page.append(self.keys)

        page.append(text("Your own server", "heading"))
        page.append(text("A model on an online GPU, or a service such as NVIDIA or Groq. OpenSky sends it pictures of your "
                         "screen: use only a server you trust, protected with a key."))
        self.rows[SERVER] = Server(self)
        page.append(self.rows[SERVER])

        page.append(text("Models on this computer", "heading"))
        page.append(text("Free and private: your screen never leaves this computer. Needs a model that can see images."))
        local = column(spacing=0)
        for vendor in connections.LOCAL:
            self.rows[vendor] = Vendor(self, vendor, {})
            local.append(self.rows[vendor])
        page.append(local)

        page.append(text("Advanced", "heading"))
        page.append(text("The engine that carries out Drive tasks, and any other model by name."))
        self.engine = Gtk.DropDown.new_from_strings(["Fast (Freefall brain, live screen)", "Classic (Codex, one screenshot per step)"])
        self.engine.set_selected(0 if fastdrive.settings()["engine"] == "fast" else 1)
        self.engine.connect("notify::selected", self.pick_engine)
        page.append(self.engine)
        self.other = Gtk.Entry(placeholder_text="vendor:model, e.g. anthropic:claude-sonnet-5-5", hexpand=True)
        self.other.connect("activate", lambda *_: self.use_other())
        page.append(row(self.other, button("Use", self.use_other)))
        self.other_words = text(css="caption")
        page.append(self.other_words)
        again = button("Run setup again", setup_again)
        again.set_halign(Gtk.Align.START)
        page.append(again)

        on_screen(page, Keys.listeners, self.key_changed, self.opened)
        on_screen(page, SignIn.listeners, self.account_changed, lambda: None)
        on_screen(page, connections.Antigravity.listeners, self.account_changed, connections.Antigravity.check)
        if picker := getattr(panel, "drive_model_picker", None):      # another model can have other levels
            picker.connect("notify::selected", lambda *_: GLib.idle_add(lambda: self.show_now() or False))

    # ---- state -------------------------------------------------------------------------
    def opened(self):
        """Free checks of everything that is set up, each time the page is shown."""
        SignIn.check()
        for vendor in self.rows:
            Keys.check(vendor)
        self.refresh()

    def key_changed(self, vendor):
        if vendor in self.rows:
            self.rows[vendor].refresh()
        self.show_now()

    def account_changed(self, *_):
        self.account.refresh()
        self.antigravity.refresh()
        self.show_now()

    def refresh(self):
        self.account.refresh()
        self.antigravity.refresh()
        for item in self.rows.values():
            item.refresh()
        self.show_now()

    def show_now(self):
        vendor, check = connections.active()
        name = connections.NAMES.get(vendor, vendor)
        self.now_tile.set_text(name[:1])
        label = self.panel.planner_name() if hasattr(self.panel, "planner_name") else ""
        self.now_name.set_text(f"{name} · {label}" if label and label.lower() != vendor else name)
        if vendor == SERVER and check.state == "none":
            check = Check("bad", "Needs an address", "Add your server's address below, or use the ChatGPT account.")
        elif vendor in fastdrive.KEYS and check.state == "none":
            check = Check("bad", "Needs a key", f"Add a {name} key below, or use the ChatGPT account.")
        elif vendor in ("chatgpt", "antigravity") and check.state == "none":
            check = Check("bad", check.title, "Sign in below, or use an API key.")
        words = check.detail or ("Ready for your next task." if check.state == "ok" else "")
        tell(self.now_words, words)
        self.now_chip.show_check(check)
        self.now_test.set_sensitive(check.state != "checking")
        self.show_level()

    def spec(self):
        """What plans the next task, as vendor:model."""
        model = getattr(self.panel, "selected_drive_model", "") or model_info.DRIVE_MODEL
        classic = fastdrive.settings()["engine"] != "fast"
        return fastdrive.DEFAULT_PROVIDER + (model or "") if classic else fastdrive.provider_spec(model)

    def show_level(self):
        """Only the levels the model in use really has."""
        spec = self.spec()
        levels, now = list(fastdrive.efforts(spec)), fastdrive.effort(spec)
        if levels and spec.startswith((SERVER, "lmstudio")):
            levels.insert(0, "")                  # a server's model may know no levels: send none
        self.thinking.set_visible(bool(levels))   # the row stays and says why there is no choice
        self.thinking_note.set_text(THINKING if levels else NO_LEVELS)
        self.filling = True
        if levels != self.levels:
            self.levels = levels
            self.thinking.set_model(Gtk.StringList.new([LEVELS[level] for level in levels]))
        if now in levels:
            self.thinking.set_selected(levels.index(now))
        self.filling = False

    def pick_level(self, *_):
        index = self.thinking.get_selected()
        if not self.filling and index < len(self.levels):
            fastdrive.save_settings(effort=self.levels[index])

    def check_now(self):
        vendor = connections.active_vendor()
        if vendor == "chatgpt":
            SignIn.check(refresh=True)
        elif vendor == "antigravity":
            connections.Antigravity.check()
        elif vendor in self.rows:
            Keys.test(vendor, self.rows[vendor].model())

    # ---- choices -----------------------------------------------------------------------
    def use(self, spec):
        """Plan with this from the next task on."""
        fastdrive.save_settings(provider=spec, engine="fast" if spec else fastdrive.settings()["engine"])
        if spec:
            self.engine.set_selected(0)
        if hasattr(self.panel, "indicate"):
            self.panel.indicate()
        self.refresh()

    def use_other(self):
        spec = self.other.get_text().strip()
        try:
            if not spec or spec.endswith(":"):
                raise ValueError("Use vendor:model, for example anthropic:claude-sonnet-5-5.")
            self.use(spec)
        except (OSError, ValueError) as error:
            tell(self.other_words, str(error))
            return
        vendor = spec.split(":", 1)[0]
        tell(self.other_words, f"OpenSky now plans with {spec}.")
        if vendor in self.rows:
            Keys.test(vendor, spec.split(":", 1)[1])

    def pick_engine(self, *_):
        chosen = self.engine.get_selected()
        picker = getattr(self.panel, "engine_picker", None)
        if picker:
            picker.set_selected(chosen)
        else:
            fastdrive.save_settings(engine="fast" if chosen == 0 else "classic")
        self.refresh()


class Account(Gtk.Box):
    """The ChatGPT account: who, which plan, how much is used, and every way to change it."""
    def __init__(self, owner, host):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.owner = owner
        self.tile, self.name, self.plan, self.chip = tile("C"), text(css="headline"), text(css="caption"), Chip()
        self.name.set_ellipsize(Pango.EllipsizeMode.END)
        self.name.set_wrap(False)
        who = column(self.name, self.plan, spacing=2)
        who.set_hexpand(True)
        self.use_button = button("Use", lambda: owner.use(""))
        self.append(row(self.tile, who, self.chip, self.use_button, spacing=12))

        self.bars = column(spacing=9)
        self.append(self.bars)
        self.words = text(css="caption")
        self.append(self.words)

        self.sign_in = button("Sign in to ChatGPT", lambda: SignIn.start(), "suggested-action")
        self.change = button("Change account", self.choose)
        self.sign_out = sure("Sign out", "Sign out of Codex too?", self.leave)
        self.check = button("Check again", lambda: SignIn.check(refresh=True))
        self.by_code = button("Use a code", lambda: SignIn.start(code=True))
        self.by_code.set_tooltip_text("Sign in on your phone or in another browser")
        self.actions = row(self.sign_in, self.by_code, self.change, self.check, self.sign_out)
        self.append(self.actions)

        # ways to change the account
        self.ways = column(text("Choose where to sign in with the other account. You stay signed in here until it is done.", "caption"))
        private = connections.private_browser()
        for title, note, options, offered in (
                ("Private browser window", "Best for another account: the browser does not reuse the one you are signed in with.",
                 {"private": True}, bool(private)),
                ("Normal browser window", "Uses the account your browser is signed in with, or lets you pick.", {}, True),
                ("With a code", "Sign in on your phone, or in any browser you like.", {"code": True}, True)):
            if offered:
                self.ways.append(self.way(title, note, options))
        back = button("Keep this account", lambda: self.ways.set_visible(False) or self.refresh(), "link-button")
        back.set_halign(Gtk.Align.START)
        self.ways.append(back)
        self.ways.set_visible(False)
        self.append(self.ways)

        # a sign-in that is open
        self.steps = text(css="body")
        self.code = Gtk.Label(selectable=True)
        self.code.add_css_class("code")
        self.copy_code = button("Copy code", lambda: self.copy(SignIn.code, self.copy_code, "Copy code"))
        self.code_row = row(self.code, self.copy_code, spacing=12)
        spinner = Gtk.Box(valign=Gtk.Align.CENTER)
        spinner.add_css_class("spinner")
        self.open_button = button("Open the page", lambda: connections.open_page(SignIn.link, SignIn.private), "suggested-action")
        self.copy_link = button("Copy link", lambda: self.copy(SignIn.link, self.copy_link, "Copy link"))
        self.pending = column(row(spinner, self.steps, spacing=12), self.code_row,
                              row(self.open_button, self.copy_link, button("Cancel", SignIn.cancel)), spacing=14)
        self.append(self.pending)

        self.models = column(spacing=2)
        host(self.models, "drive_choice")
        self.append(self.models)
        self.refresh()

    def way(self, title, note, options):
        body = column(text(title, "label"), text(note, "caption"), spacing=1)
        item = Gtk.Button(child=body)
        item.add_css_class("way")
        item.connect("clicked", lambda *_: (self.ways.set_visible(False), SignIn.start(**options)))
        return item

    def choose(self):
        self.ways.set_visible(True)
        self.actions.set_visible(False)

    def leave(self):
        if getattr(self.owner.panel, "job", None):
            tell(self.words, "Stop the running task first, then sign out.")
            return
        SignIn.sign_out()

    def copy(self, value, widget, title):
        self.get_clipboard().set(value)
        widget.set_label("Copied")
        GLib.timeout_add_seconds(2, lambda: widget.set_label(title) or False)

    def refresh(self):
        state, words = SignIn.state
        account, check = SignIn.account, connections.chatgpt_check()
        known, waiting = bool(account.get("kind")), state == "waiting"
        used = connections.active_vendor() == "chatgpt"
        self.chip.show_check(check)
        name = account.get("email") or ("OpenAI API key in Codex" if known else "Not signed in")
        self.tile.set_text(name[:1].upper() if known else "–")
        self.name.set_text(name)
        self.name.set_tooltip_text(name)
        plan = " · ".join(filter(None, (account.get("plan") and account["plan"] + " plan", account.get("workspace"))))
        tell(self.plan, plan)
        while child := self.bars.get_first_child():
            self.bars.remove(child)
        for title, percent, resets in account.get("windows", ()):
            bar = Gtk.LevelBar(value=percent / 100, valign=Gtk.Align.CENTER, hexpand=True)
            for offset in ("low", "high", "full"):
                bar.remove_offset_value(offset)
            if percent >= 90:
                bar.add_css_class("nearly")
            head = text(title, "caption", wrap=False)
            head.set_hexpand(True)
            until = connections.when(resets)
            self.bars.append(column(row(head, text(f"{percent}% used" + (f" · resets {until}" if until else ""), "caption", wrap=False)),
                                    bar, spacing=4))
        self.bars.set_visible(bool(account.get("windows")) and not waiting)
        # What the chip and the fields above already say is not repeated.
        tell(self.words, "" if waiting or state == "checking" or words == "Signed in to ChatGPT." else words)
        self.pending.set_visible(waiting)
        self.steps.set_text(words)
        self.code.set_text(SignIn.code)
        self.code_row.set_visible(bool(SignIn.code))
        self.open_button.set_visible(bool(SignIn.link))
        self.open_button.set_label("Open the page" if SignIn.code else "Open the page again")
        self.copy_link.set_visible(bool(SignIn.link))
        if waiting or not known:
            self.ways.set_visible(False)
        self.actions.set_visible(not waiting and not self.ways.get_visible())
        self.actions.set_sensitive(state != "checking")
        self.sign_in.set_visible(not known and state != "missing")
        self.by_code.set_visible(self.sign_in.get_visible())
        self.change.set_visible(known)
        self.sign_out.set_visible(known)
        self.check.set_visible(known or state in ("error", "missing"))
        self.use_button.set_visible(known and not waiting)
        self.use_button.set_sensitive(not used)
        self.use_button.set_label("In use" if used else "Use")
        self.models.set_visible(known and not waiting)


class Fold(Gtk.Box):
    """A row that opens: letter, name, one line about it and its state; more inside."""
    def __init__(self, name):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("vendor")
        self.chip, self.detail = Chip(), text(css="caption")
        names = column(text(name, "label", wrap=False), self.detail, spacing=1)
        names.set_hexpand(True)
        names.set_valign(Gtk.Align.CENTER)
        self.arrow = Gtk.Image.new_from_icon_name("pan-end-symbolic")
        head = Gtk.Button(child=row(tile(name[:1]), names, self.chip, self.arrow, spacing=12))
        head.add_css_class("vendor-head")
        head.connect("clicked", lambda *_: self.open(not self.more.get_reveal_child()))
        self.append(head)
        self.inside = column(spacing=10)
        self.inside.add_css_class("vendor-body")
        self.more = Gtk.Revealer(child=self.inside, transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, transition_duration=180)
        self.append(self.more)

    def open(self, on):
        self.more.set_reveal_child(on)
        self.arrow.set_from_icon_name("pan-down-symbolic" if on else "pan-end-symbolic")


class Antigravity(Fold):
    """The Google account of the user's own Antigravity CLI, and its models."""
    def __init__(self, owner):
        super().__init__("Antigravity")
        self.owner, self.names, self.filling = owner, [], False
        account = connections.Antigravity
        self.inside.append(text("Your installed Antigravity does the whole task with OpenSky's desktop tools. In that task it cannot "
                                "run commands, open files or use the web. It is slower than ChatGPT: expect 15 seconds or more "
                                "for a step. Google receives the pictures of your screen. Guide mode is not available with it.", "caption"))
        self.pick = Gtk.DropDown.new_from_strings([""])
        self.pick.set_hexpand(True)
        self.pick.connect("notify::selected", self.picked)
        self.use_button = button("Use", self.use)
        self.model_row = row(text("Model", "caption", wrap=False), self.pick, self.use_button)
        self.inside.append(self.model_row)
        self.sign_in = button("Sign in with Google", account.sign_in, "suggested-action")
        self.cancel = button("Cancel", account.cancel)
        self.get = button("Get Antigravity", lambda: connections.open_page(antigravity.DOWNLOAD))
        self.again = button("Check again", account.check)
        self.sign_out = sure("Sign out", "Sign out of the Antigravity CLI too?", account.sign_out)
        self.inside.append(row(self.sign_in, self.cancel, self.get, self.again, self.sign_out))
        self.refresh()

    def used(self):
        choice = fastdrive.settings()
        vendor, _, model = choice["provider"].partition(":")
        return model if vendor == "antigravity" and choice["engine"] == "fast" else ""

    def use(self):
        index = self.pick.get_selected()
        if index < len(self.names):
            self.owner.use("antigravity:" + self.names[index])

    def picked(self, *_):
        if not self.filling and self.used():
            self.use()

    def refresh(self):
        account, used = connections.Antigravity, self.used()
        state = account.state[0]
        check = connections.antigravity_check()
        self.chip.show_check(check)
        tell(self.detail, " · ".join(filter(None, (f"In use: {used}" if used else "", check.detail))))
        names = list(account.models)
        if used and used not in names:
            names.insert(0, used)
        self.filling = True
        if names != self.names:
            self.names = names
            self.pick.set_model(Gtk.StringList.new([account.models.get(n, (n,))[0] for n in names]))
        if used:
            self.pick.set_selected(names.index(used))
        self.filling = False
        self.model_row.set_visible(state in ("in", "checking") and bool(names))
        self.use_button.set_sensitive(not used)
        self.use_button.set_label("In use" if used else "Use")
        (self.add_css_class if used else self.remove_css_class)("in-use")
        self.sign_in.set_visible(state == "out")
        self.cancel.set_visible(state == "waiting")
        self.get.set_visible(state == "missing")
        self.again.set_visible(state != "waiting")
        self.again.set_sensitive(state != "checking")
        self.sign_out.set_visible(state == "in")


class Claude(Fold):
    """Anthropic allows no app but its own to sign in with a Claude plan. Here is what does work."""
    def __init__(self, owner, ai_apps):
        super().__init__("Claude")
        self.owner = owner
        self.chip.set_visible(False)
        tell(self.detail, "With an API key, or from Claude Code")
        self.inside.append(text("Anthropic does not let other apps sign in with a Claude Pro or Max plan. Two ways work: plan "
                                "OpenSky's tasks with an Anthropic API key, or give OpenSky tasks from your own Claude Code. "
                                "OpenSky then still plans the steps with the model in use above.", "caption"))
        self.inside.append(row(button("Add an API key", self.key), button("Connect Claude Code", ai_apps)))

    def key(self):
        vendor = self.owner.rows["anthropic"]
        vendor.open(True)
        vendor.entry.grab_focus()


class Vendor(Fold):
    """One service: its state on the closed row; key, model and tests when opened."""
    def __init__(self, owner, vendor, choice):
        self.name = connections.NAMES[vendor]
        super().__init__(self.name)
        self.owner, self.vendor, self.local = owner, vendor, vendor in connections.LOCAL
        self.default = (choice.get("spec") or "").split(":", 1)[-1]
        self.names, self.filling = [], False

        self.entry = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
        self.entry.set_property("placeholder-text", f"Paste your {self.name} key")
        self.entry.connect("activate", lambda *_: self.save())
        self.entry.connect("changed", lambda *_: self.save_button.set_sensitive(bool(self.entry.get_text().strip())))
        self.save_button = button("Save and check", self.save, "suggested-action")
        self.save_button.set_sensitive(False)
        self.key_row = row(self.entry, self.save_button)
        self.key_row.set_visible(not self.local)
        self.words = text(css="caption")
        self.words.set_visible(False)

        self.pick = Gtk.DropDown.new_from_strings([""])
        self.pick.set_enable_search(True)
        self.pick.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        self.pick.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
        self.pick.set_hexpand(True)
        self.pick.connect("notify::selected", self.picked)
        self.use_button = button("Use", self.use)
        self.model_row = row(text("Model", "caption", wrap=False), self.pick, self.use_button)

        self.test = button("Test", lambda: Keys.test(vendor, self.model()))
        self.test.set_tooltip_text("Sends one very small request to the chosen model" + ("" if self.local or vendor == SERVER else ". It costs a fraction of a cent."))
        self.get = Gtk.Button(label=f"Get {self.name}" if self.local else "Get a key", valign=Gtk.Align.CENTER)
        self.get.connect("clicked", lambda *_: connections.open_page(connections.KEY_PAGES[vendor]))
        self.remove_button = sure("Remove server" if vendor == SERVER else "Remove key", "Remove it?", lambda: Keys.remove(vendor))
        self.again = button("Check again", lambda: Keys.check(vendor))
        for part in (self.model_row, self.key_row, self.words, row(self.test, self.again, self.get, self.remove_button)):
            self.inside.append(part)
        self.refresh()

    def used(self):
        choice = fastdrive.settings()
        vendor, _, model = choice["provider"].partition(":")
        return model if vendor == self.vendor and choice["engine"] == "fast" else ""

    def model(self):
        index = self.pick.get_selected()
        return self.names[index] if index < len(self.names) else self.used() or self.default

    def ready(self):
        """There is something to plan with, whether or not it works right now."""
        check = Keys.get(self.vendor)
        return check.state in ("ok", "warn", "bad", "offline") or (check.state == "checking" and bool(check.models))

    def use(self):
        if model := self.model():
            self.owner.use(f"{self.vendor}:{model}")

    def picked(self, *_):
        if not self.filling:
            if self.used():
                self.use()                       # already in use: the new model takes over at once
            else:
                self.refresh()

    def save(self):
        self.save_button.set_sensitive(False)
        tell(self.words, "Checking the key…")

        def done(saved, words):
            tell(self.words, words)
            if saved:
                self.entry.set_text("")
            else:
                self.save_button.set_sensitive(bool(self.entry.get_text().strip()))
        Keys.save(self.vendor, self.entry.get_text(), done)

    def refresh(self):
        check, used, ready = Keys.get(self.vendor), self.used(), self.ready()
        self.chip.show_check(check)
        hint = Keys.hints.get(self.vendor)
        tell(self.detail, " · ".join(filter(None, (f"In use: {used}" if used else "", f"Key ends in {hint}" if hint else "")))
             if check.state in ("ok", "checking") and not check.detail else
             ("In use. " if used else "") + check.detail)
        wanted = self.model()
        names = list(check.models)
        for extra in (used, self.default):
            if extra and extra not in names:
                names.insert(0, extra)
        if names != self.names:
            self.filling = True
            self.names = names
            self.pick.set_model(Gtk.StringList.new([n + ("  ·  recommended" if n == self.default else "") for n in names]))
            self.filling = False
        keep = used or (wanted if wanted in names else "") or self.default
        if keep in names and self.pick.get_selected() != names.index(keep):
            self.filling = True
            self.pick.set_selected(names.index(keep))
            self.filling = False
        self.model_row.set_visible(ready and bool(names))
        self.use_button.set_sensitive(not used)
        self.use_button.set_label("In use" if used else "Use")
        (self.add_css_class if used else self.remove_css_class)("in-use")
        busy = check.state == "checking"
        self.test.set_visible(ready and bool(names))
        self.test.set_sensitive(not busy)
        self.again.set_visible(ready or self.local)
        self.again.set_sensitive(not busy)
        self.remove_button.set_visible(ready and not self.local)
        self.get.set_visible(not ready)
        self.entry.set_property("placeholder-text", f"Paste a new {self.name} key to replace it" if ready else f"Paste your {self.name} key")


class Server(Vendor):
    """A server by its address, with a key or without one, and any model it offers."""
    def __init__(self, owner):
        self.address = Gtk.Entry(placeholder_text="https://name.trycloudflare.com/v1", hexpand=True)
        self.typed = Gtk.Entry(placeholder_text="Model name", hexpand=True)
        super().__init__(owner, SERVER, {})
        self.service = Gtk.DropDown.new_from_strings([name for name, _address in connections.SERVICES])
        self.service.set_hexpand(True)
        inside = self.inside
        inside.prepend(row(text("Address", "caption", wrap=False), self.address))
        inside.prepend(row(text("Service", "caption", wrap=False), self.service))
        saved = fastdrive.settings()["server"]
        self.address.set_text(saved)
        known = [address for _name, address in connections.SERVICES]
        self.service.set_selected(known.index(saved) if saved in known else 0)
        self.service.connect("notify::selected", lambda *_: self.address.set_text(known[self.service.get_selected()]))
        inside.reorder_child_after(self.key_row, self.address.get_parent())
        inside.reorder_child_after(self.words, self.key_row)
        self.model_row.insert_child_after(self.typed, self.pick)
        self.typed.connect("changed", lambda *_: self.refresh())
        for entry in (self.address, self.entry):
            entry.connect("changed", lambda *_: self.can_save())
        self.address.connect("activate", lambda *_: self.save())
        self.can_save()
        self.refresh()

    def can_save(self):
        self.save_button.set_sensitive(bool(self.address.get_text().strip()))

    def model(self):
        return super().model() or self.typed.get_text().strip()

    def ready(self):
        return bool(fastdrive.settings()["server"])

    def save(self):
        self.save_button.set_sensitive(False)
        tell(self.words, "Looking for the server…")

        def done(saved, words):
            tell(self.words, words)
            if saved:
                self.entry.set_text("")
                self.address.set_text(fastdrive.settings()["server"])
            self.can_save()
            self.refresh()
        Keys.save_server(self.address.get_text(), self.entry.get_text(), done)

    def refresh(self):
        super().refresh()
        ready, listed = self.ready(), bool(self.names)
        self.model_row.set_visible(ready)
        self.pick.set_visible(listed)
        self.typed.set_visible(not listed)        # a server that lists nothing: type the name
        self.use_button.set_sensitive(not self.used() and bool(self.model()))
        self.test.set_visible(ready)
        self.test.set_sensitive(bool(self.model()) and Keys.get(SERVER).state != "checking")
        self.get.set_visible(False)
        self.entry.set_property("placeholder-text", "New key or password" if Keys.hints.get(SERVER) else "Key or password, if the server has one")
        if ready:
            host = urlsplit(fastdrive.settings()["server"]).netloc
            tell(self.detail, " · ".join(filter(None, (host, self.detail.get_text()))))


class Notice(Gtk.Box):
    """In the main window: only when the next task could not be planned, with the way to fix it."""
    def __init__(self, open_page):
        super().__init__(spacing=10, visible=False)
        self.add_css_class("notice")
        self.words = text(css="callout")
        self.words.set_hexpand(True)
        self.append(self.words)
        self.fix = button("Fix", open_page, "suggested-action")
        self.append(self.fix)
        self.sign_in = button("Sign in", lambda: SignIn.start(), "suggested-action")
        self.append(self.sign_in)
        self.stop = button("Cancel", SignIn.cancel)
        self.append(self.stop)

    def refresh(self):
        vendor, check = connections.active()
        name, waiting = connections.NAMES.get(vendor, vendor), vendor == "chatgpt" and SignIn.running()
        out = vendor == "chatgpt" and SignIn.state[0] == "out"
        needed = waiting or out or check.state == "bad" or (check.state == "warn" and check.title == "Limit reached") \
            or (check.state == "none" and (vendor in fastdrive.KEYS and vendor in Keys.results or
                                           vendor == "chatgpt" or vendor in connections.LOCAL and vendor in Keys.results))
        self.set_visible(needed)
        self.words.set_text(check.detail if waiting or out else "Your server has no address yet, so nothing can be planned." if vendor == SERVER and check.state == "none" else
                            f"No {name} key yet, so nothing can be planned."
                            if vendor in fastdrive.KEYS and check.state == "none" else check.detail or check.title)
        self.sign_in.set_visible(out)
        if waiting and not self.stop.get_visible():   # a quick second click on Sign in must not cancel it
            self.stop.set_sensitive(False)
            GLib.timeout_add(1500, lambda: self.stop.set_sensitive(True) or False)
        self.stop.set_visible(waiting)
        self.fix.set_visible(not out and not waiting)
        return check._replace(state="bad") if needed and check.state == "none" else check
