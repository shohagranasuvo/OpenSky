"""Live activity for the desktop overlay.

The hub turns OpenSky's real task, tool, voice and approval events into structured,
user-facing activity events. It holds the overlay state machine and publishes over the
application's existing D-Bus connection. Events go only to verified overlay clients
(GNOME Shell or the fallback window OpenSky started itself), never broadcast, because
they may carry the user's transcript and task.
"""
from collections import deque
import itertools
import json
import os
import re
import time
import uuid

from gi.repository import Gio, GLib

BUS_NAME = "org.opensky.Voice"
PATH = "/org/opensky/Activity"
INTERFACE = "org.opensky.Activity"
XML = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="Subscribe"><arg type="s" name="snapshot" direction="out"/></method>
    <method name="Unsubscribe"/>
    <method name="Command">
      <arg type="s" name="action" direction="in"/>
      <arg type="s" name="argument" direction="in"/>
      <arg type="b" name="accepted" direction="out"/>
      <arg type="s" name="message" direction="out"/>
    </method>
    <signal name="Event"><arg type="s" name="event"/></signal>
  </interface>
</node>"""

STATES = ("IDLE", "LISTENING", "PROCESSING", "EXECUTING", "SPEAKING", "WAITING_FOR_INPUT",
          "WAITING_FOR_APPROVAL", "PAUSED", "COMPLETED", "ERROR", "DISCONNECTED")
COMMANDS = ("approve", "reject", "cancel", "stop", "pause", "resume", "mic", "voice",
            "instruct", "show", "talk", "mode", "window", "quit")

# Fixed, user-facing wording for OpenSky's own status labels.
STATUS = {
    "Starting task": ("PROCESSING", "Processing your request…"),
    "Waiting for planner": ("PROCESSING", "Processing your request…"),
    "Planning": ("PROCESSING", "Planning the next step…"),
    "Replanning": ("PROCESSING", "Updating the plan…"),
    "Checking screen": ("PROCESSING", "Reading the current screen…"),
    "Reading screen": ("PROCESSING", "Reading the current screen…"),
    "Verifying result": ("PROCESSING", "Checking the result…"),
    "Checking issue": ("PROCESSING", "Checking a blocked step…"),
    "Checking access": ("PROCESSING", "Checking desktop access…"),
    "Waiting for Ubuntu": ("WAITING_FOR_APPROVAL", "Allow screen sharing in the Ubuntu prompt…"),
    "Connecting…": ("PROCESSING", "Connecting to the desktop…"),
    "Pressing keys": ("EXECUTING", "Pressing keys…"),
    "Using pointer": ("EXECUTING", "Using the pointer…"),
    "Moving pointer": ("EXECUTING", "Moving the pointer…"),
    "Clicking": ("EXECUTING", "Clicking…"),
    "Double-clicking": ("EXECUTING", "Double-clicking…"),
    "Right-clicking": ("EXECUTING", "Right-clicking…"),
    "Middle-clicking": ("EXECUTING", "Clicking…"),
    "Dragging": ("EXECUTING", "Dragging…"),
    "Scrolling": ("EXECUTING", "Scrolling…"),
    "Typing": ("EXECUTING", "Typing text…"),
    "Listening…": ("LISTENING", "Listening to your voice…"),
    "Hearing you": ("LISTENING", "Listening to your voice…"),
    "Starting mic": ("LISTENING", "Starting the microphone…"),
    "Transcribing…": ("PROCESSING", "Recognizing your speech…"),
    "Translating…": ("PROCESSING", "Translating your speech…"),
    "Mic on · Transcribing": ("PROCESSING", "Recognizing your speech…"),
    "Mic on · Translating": ("PROCESSING", "Translating your speech…"),
    "Switching tasks": ("PROCESSING", "Switching tasks…"),
    "Pausing…": ("PROCESSING", "Pausing…"),
    "Stopping…": ("PROCESSING", "Stopping…"),
    "Paused": ("PAUSED", "Paused. You have control."),
    "Voice error": ("ERROR", "Voice issue. Check OpenSky for details."),
}
# Speech recognition and connecting run before a task exists.
WITHOUT_TASK = ("Transcribing…", "Translating…", "Mic on · Transcribing", "Mic on · Translating",
                "Connecting…", "Waiting for Ubuntu", "Voice error")
SHORTCUTS = ("Scrolling down", "Scrolling up", "Showing desktop", "Zooming in", "Zooming out",
             "Resetting zoom", "Next tab", "Previous tab", "Switching windows")

SECRET = [
    (re.compile(r"(?i)\b(password|passwd|passcode|pin|otp|secret|token|api[ _-]?key|bearer)"
                r"(\s*(?:is|:|=)\s*)\S+"), r"\1\2[redacted]"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}"), "[redacted key]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat|xox[abprs]|glpat)[-_][A-Za-z0-9_-]{16,}"), "[redacted token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"), "[redacted token]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[redacted number]"),
    (re.compile(r"\b[A-Za-z0-9+/_-]{40,}={0,2}"), "[redacted]"),
]


def redact(text, limit=400):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__|`([^`]+)`", lambda m: next(g for g in m.groups() if g), text)
    for pattern, replacement in SECRET:
        text = pattern.sub(replacement, text)
    return text[:limit - 1] + "…" if len(text) > limit else text


def backend(environ=os.environ):
    """Which overlay to show: "extension" on GNOME Shell, "window" elsewhere, "" when off.
    OPENSKY_OVERLAY=off|window|extension overrides the detection."""
    choice = environ.get("OPENSKY_OVERLAY", "auto").strip().lower()
    if choice in ("0", "off", "no", "false", "none"):
        return ""
    if choice in ("window", "extension"):
        return choice
    desktop = environ.get("XDG_CURRENT_DESKTOP", "").lower().split(":")
    return "extension" if "gnome" in desktop else "window"


def describe_action(tool, args):
    """A short public description of one desktop tool call. Typed text is never shown."""
    args = args if isinstance(args, dict) else {}
    if tool in ("desktop_observe", "desktop_screenshot"):
        return "Reading the current screen…"
    if tool == "desktop_type":
        return "Typing text…"
    if tool == "desktop_control":
        name = redact(args.get("name") or "", 40)
        return f"Pressing “{name}”…" if name else "Pressing a control…"
    if tool == "desktop_key":
        key = str(args.get("key") or "")
        mods = [str(m).capitalize() for m in args.get("modifiers") or [] if isinstance(m, str)]
        combo = "+".join([*mods, key.replace("_", " ")]) if key else ""
        return f"Pressing {combo}…" if combo and len(combo) <= 30 else "Pressing keys…"
    if tool == "desktop_pointer":
        return {"move": "Moving the pointer…", "right": "Right-clicking…", "double": "Double-clicking…",
                "drag": "Dragging…"}.get(args.get("action"), "Clicking…")
    if tool == "desktop_scroll":
        return "Scrolling…"
    if tool == "desktop_sequence":
        steps = args.get("steps") if isinstance(args.get("steps"), list) else []
        kinds = {s.get("action") for s in steps if isinstance(s, dict)}
        if kinds == {"type"}:
            return "Typing text…"
        return f"Running {len(steps)} steps…" if len(steps) > 1 else "Running a step…"
    if tool in ("desktop_start", "desktop_status"):
        return "Checking desktop access…"
    return "Working…"


def executing(tool):
    return tool in ("desktop_type", "desktop_control", "desktop_key", "desktop_pointer",
                    "desktop_scroll", "desktop_sequence")


class Hub:
    """Single owner of overlay state. Call from the GTK main thread only."""

    def __init__(self, connection, command):
        self.connection = connection
        self.command = command          # callable(action, argument) -> (bool, str)
        self.session_id = uuid.uuid4().hex[:12]
        self.sequence = itertools.count(1)
        self.subscribers = {}           # unique name -> NameOwnerChanged subscription
        self.trusted_pids = set()       # fallback overlay processes OpenSky started
        self.registration = 0
        self.closed = False
        self.task_id = ""
        self.timeline = deque(maxlen=14)
        self.last_level = self.last_speech = 0.0
        self.last_key = None
        self.decay = 0
        self.state = {
            "state": "IDLE", "message": "Ready for your next instruction.", "task": "",
            "instruction": "", "response": "", "partial": "", "approval": None,
            "mic": "off", "level": 0.0, "controlling": False, "mode": "drive", "speaking": False,
            "controls": {"pause": False, "resume": False, "stop": False},
        }
        if connection is None:
            return
        info = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
        try:
            self.registration = connection.register_object(PATH, info, self._call, None, None)
        except (GLib.Error, TypeError):
            self.registration = 0

    # ---- transport -------------------------------------------------------------------
    def close(self):
        for name in list(self.subscribers):
            self._drop(name)
        if self.registration and self.connection:
            self.connection.unregister_object(self.registration)
            self.registration = 0
        self._cancel_settle()

    def closing(self):
        """Quit: every overlay takes its icon off the screen now, before the slower cleanup."""
        self._cancel_settle()
        self.publish("session.closing", "", state="DISCONNECTED", timeline=False)
        self.closed = True  # a worker that ends late must not bring the icon back

    def _trusted(self, sender):
        try:
            reply = self.connection.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "GetConnectionUnixProcessID", GLib.Variant("(s)", (sender,)),
                GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 500, None)
            pid = reply.unpack()[0]
            if pid in self.trusted_pids:
                return True
            exe = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
            return exe == "gnome-shell" and os.stat(f"/proc/{pid}").st_uid == os.getuid()
        except (GLib.Error, OSError):
            return False

    def _call(self, connection, sender, path, interface, method, params, invocation):
        if not self._trusted(sender):
            invocation.return_dbus_error("org.opensky.Activity.Denied", "Not an OpenSky overlay.")
            return
        if method == "Subscribe":
            if sender not in self.subscribers:
                self.subscribers[sender] = connection.signal_subscribe(
                    "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                    "/org/freedesktop/DBus", sender, Gio.DBusSignalFlags.NONE,
                    self._owner_changed, None)
            invocation.return_value(GLib.Variant("(s)", (json.dumps(self.snapshot(), ensure_ascii=False),)))
        elif method == "Unsubscribe":
            self._drop(sender)
            invocation.return_value(None)
        elif method == "Command":
            action, argument = params.unpack()
            if action not in COMMANDS:
                invocation.return_value(GLib.Variant("(bs)", (False, "Unknown command.")))
                return
            try:
                accepted, message = self.command(action, argument[:16000 if action == "window" else 2000])
            except Exception as exc:  # A UI command must never crash OpenSky.
                accepted, message = False, redact(exc, 160)
            invocation.return_value(GLib.Variant("(bs)", (bool(accepted), message or "")))

    def _owner_changed(self, connection, sender, path, interface, signal, params, *_):
        name, old, new = params.unpack()
        if name in self.subscribers and not new:
            self._drop(name)

    def _drop(self, name):
        subscription = self.subscribers.pop(name, None)
        if subscription and self.connection:
            self.connection.signal_unsubscribe(subscription)

    def snapshot(self):
        return {"type": "snapshot", "session_id": self.session_id, "task_id": self.task_id,
                "sequence": next(self.sequence), "timestamp": time.time(),
                "timeline": list(self.timeline), **self.state}

    def _send(self, event):
        if not self.connection or not self.subscribers:
            return
        payload = GLib.Variant("(s)", (json.dumps(event, ensure_ascii=False),))
        for name in list(self.subscribers):
            try:
                self.connection.emit_signal(name, PATH, INTERFACE, "Event", payload)
            except GLib.Error:
                self._drop(name)

    # ---- events ----------------------------------------------------------------------
    def publish(self, kind, message="", *, state=None, timeline=True, **fields):
        if self.closed:
            return None
        message = redact(message)
        if kind != "microphone.level":
            key = (kind, message, state, json.dumps(fields, sort_keys=True, default=str))
            if key == self.last_key:
                return None  # duplicate of the previous event
            self.last_key = key
        if state:
            self.state["state"] = state
        if message:
            self.state["message"] = message
        for name, value in fields.items():
            if name in self.state:
                self.state[name] = value
        event = {"type": kind, "session_id": self.session_id, "task_id": self.task_id,
                 "sequence": next(self.sequence), "timestamp": time.time(),
                 "message": message, **fields, "status": self.state["state"],
                 "state": self.state["state"], "controls": self.state["controls"],
                 "mic": self.state["mic"], "controlling": self.state["controlling"],
                 "mode": self.state["mode"]}
        if timeline and message:
            self.timeline.append({"time": event["timestamp"], "type": kind, "message": message})
        self._send(event)
        return event

    def _settle(self, seconds, state="IDLE", message="Ready for your next instruction."):
        self._cancel_settle()
        expected = self.state["state"]

        def back():
            self.decay = 0
            if self.state["state"] == expected and not self.state["approval"]:
                self.publish("session.ready", message, state=state, timeline=False)
            return False
        self.decay = GLib.timeout_add_seconds(seconds, back)

    def _cancel_settle(self):
        if self.decay:
            GLib.source_remove(self.decay)
            self.decay = 0

    def mode_changed(self, mode):
        """Drive, Guide, … as chosen in OpenSky; the overlay's switch follows it."""
        self.publish("session.mode", "", timeline=False, mode=mode)

    def controls(self, *, pause=False, resume=False, stop=False):
        self.state["controls"] = {"pause": pause, "resume": resume, "stop": stop}

    def task_started(self, task, *, controlling):
        self._cancel_settle()
        self.task_id = uuid.uuid4().hex[:12]
        self.controls(pause=True, stop=True)
        self.publish("task.started", "Processing your request…", state="PROCESSING",
                     task=redact(task, 300), instruction=redact(task, 300), response="",
                     partial="", approval=None, controlling=controlling)

    def status(self, label):
        if label in STATUS:
            state, message = STATUS[label]
            if self.state["approval"] and state != "WAITING_FOR_APPROVAL":
                return
            if state in ("PROCESSING", "EXECUTING", "PAUSED") and not self.task_id and label not in WITHOUT_TASK:
                return
            if state == "LISTENING" and self.task_id:
                return  # The task's own progress is more useful than "listening".
            if state == "PAUSED" and self.state["state"] == "PAUSED":
                return  # keep the specific reason already shown
            self._cancel_settle()
            self.publish("task.progress" if self.task_id else "session.status", message, state=state,
                         timeline=state != "LISTENING")
        elif label.startswith("Opening ") or label in SHORTCUTS:
            self._cancel_settle()
            self.publish("action.started", label + "…", state="EXECUTING")

    def progress(self, text):
        """Planner commentary or step labels. Already user-facing; redacted again."""
        from background import TOOLS
        from topbar import STEPS
        if text in TOOLS.values() and text not in STEPS:
            return  # the structured action event already described this step
        if text in STEPS:
            return self.status(STEPS[text])
        if self.state["approval"]:
            return
        current = self.state["state"]
        self.publish("task.progress", text, state=current if current in ("PROCESSING", "EXECUTING")
                     else "PROCESSING")

    def action(self, phase, tool, args=None):
        if self.state["approval"]:
            return
        message = describe_action(tool, args)
        if phase == "started":
            self.publish("action.started", message,
                         state="EXECUTING" if executing(tool) else "PROCESSING", tool=tool)
        elif phase == "failed":
            self.publish("action.failed", "A step was blocked. Checking the screen…",
                         state="PROCESSING", tool=tool)
        else:
            self.publish("action.completed", message.rstrip("…") + " done.", state="PROCESSING",
                         tool=tool, timeline=False)

    def companion(self, x, y):
        """Where the next action lands, in screen pixels: the overlay's companion flies there.
        Not kept in the timeline; it only moves the pointer drawing."""
        if self.state["approval"]:
            return None
        return self.publish("companion.target", "", timeline=False,
                            target={"x": round(float(x)), "y": round(float(y))})

    def speech(self, level):
        """How loud the spoken reply is right now, 0..1; None when it ends."""
        now = time.monotonic()
        if self.closed or level is not None and now - self.last_speech < .04:
            return None
        self.last_speech = now
        speaking, self.state["speaking"] = level is not None, level is not None
        event = {"type": "speech.level", "session_id": self.session_id, "sequence": next(self.sequence),
                 "speaking": speaking, "level": round(max(0.0, min(1.0, level or 0.0)), 3)}
        self._send(event)
        return event

    def draw(self, spec):
        """A Guide drawing in screen pixels (Freefall's draw grammar, parsed). Labels are redacted
        like every other overlay text."""
        spec = dict(spec)
        for key in ("text", "label"):
            if key in spec:
                spec[key] = "\n".join(redact(line, 300) for line in str(spec[key]).split("\n")[:12])[:600]
        return self.publish("companion.draw", "", timeline=False, ink=spec)

    def approval(self, kind, title, detail="", options=("approve", "reject", "cancel"), *, countdown=0, at=None):
        """countdown: seconds until the request counts as declined (never as approved).
        at: the screen point of the step it is about, for the companion's confirmation pill."""
        self._cancel_settle()
        request = {"id": uuid.uuid4().hex[:10], "kind": kind, "title": redact(title, 160),
                   "detail": redact(detail, 400), "options": list(options)}
        if countdown:
            request["deadline"] = time.time() + float(countdown)
        if at:
            request["at"] = {"x": round(float(at[0])), "y": round(float(at[1]))}
        self.publish("approval.required", request["title"], state="WAITING_FOR_APPROVAL",
                     approval=request)
        return request["id"]

    def pending(self, approval_id=""):
        request = self.state["approval"]
        if request and (not approval_id or approval_id == request["id"]):
            return request
        return None

    def resolve(self, outcome, message=""):
        request = self.state["approval"]
        if not request:
            return
        text = message or {"approve": "Approved.", "reject": "Rejected.", "cancel": "Cancelled."}.get(outcome, outcome)
        self.publish("approval.resolved", text, state="PROCESSING" if self.task_id else "IDLE",
                     approval=None, approval_id=request["id"], outcome=outcome)

    def paused(self, message):
        self.controls(resume=True, stop=True)
        self.publish("task.paused", message, state="PAUSED", controlling=False)

    def resumed(self):
        self.controls(pause=True, stop=True)
        self.publish("task.resumed", "Resuming the task…", state="PROCESSING")

    def finished(self, kind, message):
        self.controls()
        if kind == "finished":
            self.publish("assistant.message", message, state="SPEAKING", response=redact(message, 600),
                         controlling=False, approval=None)
            self.publish("task.completed", "Task completed.", state="COMPLETED")
            self._settle(8)
        elif kind == "stopped":
            self.publish("task.cancelled", "Task stopped. Completed actions were not undone.",
                         state="IDLE", controlling=False, approval=None)
            self._settle(4)
        elif kind == "paused":
            self.paused(message)
        else:
            self.publish("task.failed", message or "Task failed.", state="ERROR", controlling=False,
                         response=redact(message, 600), approval=None)
            self._settle(12)
        if kind != "paused":
            self.task_id = ""

    def idle(self):
        """The main window went back to its idle screen with no task or approval."""
        if self.task_id or self.state["approval"] or self.state["state"] in ("COMPLETED", "ERROR", "SPEAKING"):
            return
        self.controls()
        self.publish("session.ready", "Ready for your next instruction.",
                     state="LISTENING" if self.state["mic"] == "listening" else "IDLE",
                     controlling=False, timeline=False)

    def say(self, message, *, waiting=False):
        self._cancel_settle()
        self.publish("assistant.message", message, state="WAITING_FOR_INPUT" if waiting else "SPEAKING",
                     response=redact(message, 600))

    def warn(self, message):
        self.publish("assistant.message", message, state="ERROR", response=redact(message, 600),
                     level="warning")
        self._settle(10)

    # ---- microphone ------------------------------------------------------------------
    def microphone(self, mode, message=""):
        """mode: listening, muted or off."""
        if mode == self.state["mic"] and not message:
            return
        kind = "microphone.started" if mode == "listening" else "microphone.stopped"
        busy = self.task_id or self.state["approval"]
        state = None if busy else ("LISTENING" if mode == "listening" else "IDLE")
        default = {"listening": "Listening to your voice…", "muted": "Microphone muted.",
                   "off": "Microphone off."}[mode]
        self.publish(kind, message or default, state=state, mic=mode, level=0.0,
                     partial=self.state["partial"] if mode == "listening" else "", timeline=False)

    def level(self, value):
        """Real microphone peak, 0..1. At most about 15 updates per second."""
        now = time.monotonic()
        if now - self.last_level < 0.066 or not self.subscribers:
            return
        self.last_level = now
        self.state["level"] = round(max(0.0, min(1.0, float(value))), 3)
        self.publish("microphone.level", level=self.state["level"], timeline=False)

    def partial(self, text):
        text = redact(text, 300)
        if text and text != self.state["partial"]:
            self.publish("transcript.partial", "", partial=text, timeline=False)

    def final(self, text):
        text = redact(text, 300)
        if text:
            self.publish("transcript.final", f"You said: {text}", instruction=text, partial="")
