"""OpenSky's local voice commands. No shell evaluation, arbitrary key injection or cloud ASR."""
from contextlib import closing
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import queue
import re
import select
import subprocess
import threading
import time
from urllib.parse import quote_plus

from gi.repository import Gio, GLib
from interrupt import subscribe_stop
try:
    from gi.repository.GioUnix import DesktopAppInfo
except ImportError:
    from gi.repository.Gio import DesktopAppInfo

from setup_voice import VAD, WHISPER
from portal import Paused, Session, key_symbols

MODEL = Path(__file__).resolve().parent / "models/vosk-model-small-en-us-0.15"
RATE = 16000
APPS = {
    "calculator": "org.gnome.Calculator.desktop",
    "files": "org.gnome.Nautilus.desktop",
    "settings": "org.gnome.Settings.desktop",
    "text editor": "org.gnome.TextEditor.desktop",
    "brave": "brave_brave.desktop",
    "firefox": "firefox_firefox.desktop",
    "only office": "onlyoffice-desktopeditors.desktop",
}
SITES = {
    "youtube": "https://www.youtube.com/",
    "facebook": "https://www.facebook.com/",
    "chess": "https://www.chess.com/",
    "canva": "https://www.canva.com/",
    "github": "https://github.com/",
    "google": "https://www.google.com/",
    "browser": "https://www.google.com/",
}
# Also opened at once, without a planner. Kept out of SITES, whose names are the offline
# recognizer's fixed vocabulary.
WEB = {**SITES,
    "instagram": "https://www.instagram.com/",
    "linkedin": "https://www.linkedin.com/feed/",
    "linkedin profile": "https://www.linkedin.com/in/me/",
    "linkedin jobs": "https://www.linkedin.com/jobs/",
    "chatgpt": "https://chatgpt.com/",
    "claude": "https://claude.ai/new",
    "gemini": "https://gemini.google.com/app",
    "gmail": "https://mail.google.com/",
    "google drive": "https://drive.google.com/",
    "google docs": "https://docs.google.com/document/",
    "google maps": "https://www.google.com/maps",
    "google calendar": "https://calendar.google.com/",
    "whatsapp": "https://web.whatsapp.com/",
    "messenger": "https://www.messenger.com/",
    "twitter": "https://x.com/home",
    "reddit": "https://www.reddit.com/",
    "netflix": "https://www.netflix.com/",
    "wikipedia": "https://www.wikipedia.org/",
}
SITE_NAMES = {"y t": "youtube", "yt": "youtube", "you tube": "youtube", "face book": "facebook",
              "fb": "facebook", "f b": "facebook", "git hub": "github", "can va": "canva",
              "can v a": "canva", "insta": "instagram", "insta gram": "instagram",
              "linked in": "linkedin", "linked in profile": "linkedin profile",
              "linked in jobs": "linkedin jobs", "chat gpt": "chatgpt", "chat g p t": "chatgpt",
              "g mail": "gmail", "email": "gmail", "whats app": "whatsapp", "maps": "google maps"}
SEARCH = {"search": "https://www.google.com/search?q=",
          "search youtube": "https://www.youtube.com/results?search_query="}
# Avoid bare printable keys, Return, close-window shortcuts and any shell or dictation tool.
SHORTCUTS = {
    "switch window": ("Tab", ["alt"]),
    "show desktop": ("d", ["super"]),
    "new tab": ("t", ["ctrl"]),
    "next tab": ("Tab", ["ctrl"]),
    "previous tab": ("Tab", ["ctrl", "shift"]),
    "zoom in": ("plus", ["ctrl"]),
    "zoom out": ("-", ["ctrl"]),
    "reset zoom": ("0", ["ctrl"]),
    "page down": ("Page_Down", []),
    "page up": ("Page_Up", []),
}
SCROLL = {"scroll up": -4, "scroll down": 4}
ALIASES = {"open you tube": "open youtube", "open can va": "open canva",
           "open can v a": "open canva", "open git hub": "open github",
           "open fire fox": "open firefox", "search you tube": "search youtube",
           "ask code x": "ask codex", "ask code": "ask codex",
           "switch windows": "switch window", "open file manager": "open files",
           "open editor": "open text editor",
           "open brave browser": "open brave", "open face book": "open facebook",
           "open chess dot com": "open chess", "stop sharing": "stop",
           "stop listening": "stop", "pause listening": "pause", "wait": "pause", "hold on": "pause"}
COMMANDS = {*SHORTCUTS, *SCROLL, "again", "a little more", *SEARCH, "ask codex", "stop", "pause",
            "confirm", "cancel", "show commands",
            *("open " + name for name in (*APPS, *SITES))}
GRAMMAR = sorted({prefix + cmd for cmd in COMMANDS.union(ALIASES) if cmd != "open canva"
                  for prefix in ("", "sky ", "open sky ")} | {"[unk]"})


def command(heard):
    text = " ".join(re.sub(r"[.,!?]", " ", heard.lower()).split())
    text = re.sub(r"^(?:hey )?(?:open ?)?sky(?:e)? ", "", text)
    text = re.sub(r"^please | please$", "", text)
    text = re.sub(r"^open (?:the|my) ", "open ", text)
    text = text.replace("open chess com", "open chess dot com")
    action = ALIASES.get(text, text)
    return action if action in COMMANDS else None


def scroll_command(heard):
    """Only whole, untargeted page commands may go straight to the focused app."""
    text = " ".join(re.sub(r"[.,!?।]", " ", heard.lower()).split())
    text = re.sub(r"^(?:hey )?(?:open ?)?skye? ", "", text)
    text = re.sub(r"^(?:can you |could you |please )+", "", text)
    text = re.sub(r" please$", "", text)
    match = re.fullmatch(r"(?:scroll(?: (?:this|the) page)?|page) (up|down)(?: one page)?", text)
    if match:
        return "scroll " + match[1]
    match = re.fullmatch(r"(নিচে|নীচে|উপরে|ওপরে) স্ক্রল (?:করো|করুন|করে দাও)", text)
    if match:
        return "scroll down" if match[1] in ("নিচে", "নীচে") else "scroll up"
    return None


# Screen regions are inset to avoid triggering desktop hot corners. Movement
# never implies a click. Named elements and compound requests need the planner.
POINTER_REGIONS = {
    "center": (.5, .5), "top left": (.12, .12), "top right": (.88, .12),
    "bottom left": (.12, .88), "bottom right": (.88, .88),
    "top center": (.5, .12), "bottom center": (.5, .88),
    "center left": (.12, .5), "center right": (.88, .5),
}

QUICK_KEYS = frozenset({"switch window", "show desktop", "new tab", "next tab",
                        "previous tab", "zoom in", "zoom out", "reset zoom"})


def navigation_command(heard):
    """Accept one complete, untargeted request. Never infer the app for a compound task."""
    scroll = scroll_command(heard)
    if scroll:
        return scroll
    words = " ".join(heard.lower().strip(" .!?।").split())
    words = re.sub(r"^(?:(?:hey )?(?:open ?)?sky[, ]+)?(?:please |can you |could you )*", "", words)
    words = re.sub(r" please$", "", words)
    move = re.fullmatch(r"move (?:my |the )?(?:cursor|mouse|pointer) to (?:the )?"
                        r"([a-z -]+?)(?: corner)?(?: of (?:the |my )?screen)?", words)
    if move:
        region = move[1].replace("-", " ").replace("centre", "center").replace("middle", "center")
        if region in POINTER_REGIONS:
            return "move pointer to " + region
    if re.fullmatch(r"(?:minimi[sz]e|hide) (?:all (?:of )?(?:the |my )?(?:apps|windows|applications)|everything)", words):
        return "show desktop"
    words = {"open a new tab": "new tab", "open new tab": "new tab",
             "switch windows": "switch window", "switch to the next tab": "next tab",
             "go to the next tab": "next tab", "go to the previous tab": "previous tab",
             "switch to the previous tab": "previous tab", "show the desktop": "show desktop",
             "reset the zoom": "reset zoom"}.get(words, words)
    return words if words in QUICK_KEYS else None


@dataclass(frozen=True)
class Launch:
    name: str
    browser: str = ""
    query: str = ""      # words to search for on `name`, only ever as an encoded parameter
    then: tuple = ()     # further launches from the same request, in order
    app: str = ""        # desktop file of an installed app, taken from the system's own list

    def execute(self):
        # Only dictionary values reach an installed app. Never forward transcribed URLs.
        url = (SEARCH["search youtube" if self.name == "youtube" else "search"] + quote_plus(self.query)
               if self.query else WEB.get(self.name))
        if self.app:
            open_installed(self.app, self.name)
        elif not url:
            open_app(self.name)
        elif self.browser:
            open_app(self.browser, url)
        else:
            open_url(url)
        for step in self.then:
            step.execute()

    def words(self):
        """What it does, for the status line."""
        steps = (self, *self.then)
        shown = [("Searching " if step.query else "Opening ")
                 + (step.name if step.app else PROPER.get(step.name, step.name.title()))
                 for step in steps]
        return ", then ".join([shown[0], *(row[0].lower() + row[1:] for row in shown[1:])])


PROPER = {"youtube": "YouTube", "github": "GitHub", "linkedin": "LinkedIn", "chatgpt": "ChatGPT",
          "linkedin profile": "your LinkedIn profile", "linkedin jobs": "LinkedIn jobs",
          "whatsapp": "WhatsApp", "chess": "Chess.com", "only office": "ONLYOFFICE", "browser": "browser"}


def direct_requests(text, recent_browser=""):
    """"Open Brave and go to Instagram, then go to LinkedIn": one Launch when every part is one,
    None as soon as any part needs the planner."""
    steps = []
    for part in re.split(r"[,.;]?\s+(?:and\s+)?then\s+", text.strip(), flags=re.I):
        step = direct_request(part, recent_browser)
        if not step:
            return None
        recent_browser = step.browser or (step.name if step.name in ("brave", "firefox") else recent_browser)
        steps.append(step)
    if len(steps) > 1 and len(steps) <= 5:
        # "Open Brave, then go to Instagram": opening the page already opens the browser.
        if steps[0].name in ("brave", "firefox") and steps[1].browser == steps[0].name:
            steps.pop(0)
        return Launch(steps[0].name, steps[0].browser, steps[0].query, tuple(steps[1:]))
    return steps[0] if len(steps) == 1 else None


def direct_request(heard, recent_browser=""):
    """Match the whole request. Extra instructions and unlisted targets need review."""
    text = " ".join(re.sub(r"[.,!?]", " ", heard.lower()).split())
    text = re.sub(r"^(?:hey )?(?:open ?)?skye? ", "", text)
    text = re.sub(r"^(?:please |can you |could you |actually |now )+", "", text)
    text = re.sub(r" please$", "", text)
    text = re.sub(r" on (?:my|this|the) (?:computer|pc|desktop)$", "", text)
    text = re.sub(r"\b(?:fire fox|firefox)\b", "firefox", text)
    text = re.sub(r"\b(brave|firefox) browser\b", r"\1", text)
    browser = ""
    first = re.fullmatch(r"(?:open|launch|start) (?:the )?(brave|firefox) and (?:then )?(.+)", text)
    last = re.fullmatch(r"(.+) (?:in|on|using|with) (?:the |my )?(brave|firefox)", text)
    if first:
        browser, text = first.groups()
    elif last:
        text, browser = last.groups()
    search = (re.fullmatch(r"(?:search|look up) (?:for )?(.+?) (?:on|in|using|with) (google|youtube|you tube)", text)
              or re.fullmatch(r"(?:search|open|go to) (google|youtube|you tube) (?:and search |for )(?:for )?(.+)", text))
    if search:
        a, b = search.groups()
        site, query = (b, a) if b in ("google", "youtube", "you tube") else (a, b)
        # "search X and open the first result" is more than a search.
        if len(query) <= 120 and not re.search(r"\b(?:and|then) (?:open|click|play|go|tell|find|read|send|copy|save|show)\b", query):
            return Launch(site.replace(" ", ""), browser or recent_browser, query)
        return None
    match = re.fullmatch(r"(open|start|launch|play|go to|visit|switch to) (?:the |my )?(.+)", text)
    if not match:
        return None
    verb, target = match.groups()
    site = re.sub(r" (?:dot )?com$", "", target)
    site = SITE_NAMES.get(site, site)
    if site in WEB and (site != "browser" or (not browser and target == site)):
        return Launch(site, browser or (recent_browser if site != "browser" else ""))
    app = ALIASES.get("open " + target, "open " + target)[5:]
    app = re.sub(r" (?:app|application)$", "", app)
    if not browser and app in APPS and (verb in ("open", "start", "launch")
                                        or (verb in ("go to", "switch to") and app in ("brave", "firefox"))):
        return Launch(app)
    if not browser and verb in ("open", "start", "launch"):
        return installed_app(app)
    return None


NICKNAMES = {"vs code": "visual studio code", "vscode": "visual studio code", "v s code": "visual studio code"}
_apps = (0.0, {})        # (read at, {spoken name: (desktop id, display name)})


def installed_app(words):
    """A Launch for the one installed app with exactly this name, else None: a name that is only
    close, or shared by two apps, is left to the planner."""
    global _apps
    if time.monotonic() - _apps[0] > 30 or not _apps[1]:
        found = {}
        for info in Gio.AppInfo.get_all():
            if not info.should_show() or not info.get_id():
                continue
            shown = info.get_display_name()
            name = " ".join(re.sub(r"[.,!?]", " ", shown.lower()).split())
            for spoken in {name, re.sub(r" media player$", "", name)}:
                found.setdefault(spoken, []).append((info.get_id(), shown))
        _apps = (time.monotonic(), {name: rows[0] for name, rows in found.items() if len(rows) == 1})
    row = _apps[1].get(NICKNAMES.get(words, words)) if len(words) > 2 else None
    return Launch(row[1], app=row[0]) if row else None


def open_installed(app_id, name):
    app = next((a for a in Gio.AppInfo.get_all() if a.get_id() == app_id), None)
    if not app or not app.launch([], None):
        raise RuntimeError(f"Could not open {name}. Check that it is installed.")


def replacement(heard, previous):
    """Recognize a short correction, never treat unrelated background speech as a task."""
    text = " ".join(re.sub(r"[.,!?]", " ", heard.lower()).split())
    text = re.sub(r"^(?:sky |no |actually |instead |i mean )+", "", text)
    match = re.fullmatch(r"(?:(?:open|go to|switch to|change to|make that) )?"
                         r"(facebook|face book|f ?b|youtube|you tube|y ?t)(?: instead)?", text)
    if match:
        site = "Facebook" if match[1].startswith("f") else "YouTube"
        browser = " in Brave" if re.search(r"\bbrave\b", previous, re.I) else ""
        if re.search(r"\b(?:youtube|you tube|y ?t)\b", previous, re.I) and site == "Facebook":
            return ("If the YouTube video from this task is playing, pause it. "
                    "Open Facebook" + browser + ". Leave other tabs unchanged.")
        return "Open " + site + browser + "."
    change = re.fullmatch(
        r"(?:sky )?(?:change (?:the )?task to|instead(?: do)?|switch task to|"
        r"actually|i mean|no|now|then)[, ]+(.+)", heard.strip(), re.I)
    if change and 1 < len(change[1]) <= 300 and change[1].isprintable():
        return change[1]
    return None


def pulse(*args):
    try:
        return subprocess.check_output(["/usr/bin/pactl", *args], encoding="utf8",
                                       env={**os.environ, "LC_ALL": "C"},
                                       stderr=subprocess.DEVNULL, timeout=2).strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("Check PipeWire or PulseAudio and pulseaudio-utils.") from error


def microphones():
    """List available inputs without recording or exposing monitor streams."""
    return {row["name"]: row for row in json.loads(pulse("-f", "json", "list", "sources"))
            if not row["name"].endswith(".monitor")
            and row["properties"].get("device.class") != "monitor"
            and row["properties"].get("media.class") != "Audio/Sink"
            and not any(port.get("name") == row.get("active_port")
                        and port.get("availability") == "not available"
                        for port in row.get("ports", []))}


def check_device(device):
    info = microphones().get(device)
    if not info:
        raise RuntimeError("Microphone unavailable. Choose a new input and start again.")
    if info["mute"]:
        raise RuntimeError("Your microphone is muted. Unmute it in Settings → Sound.")
    return info["index"]


def open_app(name, url=None):
    ids = {"brave": ("brave-browser.desktop", "com.brave.Browser.desktop"),
           "firefox": ("firefox.desktop", "org.mozilla.firefox.desktop")}
    app = None
    for app_id in (APPS[name], *ids.get(name, ())):
        try:
            app = DesktopAppInfo.new(app_id)
        except TypeError:
            pass
        if not app and app_id.endswith(("_brave.desktop", "_firefox.desktop")):
            path = Path("/var/lib/snapd/desktop/applications") / app_id
            if path.is_file():
                app = DesktopAppInfo.new_from_filename(str(path))
        if app and (url is None or app.supports_uris()):
            break
        app = None
    if not app or not (app.launch_uris([url], None) if url else app.launch([], None)):
        raise RuntimeError(f"Could not open {name}. Check that it is installed.")


def open_url(url):
    if not Gio.AppInfo.launch_default_for_uri(url, None):
        raise RuntimeError("Could not launch the default browser.")


def run_local(session, action, small=False):
    # Same permission, fresh-frame and physical takeover checks as the MCP tools.
    session.screenshot()
    session.check(for_input=True)
    region = action.removeprefix("move pointer to ")
    if region != action and region in POINTER_REGIONS:
        x, y = POINTER_REGIONS[region]
        width, height = session.view
        session.pointer(int(width * x), int(height * y), "move")
    elif action in SHORTCUTS:
        session.chord(key_symbols(*SHORTCUTS[action]))
    elif action in SCROLL:
        if small:
            session.notify("PointerAxisDiscrete", "ui", 0, SCROLL[action] // 2)
        else:
            # Page the focused view without positioning the pointer on a scaled monitor.
            session.chord(key_symbols(*SHORTCUTS[action.replace("scroll", "page")]))
    elif action.startswith("open "):
        name = action[5:]
        if name in APPS:
            open_app(name)
        elif name in SITES:
            open_url(SITES[name])
        else:
            raise ValueError("Unsupported app")
    else:
        raise ValueError("Unsupported command")


class SpeechDetector:
    """Silero VAD v6 processes 512 mono samples with 64 samples of previous context."""
    def __init__(self):
        import numpy as np
        import onnxruntime as rt
        options = rt.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1
        self.engine = rt.InferenceSession(str(VAD), options, providers=["CPUExecutionProvider"])
        self.context = np.zeros((1, 576), dtype=np.float32)
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.rate = np.array(RATE, dtype=np.int64)

    def score(self, frame):
        import numpy as np
        self.context[0, 64:] = np.frombuffer(frame, dtype="<i2") / 32768.
        score, self.state = self.engine.run(None, {
            "input": self.context, "state": self.state, "sr": self.rate})
        self.context[0, :64] = self.context[0, -64:]
        return float(score[0, 0])


class Decoder:
    """Stream a small command grammar. Recheck unclear speech with local Whisper."""
    FRAME = 1024  # 32 ms, 16 kHz, mono 16-bit PCM

    def __init__(self, cancelled=lambda: False, language="en"):
        import vosk
        from pywhispercpp.model import Model
        vosk.SetLogLevel(-1)
        weights = WHISPER if language == "en" else WHISPER.with_name("ggml-base.bin")
        if language != "en" and not weights.is_file():
            raise RuntimeError("Run .venv/bin/python -I install-languages.py for multilingual dictation.")
        if not (MODEL / "am/final.mdl").is_file() or not weights.is_file():
            raise RuntimeError("Speech models missing. Run ./install.sh again.")
        self.vad = SpeechDetector()
        self.model = vosk.Model(str(MODEL))
        self.vosk = vosk
        self.english = language == "en"
        self.whisper = Model(str(weights), language=language, no_timestamps=True, n_threads=min(5, os.cpu_count() or 2),
                             no_context=True, single_segment=True, max_tokens=96,
                             temperature_inc=0., print_progress=False, print_realtime=False,
                             redirect_whispercpp_logs_to=None)
        self.cancelled = cancelled
        self.reset()

    def reset(self, dictation=False):
        self.fed = False
        self.vad.state.fill(0)
        self.vad.context.fill(0)
        self.dictation = dictation
        self.rec = self.vosk.KaldiRecognizer(self.model, RATE, json.dumps(GRAMMAR))
        self.rec.SetWords(True)
        self.partial = ""
        self.pending = bytearray()
        self.audio = bytearray()
        self.speech = self.quiet = 0
        self.too_long = False

    def finalize(self):
        import numpy as np
        if self.too_long or self.cancelled():
            return "[phrase too long]", 0
        guess = None
        heard = ""
        if not self.dictation:
            result = json.loads(self.rec.FinalResult())
            heard = result.get("text", "")
            # A restricted grammar may drop the rest of a longer task.
            # Only interruption commands can bypass full transcription.
            guess = command(heard)
            if guess in ("pause", "stop"):
                return heard, 1.
        # Use the same bounded, in-memory utterance. Never write a recording.
        samples = np.frombuffer(self.audio, dtype="<i2").astype(np.float32)
        samples /= max(1000, float(np.max(np.abs(samples))) * 1.1)
        # The confidence score should describe words, not timestamp tokens.
        # Always reset the prompt on dictation. pywhispercpp retains overrides.
        hint = ("Open Brave, YouTube, Facebook, FB, Chess.com. Open calculator. Scroll down."
                if self.english and not self.dictation else "")
        segments = self.whisper.transcribe(samples, extract_probability=True, initial_prompt=hint,
                                           abort_callback=self.cancelled)
        text = " ".join(segment.text.strip() for segment in segments)
        probability = min((segment.probability for segment in segments), default=0)
        # A confirmation is never inferred from the restricted grammar alone.
        if not self.dictation and command(text) == "confirm" and guess != "confirm":
            return "[repeat confirm]", 0
        # If Whisper missed the requested browser, offer the longer interpretation
        # for review only. Never dispatch a shortcut from a truncated prefix.
        longer = direct_request(heard)
        if command(text) and longer and longer.browser and probability >= .55:
            return heard, min(probability, .64)
        return text or "[unclear speech]", probability

    def feed(self, data):
        self.pending.extend(data)
        while len(self.pending) >= self.FRAME:
            frame = bytes(self.pending[:self.FRAME])
            del self.pending[:self.FRAME]
            speaking = self.vad.score(frame) >= (.35 if self.speech else .55)
            if speaking:
                self.speech += 1
                self.quiet = 0
            else:
                self.quiet += 1
            if self.speech < 4 and self.quiet > 6:
                self.speech = 0
                self.audio = self.audio[-9 * self.FRAME:]
            if len(self.audio) >= RATE * 2 * 18:
                self.too_long = True
            if not self.too_long:
                self.audio.extend(frame)
                if self.speech >= 4:
                    if self.dictation:
                        self.partial = "Hearing your request…"
                    else:
                        # Include the initial consonant and a short lead-in.
                        self.rec.AcceptWaveform(frame if self.fed else bytes(self.audio))
                        self.fed = True
                        self.partial = json.loads(self.rec.PartialResult()).get("partial", "")
                        # Only a protective interruption may use a partial transcript.
                        if self.quiet >= 6 and command(self.partial) in ("stop", "pause"):
                            return self.partial, 1.
            if self.speech >= 4 and self.quiet >= 20:
                return self.finalize()
        return None


def verify_route(pid, expected):
    streams = json.loads(pulse("-f", "json", "list", "source-outputs"))
    matches = [s for s in streams if str(s["properties"].get("application.process.id")) == str(pid)]
    if len(matches) != 1 or str(matches[0].get("source")) != str(expected):
        raise RuntimeError("Audio was routed to a different input. Select a built-in microphone and retry.")


def listen(device, cancelled):
    """Close the audio pipe on every exit, including decoder errors and portal revocation."""
    if cancelled():
        return
    expected = check_device(device)
    args = ["/usr/bin/parec", "--raw", "--format=s16le", "--rate=16000", "--channels=1",
            "--latency-msec=50", "--client-name=OpenSky", "--stream-name=OpenSky voice",
            "--property=node.dont-fallback=true", "--property=node.dont-reconnect=true",
            "--device=" + device]
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as source:
        try:
            last = time.monotonic()
            verify_at = 0
            while not cancelled():
                ready, _, _ = select.select([source.stdout], [], [], .08)
                if not ready:
                    if time.monotonic() - last > 4:
                        raise RuntimeError("No audio arrived. Check the selected microphone.")
                    continue
                block = source.stdout.read(3200)
                if not block:
                    raise RuntimeError("Microphone disconnected or access denied.")
                last = time.monotonic()
                if last >= verify_at:
                    verify_route(source.pid, expected)
                    verify_at = last + .5
                yield block
        finally:
            if source.poll() is None:
                source.terminate()
                try:
                    source.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    source.kill()


@dataclass
class Request:
    kind: str
    expires: float
    text: str = ""


class VoiceSession:
    """One explicit consent, one portal, one decoder thread. Pausing releases the mic."""
    def __init__(self, emit, device, *, quick=False):
        self.device = device
        self.quick = quick
        self.browser = ""
        self.browser_until = 0
        self.emit = emit
        self.session = Session()
        self.resume = threading.Event()
        self.request = None
        self.last_scroll = None
        self.transfer = False
        self.review = ""
        self.confirmed_task = ""
        self.done = "Microphone and screen sharing are off."
        self.answers = queue.SimpleQueue()  # overlay confirm/cancel, handled on the voice thread

    def stop(self):
        self.session.closed.set()
        self.resume.set()

    def answer(self, confirm):
        """Answer a spoken preview from the overlay, exactly as if “confirm” or “cancel” was said."""
        self.answers.put("confirm" if confirm else "cancel")

    def pause(self):
        self.last_scroll = None
        self.browser = ""
        self.session.paused.set()

    def interrupted(self):
        guard = getattr(self.session, "guard", None)
        if guard is not None and not guard.thread.is_alive():
            self.pause()
        return self.session.expired() or self.session.paused.is_set()

    def status(self, message):
        self.emit("listening", message)

    def launch(self, target):
        if self.quick:
            self.session.check()
        else:
            self.session.screenshot()
            self.session.check(for_input=True)
        if self.interrupted():
            return
        target.execute()
        self.last_scroll = None
        self.browser = target.browser or (target.name if target.name in ("brave", "firefox") else "")
        self.browser_until = time.monotonic() + 15
        self.emit("action", "Open " + target.name)

    def handle(self, text, confidence):
        if self.interrupted() or not text:
            return
        action = scroll_command(text) or command(text)
        if action == "stop":
            self.stop()
            return
        if action == "pause":
            self.pause()
            return
        if not self.request:
            browser = self.browser if time.monotonic() < self.browser_until else ""
            target = direct_request(text, browser)
            if target and math.isfinite(confidence) and confidence >= (.55 if action else .65):
                self.launch(target)
                return
            if self.quick:
                self.status("Try “open YouTube in Brave” or “open calculator”. Say “stop” to finish.")
                return
        if action == "cancel":
            self.request = None
            self.status("Cancelled. Say another command.")
            return
        if self.request and time.monotonic() >= self.request.expires:
            self.request = None
            self.status("Request expired. Try again.")
            return
        if self.request and text == "[repeat confirm]":
            self.status("Please repeat “confirm” clearly, or say “cancel”.")
            return
        if self.request and not self.request.text:
            if text.startswith("[") or len(text) > 300 or not text.isprintable():
                self.request = None
                self.status("Could not capture that. Start again with a shorter phrase.")
                return
            if self.request.kind == "ask codex":
                self.review = text
                self.stop()
                return
            self.request.text = text
            self.request.expires = time.monotonic() + 20
            self.emit("preview", text)
            return
        if not self.request and not action and re.match(
                r"^(?:(?:hello|okay|thanks?|thank you(?: for watching)?|this is a test)[.!?]*$|"
                r"(?:do not|don't|never|i am going to)\b)", text.strip(), re.I):
            self.status("Listening for a command…")
            return
        if (not self.request and not action and math.isfinite(confidence)
                and confidence >= .55 and text.isprintable() and not text.startswith("[")
                and 1 <= len(text.strip()) <= 500 and any(c.isalpha() for c in text)):
            self.request = Request("desktop task", time.monotonic() + 20, text.strip())
            self.emit("task_preview", self.request.text)
            return
        if self.request and self.request.kind == "desktop task" and math.isfinite(confidence) and confidence >= .55:
            changed = replacement(text, self.request.text)
            if changed:
                self.request = Request("desktop task", time.monotonic() + 20, changed)
                self.emit("task_preview", changed)
                return
        if not action or not math.isfinite(confidence) or confidence < .55:
            self.request = None
            self.status(f"Heard “{text[:90]}”. Repeat your request closer to the microphone.")
            return
        if self.request:
            if action != "confirm":
                self.request = None
                self.status("Request cancelled. Say another command.")
                return
            request, self.request = self.request, None
            target = direct_request(request.text) if request.kind == "desktop task" else None
            if target:
                self.launch(target)
                return
            self.session.screenshot()
            self.session.check(for_input=True)
            if request.kind == "desktop task":
                self.confirmed_task = request.text
                if not self.transfer:
                    self.stop()
                return
            open_url(SEARCH[request.kind] + quote_plus(request.text))
            self.status("Search sent to the browser.")
        elif action in ("again", "a little more"):
            if self.last_scroll and time.monotonic() < self.last_scroll[1]:
                direction = self.last_scroll[0]
                run_local(self.session, direction, small=action == "a little more")
                self.emit("action", direction.capitalize())
            else:
                self.status("Say scroll up or scroll down first.")
        elif action in SEARCH or action == "ask codex":
            self.request = Request(action, time.monotonic() + 20)
            self.emit("dictate", action)
        elif action == "show commands":
            self.emit("show", "Listening for commands")
        elif action == "confirm":
            self.status("No request to confirm.")
        else:
            run_local(self.session, action)
            self.last_scroll = (action, time.monotonic() + 8) if action in SCROLL else None
            self.emit("action", action.capitalize())

    def stream(self, decoder, device):
        source_id = check_device(device)
        check_at = time.monotonic() + 1
        decoder.reset()
        meter_at = 0
        peak = 0
        last_sound = time.monotonic()
        started = False
        with closing(listen(device, self.interrupted)) as blocks:
            for block in blocks:
                if self.interrupted():
                    break
                if not started:
                    self.status("Try “open calculator”")
                    started = True
                now = time.monotonic()
                if now >= check_at:
                    if self.quick and not self.session.unlocked():
                        self.stop()
                        return
                    if not self.quick and self.session.capture.sample()[1] != self.session.native:
                        raise RuntimeError("Screen size changed. Start a new session.")
                    if check_device(device) != source_id:
                        raise RuntimeError("Microphone changed. Start again.")
                    check_at = now + 1
                if self.request and now >= self.request.expires:
                    self.request = None
                    decoder.reset()
                    self.status("Request expired. Say another command.")
                    continue
                result = decoder.feed(block)
                if not result and not self.answers.empty():
                    result = (self.answers.get(), 1.0)
                peak = max(peak, max(map(abs, memoryview(block).cast("h")), default=0))
                if now >= meter_at:
                    if peak >= 180:
                        last_sound = now
                    partial = decoder.partial
                    if now - last_sound > 5:
                        partial = "Very low input. Check the microphone or increase its volume."
                    self.emit("meter", (min(1, math.sqrt(peak/16000)), partial))
                    meter_at = now + .12
                    peak = 0
                if not result:
                    continue
                try:
                    self.handle(*result)
                except Paused:
                    self.pause()
                except (GLib.Error, ValueError, RuntimeError) as error:
                    self.request = None
                    self.status(str(error))
                if self.confirmed_task or self.interrupted():
                    break
                decoder.reset(bool(self.request and not self.request.text))

    def run(self):
        session = self.session
        try:
            device = self.device
            check_device(device)
            decoder = self.decoder = Decoder(self.interrupted)
            if session.closed.is_set():
                return
            if self.quick:
                session.check()
                session.subscriptions.append(subscribe_stop(session.bus, session.closed))
            else:
                self.emit("permission", "Select one monitor and allow keyboard and mouse control.")
                if not session.path:
                    session.start()
                if session.closed.is_set():
                    return
                session.monitor(ocr=False)
            while not session.expired() and not self.confirmed_task:
                if session.paused.is_set():
                    self.request = None
                    self.emit("paused", "Microphone off." if self.quick else
                              "Microphone off. Screen sharing is still on.")
                    while not session.expired() and not self.resume.wait(.1):
                        pass
                    if session.expired():
                        break
                    self.resume.clear()
                    if session.closed.wait(.4):
                        break
                    if self.quick:
                        session.check()
                        session.paused.clear()
                    else:
                        session.arm()
                    continue
                self.stream(decoder, device)
        except Exception as error:
            self.done = str(error) or "Voice could not start. Check your audio and desktop session."
        finally:
            try:
                if not (self.transfer and self.confirmed_task and not session.closed.is_set()):
                    session.close()
            finally:
                if self.confirmed_task:
                    self.emit("confirmed", self.confirmed_task)
                else:
                    self.emit("review" if self.review else "off", self.review or self.done)
