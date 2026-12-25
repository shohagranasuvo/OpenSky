"""Fast Drive: OpenSky as the Linux app for the Freefall brain (protocol v1).

Freefall (MIT, https://github.com/walidboulanouar/freefall) splits an agent into a brain
(planner, decision model, safety gate, instant commands), a client (screen and input) and an
app (consent, voice, UI). Its Linux client refuses Drive because it has no app to give consent.
OpenSky is that app: it starts one loopback brain with a secret owner token, proves it holds
the token in session.create, streams changed frames from the screen share the user approved,
and runs each command line through the same portal input as classic Drive.

Nothing here saves screen contents. API keys come from the login keyring and go only to the
brain process environment.
"""
import atexit
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shlex
import socket
import struct
import subprocess
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path

import permissions
from background import Job

ENGINE_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opensky-engines/freefall-v0.3.1"
HEADER = struct.Struct(">BdI")      # media kind, client clock, sequence (x-media in the spec)
OWNER_APP = b"freefall owner app\n"
OWNER_BRAIN = b"freefall owner brain\n"
FRAME_WIDTH = 1280                  # Freefall's advice for slower models on Linux (public #1225)
FRAME_POLL = .12                    # seconds between looks at the PipeWire stream
HEARTBEAT = 1.0                     # resend the same frame at least this often
SCROLL_PX_PER_STEP = 60             # one wheel notch, in screenshot pixels
SETTLE = .12                        # after a line that changes the UI, before the next line runs
SETTLES = {"press", "click", "double", "drag", "open"}
KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}
DEFAULT_PROVIDER = "chatgpt:"       # the ChatGPT plan through the user's Codex CLI, no key
SPEC = re.compile(r"(chatgpt|openai|anthropic|gemini|openrouter|deepseek|ollama|lmstudio):[A-Za-z0-9._:/@+-]{0,120}")


# ---------------------------------------------------------------- settings and keys

def settings():
    try:
        data = json.loads((permissions.root() / "fast-drive.json").read_text())
    except (OSError, ValueError):
        data = {}
    engine = data.get("engine") if data.get("engine") in ("fast", "classic") else "fast"
    provider = data.get("provider") if isinstance(data.get("provider"), str) and SPEC.fullmatch(data["provider"]) else ""
    return {"engine": engine, "provider": provider,
            "speak": data.get("speak") is True,          # spoken replies, off by default
            "private": data.get("private") is True,      # Private mode: one app only
            "confirm": data.get("confirm") is True,      # ask before ordinary steps, off by default
            "onboarded": data.get("onboarded") is True}


def save_settings(**changes):
    data = settings()
    if "engine" in changes and changes["engine"] not in ("fast", "classic"):
        raise ValueError("Unknown Drive engine.")
    for flag in ("speak", "onboarded", "private", "confirm"):
        if flag in changes and not isinstance(changes[flag], bool):
            raise ValueError(f"{flag} must be true or false.")
    unknown = set(changes) - {"engine", "provider", "speak", "onboarded", "private", "confirm"}
    if unknown:
        raise ValueError("Unknown setting: " + ", ".join(sorted(unknown)))
    if changes.get("provider") and not SPEC.fullmatch(changes["provider"]):
        raise ValueError("Use vendor:model, for example anthropic:claude-sonnet-5-5.")
    data.update(changes)
    folder = permissions.private_dir(permissions.root())
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as out:
        out.write(json.dumps(data, sort_keys=True))
        os.fchmod(out.fileno(), 0o600)
    os.replace(out.name, folder / "fast-drive.json")


def _secret():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    schema = Secret.Schema.new("org.opensky.ApiKey", Secret.SchemaFlags.NONE,
                               {"vendor": Secret.SchemaAttributeType.STRING})
    return Secret, schema


def save_key(vendor, value):
    if vendor not in KEYS:
        raise ValueError("Unknown provider.")
    value = value.strip()
    if not value or not value.isprintable() or len(value) > 400 or any(c.isspace() for c in value):
        raise ValueError("Paste the whole key without spaces.")
    Secret, schema = _secret()
    Secret.password_store_sync(schema, {"vendor": vendor}, Secret.COLLECTION_DEFAULT,
                               f"OpenSky {vendor} API key", value, None)


def load_key(vendor):
    try:
        Secret, schema = _secret()
        return Secret.password_lookup_sync(schema, {"vendor": vendor}, None) or ""
    except Exception:  # no keyring service: behave as if no key was saved
        return ""


def saved_keys(timeout=3.0):
    """{ENV_NAME: key} for every saved key. A locked or missing keyring answers with no keys
    after `timeout` instead of blocking a task forever."""
    found, done = {}, threading.Event()

    def lookup():
        for vendor, name in KEYS.items():
            key = load_key(vendor)
            if key:
                found[name] = key
        done.set()
    threading.Thread(target=lookup, daemon=True, name="opensky-keyring").start()
    return dict(found) if done.wait(timeout) else {}


def clear_key(vendor):
    with suppress(Exception):
        Secret, schema = _secret()
        Secret.password_clear_sync(schema, {"vendor": vendor}, None)


def provider_spec(drive_model=""):
    """The planner: the saved choice, else the ChatGPT plan with OpenSky's Drive model."""
    chosen = settings()["provider"]
    if chosen:
        return chosen
    return DEFAULT_PROVIDER + (drive_model if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", drive_model or "") else "")


# ---------------------------------------------------------------- history and routines

HISTORY_TASKS = 50
HISTORY_STEPS = 60
CLOCK_KEYS = ("obs", "net", "inf", "disp", "app", "fb")   # Freefall's six clocks, in ms


def _history_path():
    return permissions.root() / "fast-history.json"


def history():
    """{"tasks": newest first, "routines": [...]}. Stored only on this computer (0600)."""
    try:
        data = json.loads(_history_path().read_text())
    except (OSError, ValueError):
        data = {}
    tasks = [t for t in data.get("tasks", []) if isinstance(t, dict) and isinstance(t.get("task"), str)]
    routines = [r for r in data.get("routines", []) if isinstance(r, dict) and isinstance(r.get("name"), str)
                and isinstance(r.get("task"), str)]
    return {"tasks": tasks[:HISTORY_TASKS], "routines": routines[:32]}


def _save_history(data):
    folder = permissions.private_dir(permissions.root())
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as out:
        out.write(json.dumps(data, ensure_ascii=False))
        os.fchmod(out.fileno(), 0o600)
    os.replace(out.name, folder / "fast-history.json")


KEY_NAMES = {"return": "Enter", "enter": "Enter", "escape": "Esc", "space": "Space", "cmd": "Super"}


def step_text(line):
    """One planner line in plain words for the Now card. Typed text only as its length."""
    try:
        words = tokens(line)
    except LineError:
        words = []
    verb = words[0].lower() if words else ""
    rest = words[1:]
    if verb in ("click", "double"):
        return "Double-clicked" if verb == "double" or "x2" in rest else \
            "Right-clicked" if "right" in rest else "Clicked"
    if verb == "type":
        count = len(" ".join(rest))
        shown = re.search(r"\((\d+) characters?\)", line)
        count = int(shown[1]) if shown else count
        return f"Typed {count} character" + ("" if count == 1 else "s")
    if verb == "press" and rest:
        return "Pressed " + "+".join(KEY_NAMES.get(k.lower(), k[:1].upper() + k[1:]) for k in "+".join(rest).split("+") if k)
    if verb == "open" and rest:
        return "Opened " + " ".join(rest)[:40]
    if verb == "scroll":
        try:
            return "Scrolled " + ("up" if float(rest[3]) < 0 else "down" if float(rest[3]) > 0 else "sideways")
        except (IndexError, ValueError):
            return "Scrolled"
    return {"drag": "Dragged", "move": "Moved the pointer", "wait": "Waited", "hold": "Held a key",
            "release": "Released", "inspect": "Looked closer"}.get(
                verb, "Showed it on screen" if verb in DRAW_WORDS else "Worked on it")


def public_line(line):
    """A command line as history keeps it: typed text is replaced by its length."""
    line = str(line)[:120]
    try:
        parts = tokens(line)
    except LineError:
        return line
    if parts and parts[0].lower() == "type":
        text = " ".join(parts[1:])
        return f"type … ({len(text)} characters)"
    return line


def record_task(entry):
    data = history()
    data["tasks"] = [entry, *data["tasks"]][:HISTORY_TASKS]
    _save_history(data)


def save_routine(name, task, mode="drive"):
    name, task = " ".join(str(name).split())[:80], str(task).strip()[:2000]
    if not name or not task or mode not in ("drive", "guide"):
        raise ValueError("A routine needs a name and a request.")
    data = history()
    data["routines"] = [r for r in data["routines"] if r["name"].casefold() != name.casefold()]
    data["routines"].append({"name": name, "task": task, "mode": mode})
    _save_history(data)


def delete_routine(name):
    data = history()
    data["routines"] = [r for r in data["routines"] if r["name"] != name]
    _save_history(data)


def clear_history():
    data = history()
    data["tasks"] = []
    _save_history(data)


def model_choices(engine=None):
    """Planner choices for the Models page and onboarding: the ChatGPT plan first, then each
    vendor's default from Freefall's own benchmark picks (`model_picks.json`), with its
    measured success and safety when it was measured."""
    choices = [{"vendor": "chatgpt", "spec": "", "title": "ChatGPT plan through Codex",
                "note": "No key. Uses your ChatGPT subscription and the Planner model.", "key": ""}]
    picks = {}
    try:
        folder = Path(engine or ENGINE_DIR) / "python/lib/python3.12/site-packages/freefall/model_picks.json"
        picks = json.loads(folder.read_text())
    except (OSError, ValueError):
        pass
    defaults = (("anthropic", "claude-haiku-5-5", "Anthropic"), ("openai", "gpt-6-luna", "OpenAI"),
                ("openrouter", "anthropic/claude-haiku-5.5", "OpenRouter"),
                ("gemini", "gemini-3.1-flash-lite", "Google Gemini"), ("deepseek", "deepseek-flash", "DeepSeek"))
    for vendor, fallback, name in defaults:
        best = ((picks.get("providers") or {}).get(vendor) or {}).get("best_overall") or {}
        measured = best.get("model") and best.get("safety_pct") == 100
        model = best["model"] if measured else fallback
        note = (f"Tested with Freefall: {best.get('success_pct')}% of tasks, every safety check passed."
                if measured else "Not measured by Freefall yet.")
        choices.append({"vendor": vendor, "spec": f"{vendor}:{model}", "title": name, "note": note,
                        "key": KEYS.get(vendor, ""), "tested": bool(measured)})
    return choices


def codex_binary():
    """The real Codex CLI file behind ~/.local/bin/codex. Ubuntu makes ~/.local/bin group-writable
    (for the user's private group), which Freefall refuses; the release folder it links to is not.
    Freefall still checks ownership and permissions of the path given here."""
    import shutil
    found = shutil.which("codex") or str(Path.home() / ".local/bin/codex")
    with suppress(OSError):
        real = Path(found).resolve(strict=True)
        if real.is_file() and os.access(real, os.X_OK):
            return str(real)
    return ""


def owner_proof(token, role, nonce):
    return hmac.new(token.encode(), role + nonce.encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- the brain

def notes_dir():
    """The planner's data folder (per-app notes) inside OpenSky's private state."""
    return permissions.private_dir(permissions.private_dir(permissions.root()) / "freefall")


class Brain:
    """One warm brain per OpenSky run: loopback only, restarted when the planner or keys change."""
    def __init__(self, engine=ENGINE_DIR):
        self.engine = Path(engine)
        self.lock = threading.Lock()
        self.proc = self.url = self.token = self.signature = None
        self.log = None
        self.keys = None              # read once; forget_keys() after the user edits them
        self.started = 0.0            # wall-clock start, for diagnostics

    def forget_keys(self):
        self.keys = None

    def available(self):
        return (self.engine / "AppRun").is_file()

    def reap(self):
        """End planners left by an OpenSky that crashed or was killed. Only this user's, only
        ones using this runs folder, and only when their OpenSky is gone (adopted by init)."""
        runs = str(permissions.root() / "fast-drive-runs")
        ended = 0
        for folder in Path("/proc").iterdir():
            if not folder.name.isdigit():
                continue
            with suppress(OSError, ValueError, IndexError, StopIteration):
                if folder.stat().st_uid != os.getuid():
                    continue
                words = (folder / "cmdline").read_bytes().decode(errors="replace").split("\0")
                if not any("freefall-brain" in w for w in words) or words[words.index("--runs-dir") + 1] != runs:
                    continue
                parent = next(int(line.split()[1]) for line in (folder / "status").read_text().splitlines()
                              if line.startswith("PPid:"))
                if parent == 1 or Path(f"/proc/{parent}/comm").read_text().strip() == "systemd":
                    pid = int(folder.name)     # the planner leads its own group (Codex runs inside it)
                    os.killpg(pid, 15) if os.getpgid(pid) == pid else os.kill(pid, 15)
                    ended += 1
        return ended

    def ensure(self, provider, cancel=None):
        if self.keys is None:
            self.keys = saved_keys()
        keys = self.keys
        signature = (provider, tuple(sorted((n, hashlib.sha256(k.encode()).hexdigest()) for n, k in keys.items())))
        with self.lock:
            if self.proc and self.proc.poll() is None and self.signature == signature:
                return self.url, self.token
            self._stop()
            if not self.available():
                raise RuntimeError("Fast Drive needs the Freefall engine. Run ./install-engine.sh in the OpenSky folder.")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            url = f"ws://127.0.0.1:{port}/v1/session"
            token = secrets.token_hex(32)
            # Keys only from the keyring, never inherited by accident. HOME stays real so
            # Codex finds its own sign-in; Freefall never reads Codex credentials itself.
            env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
            if home := os.environ.get("OPENSKY_BRAIN_HOME"):
                # Tests: Freefall allows one acting agent per home folder. A benchmark must
                # not block, or be blocked by, the user's own running OpenSky.
                env["HOME"] = home
            env.update(keys, FREEFALL_OWNER_TOKEN=token, FREEFALL_OWNER_BRAIN=url, PYTHONUNBUFFERED="1",
                       FREEFALL_DATA_DIR=str(notes_dir()))
            if provider.startswith("chatgpt:") and not env.get("FREEFALL_CODEX_BIN") and (codex := codex_binary()):
                env["FREEFALL_CODEX_BIN"] = codex
            state = permissions.private_dir(permissions.root())
            runs = state / "fast-drive-runs"
            runs.mkdir(mode=0o700, exist_ok=True)
            self.log = tempfile.TemporaryFile()
            self.proc = subprocess.Popen(
                [str(self.engine / "AppRun"), "brain", "--port", str(port), "--provider", provider,
                 "--decider", "local", "--only-named-hosted", "--runs-dir", str(runs)],
                cwd=str(state), env=env, stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
                start_new_session=True)
            deadline = time.monotonic() + 25
            while True:
                status = os.pread(self.log.fileno(), 65536, 0).decode(errors="replace")
                if "brain listening on " + url in status:
                    break
                if self.proc.poll() is not None or time.monotonic() > deadline:
                    lines = status.strip().splitlines()
                    self._stop()
                    raise RuntimeError("The planner did not start: " + (lines[-1][:200] if lines else "no output"))
                if cancel is not None and cancel.wait(.05):
                    self._stop()
                    raise InterruptedError("Cancelled.")
                if cancel is None:
                    time.sleep(.05)
            self.url, self.token, self.signature = url, token, signature
            self.started = time.time()
            return url, token

    def status(self):
        """What the Brain settings page shows. Never includes keys or the owner token."""
        with self.lock:
            running = bool(self.proc and self.proc.poll() is None)
            return {"installed": self.available(), "running": running,
                    "provider": self.signature[0] if running and self.signature else "",
                    "pid": self.proc.pid if running else 0,
                    "port": int(self.url.rsplit(":", 1)[1].split("/")[0]) if running and self.url else 0,
                    "since": self.started if running else 0.0,
                    "engine": str(self.engine),
                    "runs": str(permissions.root() / "fast-drive-runs")}

    def restart(self, provider, cancel=None):
        self.close()
        self.forget_keys()
        return self.ensure(provider, cancel)

    def tail(self, limit=2000):
        if not self.log:
            return ""
        with suppress(OSError):
            size = os.fstat(self.log.fileno()).st_size
            return os.pread(self.log.fileno(), limit, max(0, size - limit)).decode(errors="replace")
        return ""

    def _stop(self):
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, 15)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, 9)
                proc.wait()
        if self.log:
            self.log.close()
            self.log = None
        self.url = self.token = self.signature = None

    def close(self):
        with self.lock:
            self._stop()


BRAIN = Brain()
atexit.register(BRAIN.close)          # a normal exit never leaves a planner behind


def warm(provider):
    """Start the brain in the background when OpenSky opens. A failure shows on the first task."""
    with suppress(Exception):
        BRAIN.reap()
        BRAIN.ensure(provider)


# ---------------------------------------------------------------- command lines

LINUX_KEYS = {
    "return": "Return", "enter": "Return", "ret": "Return", "escape": "Escape", "esc": "Escape",
    "tab": "Tab", "space": "space", "spacebar": "space", "backspace": "BackSpace", "bksp": "BackSpace",
    "delete": "Delete", "del": "Delete", "forwarddelete": "Delete", "insert": "Insert",
    "home": "Home", "end": "End", "pageup": "Page_Up", "pgup": "Page_Up", "page_up": "Page_Up",
    "pagedown": "Page_Down", "pgdn": "Page_Down", "page_down": "Page_Down",
    "left": "Left", "right": "Right", "up": "Up", "down": "Down",
    "arrowleft": "Left", "arrowright": "Right", "arrowup": "Up", "arrowdown": "Down",
    "menu": "Menu", "capslock": "Caps_Lock", "printscreen": "Print",
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
    "minus": "minus", "equal": "equal", "equals": "equal", "comma": "comma", "period": "period",
    "slash": "slash", "backslash": "backslash", "semicolon": "semicolon", "quote": "apostrophe",
    "backtick": "grave", "grave": "grave", "plus": "plus",
}
LINUX_MODIFIERS = {"ctrl": "Control_L", "control": "Control_L", "shift": "Shift_L", "alt": "Alt_L",
                   "option": "Alt_L", "opt": "Alt_L", "cmd": "Super_L", "command": "Super_L",
                   "super": "Super_L", "meta": "Super_L", "win": "Super_L"}
BUTTONS = {"left": 272, "right": 273, "middle": 274}
NO_INPUT = ("inspect", "point", "say", "done", "note", "task")


class LineError(ValueError):
    pass


def tokens(line):
    """Split one command line the lenient way Freefall's parser does (bullets, numbering,
    backticks, click(10, 20), smart quotes)."""
    text = re.sub(r"^\d+[.)]\s+", "", line.strip().lstrip("-*• "))
    text = text.strip("`").strip().replace("“", '"').replace("”", '"')
    text = re.sub(r"^(\w+)\((.*)\)$", lambda m: m[1] + " " + m[2], text)
    if not re.match(r"^(type|open|say|done|note)\b", text):
        text = text.replace(",", " ")
    try:
        return shlex.split(text)
    except ValueError as exc:
        raise LineError("Could not read this line.") from exc


def keysyms(combo):
    """ "ctrl+shift+t" -> keysyms. Every part but the last must be a modifier."""
    from gi.repository import Gdk
    parts = [p for p in combo.replace(" ", "").split("+") if p]
    if combo.endswith("++"):
        parts.append("+")
    if not parts:
        raise LineError("press needs a key.")
    lowered = [p.lower() for p in parts]
    symbols = []
    for part, low in zip(parts[:-1], lowered[:-1]):
        if low not in LINUX_MODIFIERS:
            raise LineError(f"Unknown modifier {part}.")
        symbols.append(Gdk.keyval_from_name(LINUX_MODIFIERS[low]))
    last, low = parts[-1], lowered[-1]
    if low in LINUX_MODIFIERS:
        symbols.append(Gdk.keyval_from_name(LINUX_MODIFIERS[low]))
    elif low in LINUX_KEYS:
        symbols.append(Gdk.keyval_from_name(LINUX_KEYS[low]))
    elif len(last) == 1 and last.isprintable():
        if len(parts) > 1 and last.isalpha():
            last = last.upper() if "shift" in lowered else last.lower()
        symbols.append(Gdk.unicode_to_keyval(ord(last)))
    else:
        raise LineError(f"Unknown key {last}.")
    if any(s in (0, 0xFFFFFF) for s in symbols):
        raise LineError("Unknown key.")
    return symbols


def open_target(name):
    """Open an installed app by its name, or a folder, without a shell."""
    from gi.repository import Gio
    wanted = name.strip().casefold()
    path = Path(os.path.expanduser(name.strip()))
    folders = {"home": Path.home(), "downloads": Path.home() / "Downloads", "documents": Path.home() / "Documents",
               "desktop": Path.home() / "Desktop", "pictures": Path.home() / "Pictures", "music": Path.home() / "Music",
               "videos": Path.home() / "Videos"}
    if wanted in folders or (path.is_absolute() and path.is_dir()):
        Gio.AppInfo.launch_default_for_uri(folders.get(wanted, path).as_uri(), None)
        return
    apps = [a for a in Gio.AppInfo.get_all() if a.should_show()]
    for match in (lambda a: a.get_display_name().casefold() == wanted,
                  lambda a: (a.get_id() or "").casefold().removesuffix(".desktop").split(".")[-1] == wanted,
                  lambda a: a.get_display_name().casefold().startswith(wanted)):
        found = next((a for a in apps if match(a)), None)
        if found:
            found.launch([], None)
            return
    raise LineError(f"No installed app named {name}.")


class Executor:
    """Runs one brain command line through the approved portal session."""
    def __init__(self, desktop, size, private_pid=0):
        self.desktop = desktop
        self.size = size              # (width, height) of the frames the brain sees
        self.private_pid = private_pid
        self.held_keys = []
        self.held_names = []
        self.mouse_down = None

    def held(self):
        return [*self.held_names, *(["mouse"] if self.mouse_down else [])]

    def run(self, cmd):
        line, mode = cmd.get("line", ""), cmd.get("mode", "drive")
        parts = tokens(line)
        if not parts:
            raise LineError("Empty line.")
        verb, args = parts[0].lower(), parts[1:]
        if mode == "guide" and verb not in ("point", "inspect", "wait"):
            raise LineError("Guide never acts.")
        if mode == "dry-run" or verb in NO_INPUT:
            return
        d = self.desktop
        d.view = self.size
        if self.private_pid:
            self.stay_in_app(verb, args)
        try:
            if verb in ("click", "double", "move"):
                x, y = float(args[0]), float(args[1])
                button = next((a for a in args[2:] if a in BUTTONS), "left")
                repeat = next((int(a[1:]) for a in args[2:] if re.fullmatch(r"x[1-3]", a)), 1)
                if verb == "move":
                    d.pointer(x, y, "move")
                elif verb == "double" or (button == "left" and repeat == 2):
                    d.pointer(x, y, "double")
                else:
                    for _ in range(repeat if button == "left" else 1):
                        d.pointer(x, y, button)
            elif verb == "drag":
                d.pointer(float(args[0]), float(args[1]), "drag", float(args[2]), float(args[3]))
            elif verb == "scroll":
                x, y, dx, dy = (float(a) for a in args[:4])
                d.pointer(x, y, "move")
                for axis, amount in ((0, dy), (1, dx)):
                    steps = round(amount / SCROLL_PX_PER_STEP) or ((1 if amount > 0 else -1) if amount else 0)
                    if steps:
                        d.notify("PointerAxisDiscrete", "ui", axis, max(-30, min(30, steps)))
            elif verb == "type":
                text = " ".join(args)
                if not text:
                    raise LineError("type needs text.")
                d.check(for_input=True)
                d.type_text(text[:2000])
            elif verb == "press":
                d.check(for_input=True)
                d.chord(keysyms(args[0] if args else ""))
            elif verb == "hold" and args and args[0] == "mouse":
                button = BUTTONS.get(args[1] if len(args) > 1 else "left", 272)
                d.notify("PointerButton", "iu", button, 1)
                self.mouse_down = button
            elif verb == "release" and args and args[0] == "mouse":
                if self.mouse_down:
                    d.notify("PointerButton", "iu", self.mouse_down, 0)
                    self.mouse_down = None
            elif verb == "hold":
                for symbol in keysyms(args[0] if args else ""):
                    d.notify("KeyboardKeysym", "iu", symbol, 1)
                    self.held_keys.append(symbol)
                self.held_names.append(args[0].lower())
            elif verb == "release":
                with suppress(ValueError):
                    self.held_names.remove(args[0].lower() if args else "")
                for symbol in reversed(keysyms(args[0] if args else "")):
                    if symbol in self.held_keys:
                        d.notify("KeyboardKeysym", "iu", symbol, 0)
                        self.held_keys.remove(symbol)
            elif verb == "wait":
                d.delay(min(10.0, max(0.0, float(args[0]) / 1000)))
            elif verb == "open":
                open_target(" ".join(args))
            else:
                raise LineError(f"“{verb}” is not available on Linux yet.")
        except LineError:
            raise
        except (IndexError, ValueError) as exc:
            raise LineError(f"Could not read “{line[:60]}”.") from exc

    def stay_in_app(self, verb, args):
        """Private mode: the pointer only lands on the app's visible pixels, keys only go to
        it while it is in front, and nothing else is opened. Refuses otherwise."""
        import elements
        if verb == "open":
            raise LineError("off_target_app: Private mode works in one app only.")
        if verb in ("click", "double", "move", "drag", "scroll"):
            mask = elements.private_mask(self.private_pid, self.size)
            points = [(args[0], args[1])] + ([(args[2], args[3])] if verb == "drag" else [])
            for x, y in points:
                try:
                    px, py = int(float(x)), int(float(y))
                except ValueError:
                    raise LineError("Could not read the point.") from None
                inside = 0 <= px < self.size[0] and 0 <= py < self.size[1]
                if mask is None or not inside or mask.getpixel((px, py)) == 0:
                    raise LineError("off_target_app: that point is outside the shared app.")
        elif verb in ("type", "press", "hold"):
            front = elements.frontmost(exclude_pid=os.getpid())
            if not front or front["pid"] != self.private_pid:
                raise LineError("off_target_app: the shared app is not in front.")

    def release_all(self):
        released = []
        if self.mouse_down:
            with suppress(Exception):
                self.desktop.notify("PointerButton", "iu", self.mouse_down, 0)
            released.append("mouse")
        for symbol in reversed(self.held_keys):
            with suppress(Exception):
                self.desktop.notify("KeyboardKeysym", "iu", symbol, 0)
            released.append(str(symbol))
        self.held_keys.clear()
        self.held_names.clear()
        self.mouse_down = None
        return released


# ---------------------------------------------------------------- frames

class Frames:
    """Changed frames from the PipeWire stream, downscaled to FRAME_WIDTH, as JPEG."""
    def __init__(self, capture, width=FRAME_WIDTH, private_pid=0):
        self.capture = capture
        self.width = width
        self.private_pid = private_pid    # Private mode: only this process's windows are shown
        self.size = None
        self.last = None              # (digest, jpeg, sent_at)

    def grab(self):
        from PIL import Image
        sample, native = self.capture.sample()
        captured = time.monotonic()
        image = self.capture.frame(sample, native)
        if image.width > self.width:
            image = image.resize((self.width, round(image.height * self.width / image.width)),
                                 Image.Resampling.BILINEAR)
        if self.private_pid:
            import elements
            mask = elements.private_mask(self.private_pid, image.size)
            black = Image.new(image.mode, image.size, 0)
            # No window report means nothing is known to be safe to show: send black.
            image = Image.composite(image, black, mask) if mask is not None else black
        digest = hashlib.blake2b(image.tobytes()[::97], digest_size=12).digest()
        self.size = image.size
        if self.last and self.last[0] == digest:
            return None, captured
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=80)
        return (digest, out.getvalue()), captured


# ---------------------------------------------------------------- the job

# The one refusal the brain does not end a Drive task for: it waits for a new frame and plans
# again. Anything else, even an app name it got slightly wrong, stops the whole task.
LOOK_AGAIN = "stale_target"
ANSWER_SECONDS = 25.0     # for OpenSky's own question; the brain waits 30 s for a step's result
# Words in a request that already give permission for a button with that meaning. They count only
# as an instruction ("then send it"), not as a thing ("open the email"). Paying is never in here.
SAID = [("send|message|text|email|e-mail|reply", ""), ("submit|apply", ""), ("post|publish|share|tweet", ""),
        ("delete|erase|remove|discard|clear|empty", "without saving|(?:do not|don['’]?t) save")]
ORDER = (r"(?:^|[,.;:]|\b(?:and|then|to|please|now|also|just|you|or)\b)\s*(?:click|press)?\s*(?:the\s+)?"
         r"(?:%s)\b")
SAID = [(re.compile(rf"\b(?:{verbs})\b", re.I),
         re.compile(ORDER % verbs + (rf"|\b(?:{phrases})\b" if phrases else ""), re.I)) for verbs, phrases in SAID]
REFUSED = re.compile(r"\b(?:do not|don['’]?t|never|without|not)\s+(?!sav)[^,.;]*", re.I)
PAYS = re.compile(r"\b(?:pay|payment|buy|purchase|order|transfer|checkout)\b", re.I)
CLOSE_TASK = re.compile(r"(?:^|[,.;:]|\b(?:and|then|to|please|now|also|just|you)\b)\s*(?:close|quit|exit)\b", re.I)
CLOSE_KEYS = re.compile(r"press (?:ctrl\+(?:shift\+)?[wq]|alt\+f4)(?: \(.*\))?$", re.I)


def asked_for(task, label):
    """The request itself tells OpenSky to do what this button does."""
    said = REFUSED.sub(" ", task)
    return not PAYS.search(label) and any(button.search(label) and order.search(said) for button, order in SAID)


DRAW_VERBS = {"box", "highlight", "circle", "ellipse", "line", "arrow", "stroke", "step", "label", "card",
              "text", "pen", "marker", "erase", "answer", "clear", "point_at"}
SCALED = ("x", "y", "w", "h", "r", "x1", "y1", "x2", "y2")
# First words that can start a drawing line (Freefall's verbs, aliases and `ink ` prefix).
DRAW_WORDS = DRAW_VERBS | {"point", "ink", "rect", "rectangle", "oval", "polyline", "highlighter", "badge",
                           "eraser", "callout"}


def freefall_parser(engine=None):
    """Freefall's own line parser from the installed engine (pure Python), so drawings are read
    exactly as the brain writes them. None when the engine is missing."""
    import sys
    site = Path(engine or BRAIN.engine) / "python/lib/python3.12/site-packages"
    if not (site / "freefall/commands.py").is_file():
        return None
    if str(site) not in sys.path:
        sys.path.append(str(site))  # appended: never shadows OpenSky's own modules
    try:
        from freefall import commands
    except Exception:
        return None
    return commands


def drawing(line, frame, screen, engine=None):
    """A drawing line as {shape, ...} in screen pixels, or None when it is not a drawing."""
    parser = freefall_parser(engine)
    if parser is None:
        return None
    try:
        parsed = parser.parse_line(line, width=frame[0], height=frame[1])
    except Exception:
        return None
    if parsed is None or getattr(parsed, "verb", None) not in DRAW_VERBS:
        return None
    kx, ky = screen[0] / frame[0], screen[1] / frame[1]
    spec = {"shape": "point" if parsed.verb == "point_at" else parsed.verb}
    for key, value in parsed.args.items():
        if key in SCALED and isinstance(value, (int, float)):
            value = round(value * (ky if key in ("y", "h", "y1", "y2") else kx), 1)
            if key == "r":
                value = round(parsed.args[key] * (kx + ky) / 2, 1)
        elif key in ("points", "moves") and isinstance(value, list):
            value = [[round(px * kx, 1), round(py * ky, 1)] for px, py in value]
        elif key in ("text", "label"):
            value = str(value)[:600]
        elif key not in ("n", "color", "keep", "id", "width", "straight", "speed", "icon"):
            continue
        spec[key] = value
    return spec


def focus_reader():
    """elements.focus, or None where the accessibility bus is missing."""
    try:
        import elements
    except (ImportError, ValueError):
        return None

    def read():
        # Accessibility trees belong to other apps and can be broken in any way. The focus
        # report is an extra hint for the planner: a bad tree must never end the task.
        try:
            return elements.focus()
        except Exception:
            return None
    return read


def request_text(task, resuming=False, earlier=()):
    """What the planner is asked. Only the user's own words are added: a request here carries
    the user's authority, so planner replies and screen text never go in."""
    if resuming:
        return (f"{task}\n(This continues a task that was interrupted. Some of it may already be done: "
                "look at the screen and carry on from there. Do not repeat finished steps.)")
    earlier = [" ".join(text.split())[:300] for text in earlier if text.strip()][-3:]
    if not earlier:
        return task
    asked = "; ".join(f"“{text}”" for text in earlier)
    return (f"{task}\n(Only to understand words like “it”, “there” or “my profile”: before this I asked "
            f"{asked}. Do not do those again unless this request says so.)")


class FastJob(Job):
    """A Drive task planned by the Freefall brain. Same contract as Job: emit(kind, value)."""
    engine = "fast"

    def __init__(self, task, emit, history=(), mode="drive"):
        super().__init__(task, emit, history)
        self.brain = BRAIN
        self.earlier = ()             # the user's previous requests, for "it" and "there"
        self.mode = mode if mode in ("drive", "guide") else "drive"
        self.answers, self.approvals = {}, {}
        self.pending_confirm = None
        self.asked = set()            # commands the user already approved through the planner's gate
        self.ws = None
        self.send_lock = threading.Lock()
        self.t0 = time.monotonic()
        self.seq = 0
        self.task_id = None
        self.says = []
        self.timings = {}
        self.last_cmd = None          # cmd_id of the last line run, for ax_focus.after_cmd
        self.pause_reason = ""
        self.focus_misses = 0
        self.previous = ""            # the last verb; the brain sends one line per message
        self.misses = 0               # lines in a row that could not be carried out
        self.targets = {}             # cmd_id -> screen point, so a question can be shown at its step
        self.lines = []               # (line, outcome) for diagnostics and history; no screen data
        self.clocks = {}              # cmd_id -> Freefall's six clocks (ms)
        self.cmd_index = {}           # cmd_id -> index in self.lines
        self.prompts = 0
        self.careful = settings()["confirm"]   # False: the request itself is the permission
        self.line_seconds = {}        # index in lines -> what each line took, including the planner's thinking
        self.line_mark = None

    def now(self):
        return time.monotonic() - self.t0

    def send(self, kind, **data):
        envelope = {"type": kind, "id": "c_" + secrets.token_hex(8), "ts": self.now(), "data": data}
        with self.send_lock:
            self.ws.send(json.dumps(envelope))

    def send_frame(self, jpeg, size, captured):
        with self.send_lock:
            self.seq += 1
            self.ws.send(HEADER.pack(1, self.now(), self.seq) + jpeg)
            self.ws.send(json.dumps({"type": "media.frame.meta", "id": "c_" + secrets.token_hex(8), "ts": self.now(),
                                     "data": {"seq": self.seq, "width": size[0], "height": size[1], "display": 1,
                                              "captured": max(0.0, min(captured - self.t0, self.now()))}}))

    def answer(self, confirm_id, approved):
        """Called from the UI thread with the user's choice for one confirmation."""
        event = self.answers.get(confirm_id)
        if event:
            self.approvals[confirm_id] = approved is True
            event.set()

    def execute(self, tmp):
        raise RuntimeError("Fast Drive needs desktop access.")

    def run(self):
        from portal import Paused
        session = self.desktop
        try:
            if session is None:
                raise RuntimeError("Fast Drive needs desktop access.")
            session.check()
            session.active_job = self
            if session.guard is None:
                session.monitor(ocr=False)
            else:
                session.arm()
            self.progress("Starting the planner")
            started = time.monotonic()
            url, token = self.brain.ensure(provider_spec(self.model), self.cancel)
            self.timings["brain_ready"] = round(time.monotonic() - started, 2)
            self.converse(session, url, token)
        except InterruptedError:
            pass
        except Paused:
            self.pause.set()
        except Exception as exc:
            if not self.cancel.is_set():
                self.error = str(exc) or type(exc).__name__
        finally:
            if session is not None:
                session.active_job = None
                used = getattr(session.guard, "reason", "")
                if self.pause.is_set() and isinstance(used, str) and used:
                    self.pause_reason = f"You {used}, so I paused."
                keep = (not session.expired() and not self.cancel.is_set()
                        and (self.pause.is_set() or (self.completed and not self.error)))
                if keep:
                    session.park()    # sharing stays approved for the next task, input is off
                    self.returned = session
                else:
                    session.close()
                self.desktop = None
        self.remember()
        if self.cancel.is_set():
            self.emit("stopped", "Task stopped. Completed actions were not undone.")
        elif self.pause.is_set():
            self.emit("paused", self.pause_words())
        elif self.error:
            self.emit("failed", self.error)
        else:
            self.emit("finished", self.result or "Done.")

    def pause_words(self):
        reason = self.pause_reason if self.pause_reason.startswith("You ") or \
            "OpenSky has focus" in self.pause_reason else "Paused."
        return reason + " Continue picks up from the current screen."

    def remember(self):
        """One history entry: the request, outcome, timings and the lines run (typed text
        only as its length). Never frames. A failure to save never affects the task."""
        if not self.lines and not self.result and not self.error:
            return
        index = {i: cmd for cmd, i in self.cmd_index.items()}
        outcome = ("stopped" if self.cancel.is_set() else "paused" if self.pause.is_set()
                   else "failed" if self.error else "finished")
        entry = {"at": round(time.time()), "task": self.task[:2000], "mode": self.mode, "outcome": outcome,
                 "result": (self.pause_words() if outcome == "paused" else self.error or self.result or "")[:300],
                 "seconds": round(time.monotonic() - self.t0, 1) if getattr(self, "t0", None) else 0,
                 "target": (self.target or {}).get("app", "") if getattr(self, "target", None) else "",
                 "timings": dict(self.timings),
                 "steps": [{"line": public_line(line), "outcome": outcome_[:60],
                            "clocks": self.clocks.get(index.get(i, ""), {})}
                           for i, (line, outcome_) in enumerate(self.lines[:HISTORY_STEPS])]}
        with suppress(Exception):
            record_task(entry)

    def progress(self, text):
        self.steps.append(text)
        self.emit("progress", text)

    def to_screen(self, executor, x, y):
        """Frame pixels (what the brain sees) to screen pixels (what the overlay draws on)."""
        frame_w, frame_h = executor.size
        screen_w, screen_h = executor.desktop.logical or executor.desktop.native
        return (x * screen_w / frame_w, y * screen_h / frame_h)

    def wait_for_panel(self, limit=.6):
        """OpenSky minimizes itself when a task starts; act only once it has let go of focus."""
        end = time.monotonic() + limit
        while self.panel_focused.is_set() and time.monotonic() < end:
            if self.cancel.wait(.02):
                return

    def converse(self, session, url, token):
        from websockets.sync.client import connect
        self.wait_for_panel()
        if self.cancel.wait(.25):  # let the minimize animation finish before the first frame
            return
        self.target = None
        if settings()["private"]:
            import elements
            self.target = elements.frontmost(exclude_pid=os.getpid())
            if not self.target or not self.target["app"]:
                raise RuntimeError("Private mode needs the activity overlay and an app in front. "
                                   "Click the app you want OpenSky to use, then ask again.")
            self.emit("progress", f"Private mode: only {self.target['app']}")
        frames = Frames(session.capture, private_pid=self.target["pid"] if self.target else 0)
        self.frames = frames
        first, captured = frames.grab()
        executor = Executor(session, frames.size, private_pid=self.target["pid"] if self.target else 0)
        logical = session.logical or session.native
        nonce = secrets.token_hex(24)
        with connect(url, max_size=32 * 1024 * 1024, open_timeout=8) as ws:
            self.ws = ws
            self.send("session.create", client="OpenSky/linux", platform="linux", mode=self.mode,
                      modes=["dry-run", "drive", "guide"], drive_consent=True, confirmations=self.careful,
                      capture="app" if self.target else "screen", input_backend="gnome-remote-desktop",
                      **({"target_app": self.target["app"]} if self.target else {}),
                      displays=[{"id": 1, "width_pt": logical[0], "height_pt": logical[1],
                                 "scale": session.native[0] / logical[0], "origin": [0, 0]}],
                      capabilities=["draw"], owner_nonce=nonce, owner_proof=owner_proof(token, OWNER_APP, nonce))
            created = json.loads(ws.recv(timeout=15))
            if created.get("type") == "error":
                raise RuntimeError(created.get("data", {}).get("message", "The planner refused the session."))
            proof = created.get("data", {}).get("owner_proof")
            if created.get("type") != "session.created" or not isinstance(proof, str) or not hmac.compare_digest(
                    proof, owner_proof(token, OWNER_BRAIN, nonce)):
                raise RuntimeError("Not OpenSky's planner. Stopped before sending the screen.")
            frames.last = (first[0], first[1], time.monotonic())
            self.send_frame(first[1], frames.size, captured)
            read = focus_reader()
            self.report_state(executor, read() if read else None)
            stop_frames = threading.Event()
            pump = threading.Thread(target=self.pump, args=(frames, stop_frames), daemon=True, name="opensky-frames")
            pump.start()
            watcher = threading.Thread(target=self.watch_focus, args=(executor, stop_frames), daemon=True,
                                       name="opensky-focus")
            watcher.start()
            asked = time.monotonic()
            self.send("input.text.append", text=request_text(self.task, self.resuming, self.earlier))
            try:
                self.listen(ws, executor, asked)
            finally:
                stop_frames.set()
                released = executor.release_all()
                if self.cancel.is_set() or self.pause.is_set():
                    with suppress(Exception):
                        self.send("computer.input.nack", scope="escape" if self.cancel.is_set() else "user-input",
                                  cmd_ids=[], released=released)
                pump.join(timeout=1)

    def report_state(self, executor, focus):
        """client.state: held keys, consent, and the focused element so the brain's safety
        gate knows what Space or Return would press. Never a field's value."""
        state = {"held": executor.held(), "drive_consent": True}
        # The app in front (its name only): per-app notes apply there, and Private mode
        # inserts only into the shared app.
        import elements
        front = elements.frontmost(exclude_pid=os.getpid())
        if front or getattr(self, "target", None):
            state["frontmost_app"] = front["app"] if front else ""
        if focus:
            state["ax_focus"] = dict(focus, **({"after_cmd": self.last_cmd} if self.last_cmd else {}))
        self.send("client.state", **state)

    def watch_focus(self, executor, stop):
        """Report focus when it changes and at least every second: the brain trusts a report
        only once it arrived 1.2 s after the last line that could move focus."""
        read = focus_reader()
        last, sent = None, 0.0
        while not stop.wait(.35):
            try:
                now = read() if read else None
                key = (json.dumps(now, sort_keys=True), self.last_cmd, tuple(executor.held()))
                if key != last or time.monotonic() - sent >= 1.0:
                    self.report_state(executor, now)
                    last, sent = key, time.monotonic()
            except Exception:
                if stop.is_set():
                    return

    def pump(self, frames, stop):
        while not stop.wait(FRAME_POLL):
            try:
                grabbed, captured = frames.grab()
                if grabbed:
                    frames.last = (grabbed[0], grabbed[1], time.monotonic())
                    self.send_frame(grabbed[1], frames.size, captured)
                elif frames.last and time.monotonic() - frames.last[2] >= HEARTBEAT:
                    frames.last = (frames.last[0], frames.last[1], time.monotonic())
                    self.send_frame(frames.last[1], frames.size, captured)
            except Exception:
                if stop.is_set():
                    return
                time.sleep(.2)

    def listen(self, ws, executor, asked):
        from portal import Paused
        session = executor.desktop
        while True:
            if self.cancel.is_set():
                return
            if session.paused.is_set() and not session.parked:
                self.pause.set()
                return
            try:
                raw = ws.recv(timeout=.1)
            except TimeoutError:
                continue
            if isinstance(raw, bytes):
                continue                      # agent voice: Phase 3
            event = json.loads(raw)
            kind, data = event.get("type"), event.get("data") or {}
            if kind == "computer.label.updated":
                label = str(data.get("label", ""))
                if label and label not in ("Listening", "Ready"):
                    self.emit("progress", label[:120])
            elif kind == "task.updated":
                if self.handle_task(data, asked):
                    return
            elif kind == "clock.report":
                if isinstance(data.get("cmd_id"), str):
                    self.clocks[data["cmd_id"]] = {k: round(float(data[k]), 1) for k in CLOCK_KEYS
                                                   if isinstance(data.get(k), (int, float))}
            elif kind == "say":
                text = str(data.get("text", ""))[:600]
                if text:
                    self.says.append(text)
                    self.result = text
                    self.emit("progress", text)
            elif kind == "computer.safety.started":
                target = data.get("target") or {}
                if isinstance(target.get("x"), (int, float)) and isinstance(target.get("y"), (int, float)):
                    point = self.to_screen(executor, target["x"], target["y"])
                    if isinstance(data.get("cmd_id"), str):
                        self.targets[data["cmd_id"]] = point
                    self.emit("target", point)
            elif kind == "computer.commands":
                if self.run_commands(data, executor, asked, Paused):
                    return
            elif kind == "confirm.request":
                self.confirm(data)
            elif kind == "error":
                message = str(data.get("message", ""))[:200]
                if self.task_id is None:
                    raise RuntimeError(message or "The planner could not start the task.")
                self.emit("progress", message)

    def handle_task(self, data, asked):
        """True when this task ended."""
        if self.task_id is None and data.get("origin", "user") == "user":
            self.task_id = data.get("task_id")
        if data.get("task_id") != self.task_id:
            return False
        notes = data.get("notes")
        note = notes[-1] if isinstance(notes, list) and notes else notes if isinstance(notes, str) else ""
        if note:
            # Instant commands report their own line ("instant: scroll ... (ok)"): not a reply.
            self.result = "Done." if str(note).startswith("instant:") else str(note)[:600]
        if data.get("state") not in ("done", "stopped"):
            return False
        self.timings["task"] = round(time.monotonic() - asked, 2)
        if data["state"] == "done":
            self.completed = True
            self.result = self.result or (self.says[-1] if self.says else "Done.")
        elif not self.cancel.is_set() and not self.pause.is_set():
            self.error = self.result or "The planner stopped the task."
        return True

    def run_commands(self, data, executor, asked, Paused):
        """Run each line in order and report. True when the user took over."""
        results = []
        for cmd in data.get("cmds", []):
            if self.cancel.is_set():
                break
            if self.previous in SETTLES:
                # A calculator replaces its entry after Return; text typed in the same
                # instant was lost in the nested benchmark (chain case).
                time.sleep(SETTLE)
            # Closing a window can hand focus to OpenSky for a moment before the app's
            # dialog takes it: wait for that instead of pausing the task.
            self.wait_for_panel()
            self.timings.setdefault("first_action", round(time.monotonic() - asked, 2))
            self.lines.append([str(cmd.get("line", ""))[:120], "…"])
            self.cmd_index[str(cmd.get("cmd_id", ""))] = len(self.lines) - 1
            try:
                verb = ((tokens(cmd.get("line", "")) or ["?"])[0]).lower()
            except LineError:
                verb = "?"
            self.previous = verb
            spec = None
            if verb in DRAW_WORDS:
                spec = drawing(cmd.get("line", ""), executor.size,
                               executor.desktop.logical or executor.desktop.native, self.brain.engine)
            if spec is not None:
                self.emit("draw", spec)
                self.lines[-1][1] = "drawn"
                self.time_line(asked)
                results.append({"cmd_id": cmd["cmd_id"], "ok": True, "at": self.now()})
                continue
            label = self.risky_click(executor, cmd)
            if label and not self.ask("opensky-" + secrets.token_hex(8), f"click “{label}”", ANSWER_SECONDS,
                                      at=self.targets.get(cmd.get("cmd_id"))):
                self.lines[-1][1] = "not approved"
                for rest in data.get("cmds", [])[len(results):]:
                    results.append({"cmd_id": rest["cmd_id"], "ok": False, "at": self.now(),
                                    "error": f"The user did not approve clicking {label}. Do not try it another way."})
                break
            self.emit("action", ("started", "freefall_" + verb, {}))
            pressed = getattr(executor.desktop, "presses", 0)
            try:
                try:
                    executor.run(cmd)
                except Paused as exc:
                    # A click that closes its window hands focus to OpenSky before the click
                    # returns. It was carried out: calling it refused failed finished tasks.
                    if not ("OpenSky has focus" in str(exc) and verb in ("click", "press")
                            and getattr(executor.desktop, "presses", 0) > pressed and not self.cancel.is_set()):
                        raise
                    self.pause.clear()
            except Paused as exc:
                if "OpenSky has focus" in str(exc) and self.focus_misses < 2 and not self.cancel.is_set():
                    # The target window went away (closed, or a draft closed without asking) and
                    # OpenSky is in front. No input was sent: let the brain look again instead of
                    # handing control back. Three in a row still pauses.
                    self.focus_misses += 1
                    self.pause.clear()
                    self.lines[-1][1] = "refused: OpenSky window in front"
                    results.append({"cmd_id": cmd["cmd_id"], "ok": False, "at": self.now(),
                                    "error": LOOK_AGAIN})
                    for rest in data.get("cmds", [])[len(results):]:
                        results.append({"cmd_id": rest["cmd_id"], "ok": False, "at": self.now(),
                                        "error": "skipped: the screen changed"})
                    break
                self.pause_reason = str(exc)
                self.lines[-1][1] = "paused: " + str(exc)[:80]
                results.append({"cmd_id": cmd["cmd_id"], "ok": False, "at": self.now(), "error": "user-input"})
                self.send("computer.command.results", results=results)
                self.pause.set()
                return True
            except Exception as exc:
                # Nothing was sent for a line that could not be read or an app that is not there.
                self.misses += 1
                again = isinstance(exc, LineError) and self.misses <= 2 and "off_target_app" not in str(exc)
                results.append({"cmd_id": cmd["cmd_id"], "ok": False, "at": self.now(),
                                "error": LOOK_AGAIN if again else str(exc)[:200] or "failed"})
                self.lines[-1][1] = "failed: " + str(exc)[:80]
                self.time_line(asked)
                self.emit("action", ("failed", "freefall_" + verb, {}))
            else:
                self.focus_misses = self.misses = 0
                self.lines[-1][1] = "ok"
                self.time_line(asked)
                self.last_cmd = cmd["cmd_id"]
                results.append({"cmd_id": cmd["cmd_id"], "ok": True, "at": self.now()})
                self.emit("action", ("completed", "freefall_" + verb, {}))
            self.last_activity = time.monotonic()
        self.send("computer.command.results", results=results)
        return False

    def time_line(self, asked):
        now = time.monotonic()
        self.line_seconds[len(self.lines) - 1] = round(now - (self.line_mark or asked), 1)
        self.line_mark = now

    def confirm(self, data):
        """The brain asks before sending, deleting, paying or a password. Never approve by timeout."""
        confirm_id = data.get("confirm_id")
        if not isinstance(confirm_id, str):
            return
        try:
            countdown = max(10.0, min(300.0, float(data.get("countdown_s") or 60)))
        except (TypeError, ValueError):
            countdown = 60.0
        summary = str(data.get("summary", ""))[:200]
        # The brain always asks before keys that close a window. "Close the editor" already said so.
        said = not self.careful and CLOSE_KEYS.match(summary) and CLOSE_TASK.search(REFUSED.sub(" ", self.task))
        approved = bool(said) and not self.cancel.is_set() or self.ask(
            confirm_id, summary, countdown, self.targets.get(data.get("cmd_id")))
        if approved and data.get("cmd_id"):
            self.asked.add(data["cmd_id"])
        self.send("confirm.reply", confirm_id=confirm_id, approved=approved)

    def ask(self, confirm_id, summary, countdown=60.0, at=None):
        """Show one approval and wait. Only a click on Approve returns True."""
        event = self.answers[confirm_id] = threading.Event()
        self.prompts += 1
        self.pending_confirm = {"id": confirm_id, "summary": summary, "countdown": countdown, "at": at}
        # Answering means using the mouse or keyboard. That is not a takeover: stop watching
        # until there is an answer, or every approved step would pause its own task.
        session = self.desktop
        watching = bool(session is not None and session.guard and not session.paused.is_set())
        if watching:
            session.guard.disarm()
        self.emit("confirm", self.pending_confirm)
        limit = time.monotonic() + countdown  # the countdown the user sees; running out means no
        while not event.wait(.1):
            if self.cancel.is_set() or self.pause.is_set() or time.monotonic() > limit:
                break
        answered = event.is_set()
        approved = self.approvals.pop(confirm_id, False) is True and not self.cancel.is_set()
        self.answers.pop(confirm_id, None)
        self.pending_confirm = None
        if watching and not self.cancel.is_set() and not self.pause.is_set():
            session.arm()
        if not answered and not self.cancel.is_set() and not self.pause.is_set():
            self.emit("confirm_expired", confirm_id)
        return approved

    def risky_click(self, executor, cmd):
        """The label under a click that would send, delete, discard, pay…, or "". The planner's
        own gate only sees coordinates on Linux, so OpenSky reads the button itself."""
        from access import RISK, requested_action
        from vision import labels_at
        try:
            verb, *args = tokens(cmd.get("line", ""))
            if verb.lower() not in ("click", "double") or cmd.get("mode", "drive") != "drive" \
                    or cmd.get("cmd_id") in self.asked or {"right", "middle"} & set(args[2:]):
                return ""
            sample, native = executor.desktop.capture.sample()
            image = executor.desktop.capture.frame(sample, native)
            x = float(args[0]) * native[0] / executor.size[0]
            y = float(args[1]) * native[1] / executor.size[1]
            labels = labels_at(image, x, y, self.cancel)
        except (LineError, ValueError, IndexError, TypeError, OSError, RuntimeError):
            return ""       # nothing readable: the planner's own gate still applies
        return next((label[:40] for label in labels if len(label.split()) <= 4 and RISK.match(label)
                     and label.casefold() != requested_action(self.task)
                     and (self.careful or not asked_for(self.task, label))), "")
