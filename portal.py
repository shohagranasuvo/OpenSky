"""One user-approved GNOME RemoteDesktop + ScreenCast session."""
import io
import math
import os
import secrets
import threading
import time
from contextlib import suppress
from pathlib import Path

import gi
gi.require_version("Gst", "1.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gst
from PIL import Image
from interrupt import Takeover, subscribe_stop
from vision import Observer
import permissions

V = GLib.Variant
DEST = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
PREFIX = "org.freedesktop.portal."
RD, SC = PREFIX + "RemoteDesktop", PREFIX + "ScreenCast"
LOCK = "org.gnome.ScreenSaver"
LOCK_PATH = "/org/gnome/ScreenSaver"
FLAGS = Gio.DBusCallFlags.NONE
MAX_IDLE = 300
MAX_AGE = 1800


def session_bus():
    runtime = Path("/run/user") / str(os.getuid())
    if not os.environ.get("XDG_RUNTIME_DIR") and runtime.is_dir():
        os.environ["XDG_RUNTIME_DIR"] = str(runtime)
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS") and (runtime / "bus").is_socket():
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime}/bus"
    return Gio.bus_get_sync(Gio.BusType.SESSION, None)


def capabilities():
    bus = session_bus()
    def prop(interface, name):
        params = V("(ss)", (interface, name))
        return bus.call_sync(DEST, PATH, "org.freedesktop.DBus.Properties", "Get",
                             params, None, FLAGS, 3000, None).unpack()[0]
    devices = prop(RD, "AvailableDeviceTypes")
    sources = prop(SC, "AvailableSourceTypes")
    Gst.init(None)
    missing = [element for element in ("pipewiresrc", "videoconvert", "fakesink")
               if Gst.ElementFactory.find(element) is None]
    if devices & 3 != 3 or not sources & 1 or missing:
        raise RuntimeError(f"Keyboard, pointer and monitor required. Missing video components {missing}.")
    return "GNOME portal offers keyboard, mouse and monitor sharing. Video components available."


class Capture:
    """Keep only the most recent frame in memory. Never save screen contents."""
    def __init__(self, source):
        Gst.init(None)
        self.pipeline = Gst.parse_launch(
            source + " ! videoconvert ! video/x-raw,format=RGB ! "
            "fakesink name=preview enable-last-sample=true sync=false")
        self.sink = self.pipeline.get_by_name("preview")
        if self.pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.close()
            raise RuntimeError("Could not start the video stream.")

    def sample(self):
        until = time.monotonic() + 8
        while True:
            msg = self.pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if msg:
                detail = msg.parse_error()[0].message if msg.type == Gst.MessageType.ERROR else "Ended"
                raise RuntimeError("Video stream stopped. " + detail)
            sample = self.sink.get_property("last-sample")
            if sample:
                caps = sample.get_caps().get_structure(0)
                return sample, (caps.get_value("width"), caps.get_value("height"))
            if time.monotonic() > until:
                raise TimeoutError("No screen frame received. Stop sharing and reconnect.")
            time.sleep(0.04)

    @staticmethod
    def frame(sample, size):
        buf = sample.get_buffer()
        pixels = buf.extract_dup(0, buf.get_size())
        stride = (size[0] * 3 + 3) & ~3
        return Image.frombytes("RGB", size, pixels, "raw", "RGB", stride, 1)

    def picture(self):
        sample, size = self.sample()
        image = self.frame(sample, size)
        image.thumbnail((1600, 1200), Image.Resampling.LANCZOS)
        memory = io.BytesIO()
        image.save(memory, format="JPEG", quality=90, subsampling=0)
        return memory.getvalue(), image.size, size

    def close(self):
        self.pipeline.set_state(Gst.State.NULL)


class Paused(PermissionError):
    """A person has taken over. Keep the screen available but reject input."""


class Session:
    # Non-GUI MCP clients and diagnostic checks keep their one-shot behavior.
    remember = False
    saved = False
    parked = False
    presses = 0          # buttons and keys pressed so far: tells a refused step from a finished one
    active_job = None
    last_pointer = None

    def __init__(self):
        self.bus = session_bus()
        self.path = self.capture = self.view = None
        self.fd = None
        self.closed = threading.Event()
        self.paused = threading.Event()
        self.observer = self.guard = None
        self.subscriptions = []
        self.started = self.last = time.monotonic()

    def call(self, interface, method, params=None, path=PATH):
        return self.bus.call_sync(DEST, path, interface, method, params, None, FLAGS, 5000, None).unpack()

    def request(self, interface, method, signature="", args=(), **options):
        # Subscribe before issuing the request so a fast response cannot be missed.
        if self.closed.is_set():
            raise PermissionError("Sharing request cancelled.")
        token = "ubuntu_" + secrets.token_hex(12)
        options["handle_token"] = V("s", token)
        ctx = GLib.MainContext.new()
        ctx.push_thread_default()
        replies = {}
        sub = None
        def response(_bus, _sender, path, _iface, _member, params, *_):
            replies[path] = params.unpack()
        try:
            sub = self.bus.signal_subscribe(DEST, PREFIX + "Request", "Response", None, None,
                                             Gio.DBusSignalFlags.NONE, response, None)
            params = V("(" + signature + "a{sv})", (*args, options))
            handle, = self.call(interface, method, params)
            deadline = time.monotonic() + (85 if method == "Start" else 8)
            while handle not in replies:
                if self.closed.is_set() or time.monotonic() >= deadline:
                    with suppress(GLib.Error):
                        self.call(PREFIX + "Request", "Close", path=handle)
                    raise RuntimeError(f"{method} was closed or timed out.")
                if not ctx.iteration(False):
                    time.sleep(0.015)
            code, result = replies[handle]
            if code == 1:
                raise PermissionError("Sharing was declined. Do not retry without a new user request.")
            if code:
                raise RuntimeError(f"Desktop portal rejected {method} (response {code}).")
            return result
        finally:
            if sub is not None:
                self.bus.signal_unsubscribe(sub)
            ctx.pop_thread_default()

    def unlocked(self):
        return not self.bus.call_sync(LOCK, LOCK_PATH, LOCK, "GetActive", None, None,
                                      FLAGS, 3000, None).unpack()[0]

    def prepare(self):
        if not self.unlocked():
            raise PermissionError("Unlock the desktop before requesting access.")
        self.subscriptions.append(subscribe_stop(self.bus, self.closed))
        result = self.request(RD, "CreateSession",
                              session_handle_token=V("s", "local_" + secrets.token_hex(12)))
        self.path = result["session_handle"]
        def revoked(*_):
            self.closed.set()
        def locked(_bus, _sender, _path, _iface, _signal, params, *_):
            if params.unpack()[0]:
                self.closed.set()
        for name, interface, signal, path, callback in [
            (DEST, PREFIX + "Session", "Closed", self.path, revoked),
            (LOCK, LOCK, "ActiveChanged", LOCK_PATH, locked),
        ]:
            self.subscriptions.append(self.bus.signal_subscribe(
                name, interface, signal, path, None, Gio.DBusSignalFlags.NONE, callback, None))
        options = {}
        if self.remember:
            options["persist_mode"] = V("u", 2)
            token = permissions.take_token()
            if token:
                options["restore_token"] = V("s", token)
        self.request(RD, "SelectDevices", "o", (self.path,), types=V("u", 3), **options)
        self.request(SC, "SelectSources", "o", (self.path,), types=V("u", 1),
                     multiple=V("b", False), cursor_mode=V("u", 2))

    def start(self):
        self.prepare()
        result = self.request(RD, "Start", "os", (self.path, ""))
        if result.get("devices", 0) & 3 != 3 or len(result.get("streams", [])) != 1:
            raise PermissionError("Choose a single monitor and allow keyboard and pointer control.")
        if self.remember and not self.closed.is_set():
            self.saved = permissions.save_token(result.get("restore_token"))
        self.node, props = result["streams"][0]
        self.logical = props.get("logical_size") or props.get("size")
        if not self.logical or min(self.logical) <= 0:
            raise RuntimeError("No logical monitor size from GNOME. Cannot move the pointer safely.")
        reply, fds = self.bus.call_with_unix_fd_list_sync(
            DEST, PATH, SC, "OpenPipeWireRemote", V("(oa{sv})", (self.path, {})),
            None, FLAGS, 5000, None, None)
        self.fd = fds.get(reply.unpack()[0])
        self.capture = Capture(f"pipewiresrc fd={self.fd} path={int(self.node)} do-timestamp=true")
        self.native = self.capture.sample()[1]
        self.started = self.last = time.monotonic()
        self.check()
        self.warm_input()

    def warm_input(self):
        """Mutter drops the first keyboard event of a new remote session while it
        creates the virtual keymap. A lone Shift tap absorbs that loss harmlessly."""
        with suppress(GLib.Error):
            shift = Gdk.keyval_from_name("Shift_L")
            self.call(RD, "NotifyKeyboardKeysym", V("(oa{sv}iu)", (self.path, {}, shift, 1)))
            time.sleep(.02)
            self.call(RD, "NotifyKeyboardKeysym", V("(oa{sv}iu)", (self.path, {}, shift, 0)))

    def park(self):
        """Stop per-task observation and input, leaving only the portal connection."""
        self.parked = True
        self.last_pointer = None
        self.view = None
        if self.guard:
            self.guard.disarm()
            self.guard = None
        if self.observer:
            self.observer.close()
            self.observer = None
        self.paused.set()

    def monitor(self, *, ocr=True):
        if ocr:
            self.observer = Observer(self.capture, self.native, self.closed)
            self.observer.start()
        # Only a new portal grant needs time for the permission click to end.
        if not self.parked and self.closed.wait(0.38):
            raise PermissionError("Sharing was stopped.")
        self.arm()

    def arm(self):
        self.check()
        if self.guard:
            self.guard.thread.join(timeout=1.2)
            if self.guard.thread.is_alive():
                raise RuntimeError("Manual takeover in progress.")
        self.view = None
        self.last_pointer = None
        self.paused.clear()
        self.parked = False
        self.guard = Takeover(self.closed, self.paused)
        self.guard.arm()
        self.check()

    def input_ready(self):
        # A voice switch must interrupt a long typing or drag action between events.
        job = self.active_job
        if job and (job.cancel.is_set() or job.pause.is_set()):
            raise Paused("Task interrupted.")
        if job and job.panel_focused.is_set():
            job.pause.set()
            raise Paused("OpenSky has focus. Switch back to the target app first.")
        if self.parked:
            raise Paused("Desktop access is idle.")
        if self.guard and not self.guard.thread.is_alive():
            self.paused.set()
        if self.expired():
            raise PermissionError("Desktop sharing ended.")
        if self.paused.is_set():
            raise Paused("Input paused for manual control. Wait for the user to ask to resume.")
        if self.guard:
            self.guard.go_live()

    def delay(self, seconds):
        end = time.monotonic() + seconds
        while True:
            self.input_ready()
            left = end - time.monotonic()
            if left <= 0:
                return
            self.closed.wait(min(left, 0.005))

    def expired(self):
        now = time.monotonic()
        if self.active_job is not None:     # a running task has no time limit; both clocks restart after it
            self.started = self.last = now
        return self.closed.is_set() or now - self.last >= MAX_IDLE or now - self.started >= MAX_AGE

    def check(self, for_input=False):
        if self.expired() or not self.unlocked():
            self.closed.set()
            raise PermissionError("Access expired or was stopped. Request access again when authorized.")
        if for_input:
            self.input_ready()
            if not self.view:
                raise PermissionError("Inspect a desktop_screenshot first.")
            if self.capture.sample()[1] != self.native:
                self.closed.set()
                raise RuntimeError("Monitor geometry changed. Reconnect.")
        self.last = time.monotonic()

    def screenshot(self):
        self.check()
        data, self.view, native = self.capture.picture()
        if native != self.native:
            self.closed.set()
            raise RuntimeError("Monitor geometry changed. Reconnect.")
        self.check()
        return data, self.view

    def notify(self, operation, signature, *args):
        # Always attempt releases, including during cancellation of a held key or drag.
        release = operation in ("PointerButton", "KeyboardKeysym") and args[-1] == 0
        if not release:
            self.input_ready()
        self.call(RD, "Notify" + operation, V("(oa{sv}" + signature + ")", (self.path, {}, *args)))

    def point(self, x, y):
        w, h = self.view
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError(f"Point is outside the {w} x {h} screenshot.")
        # GNOME Mutter maps stream pixels to the monitor's logical coordinates
        # internally. Supplying pre-scaled coordinates applies scaling twice.
        return (x + 0.5) * self.native[0] / w, (y + 0.5) * self.native[1] / h

    def pointer(self, x, y, action, end_x=None, end_y=None):
        start = self.point(x, y)
        if action == "drag":
            if end_x is None or end_y is None:
                raise ValueError("A drag requires both end coordinates.")
            finish = self.point(end_x, end_y)
        elif end_x is not None or end_y is not None:
            raise ValueError("End coordinates are only for a drag.")
        # On fractional GNOME desktops the portal checks absolute bounds in
        # logical units, but Mutter interprets the accepted coordinates in
        # stream pixels. Anchor inside both rectangles, then advance in logical
        # units. Reuse the position only inside this one uninterrupted action.
        position = None
        max_x, max_y = (n - 1 for n in self.logical)
        scale_x, scale_y = (a / b for a, b in zip(self.logical, self.native))

        def move(pos):
            nonlocal position
            x, y = pos
            try:
                if x < self.logical[0] and y < self.logical[1]:
                    self.notify("PointerMotionAbsolute", "udd", self.node, x, y)
                else:
                    if position is None:
                        position = (min(x, max_x), min(y, max_y))
                        self.notify("PointerMotionAbsolute", "udd", self.node, *position)
                    dx = (x - position[0]) * scale_x
                    dy = (y - position[1]) * scale_y
                    self.notify("PointerMotion", "dd", dx, dy)
                position = pos
            except GLib.Error as error:
                if "Invalid position" not in str(error):
                    raise
                # Never guess a nearby target or retry a click after a rejected move.
                self.view = None
                self.last_pointer = None
                raise ValueError(
                    "GNOME rejected the pointer position. Sharing is still on. "
                    "Inspect a fresh screenshot before acting. If this persists, "
                    "stop sharing and check display scaling."
                ) from error
        def glide(origin, target, dragging=False):
            nonlocal position
            # A new session has no reliable cursor origin. Never invent a start point.
            if origin is None:
                # A new virtual pointer can drop its first event. Repeat the whole
                # anchored move so the following click lands on the target.
                move(target)
                self.delay(.03)
                position = None
                move(target)
                self.delay(.02)
                self.last_pointer = target
                return
            distance = math.dist(origin, target)
            frames = (max(10, min(36, round(distance / 34))) if dragging
                      else min(14, max(1, round(distance / 52))))
            for i in range(1, frames + 1):
                if i > 1 or dragging:
                    self.delay(.011 if dragging else .008)
                t = i / frames
                t = t * t * (3 - 2 * t)
                waypoint = tuple(a + (b - a) * t for a, b in zip(origin, target))
                move(waypoint)
                self.last_pointer = waypoint
        glide(self.last_pointer, start)
        if action == "move":
            return
        self.delay(.040)
        button = {"left": 272, "right": 273, "middle": 274, "double": 272, "drag": 272}[action]
        for _ in range(2 if action == "double" else 1):
            self.notify("PointerButton", "iu", button, 1)
            self.presses += 1
            try:
                if action == "drag":
                    self.delay(.04)
                    glide(start, finish, dragging=True)
                self.delay(0.025)
            finally:
                self.notify("PointerButton", "iu", button, 0)
            self.delay(0.035)

    def type_text(self, text):
        # Mutter drops keysyms absent from the current XKB layout. Use Ubuntu
        # Unicode composition for non-ASCII characters, without touching the clipboard.
        for i, char in enumerate(text):
            if i and i % 24 == 0:
                self.check(for_input=True)
            if char.isascii():
                self.chord([ord(char)], hold=.005)
                continue
            self.chord(key_symbols("U", ["ctrl", "shift"]))
            self.delay(.025)
            for digit in format(ord(char), "x"):
                self.chord([ord(digit)], hold=.007)
            self.chord(key_symbols("space", []))
            self.delay(.025)

    def chord(self, symbols, *, hold=.012):
        down = []
        try:
            for key in symbols:
                self.notify("KeyboardKeysym", "iu", key, 1)
                down.append(key)
            self.presses += 1
            self.delay(hold)
        finally:
            for key in reversed(down):
                with suppress(GLib.Error):
                    self.notify("KeyboardKeysym", "iu", key, 0)

    def close(self):
        self.closed.set()
        if self.path:
            with suppress(GLib.Error):
                self.call(PREFIX + "Session", "Close", path=self.path)
            self.path = None
        for sub in self.subscriptions:
            self.bus.signal_unsubscribe(sub)
        self.subscriptions.clear()
        if self.observer:
            self.observer.close()
            self.observer = None
        if self.guard:
            self.guard.thread.join(timeout=0.15)
            self.guard = None
        if self.capture:
            self.capture.close()
            self.capture = None
        if self.fd is not None:
            with suppress(OSError):
                os.close(self.fd)
            self.fd = None


MODIFIERS = {"ctrl": "Control_L", "alt": "Alt_L", "shift": "Shift_L", "super": "Super_L"}
KEYS = {s.lower(): s for s in ("Return", "Escape", "Tab", "BackSpace", "space", "Delete",
        "Insert", "Home", "End", "Page_Up", "Page_Down", "Left", "Right", "Up", "Down",
        "Print", "Menu", *[f"F{n}" for n in range(1, 13)])}
KEYS.update(enter="Return", esc="Escape", pageup="Page_Up", pagedown="Page_Down", plus="plus")


def key_symbols(key, modifiers):
    if any(m not in MODIFIERS for m in modifiers):
        raise ValueError("Unsupported modifier.")
    if len(set(modifiers)) != len(modifiers):
        raise ValueError("Duplicate modifiers.")
    symbols = [Gdk.keyval_from_name(MODIFIERS[m]) for m in modifiers]
    if key.lower() in KEYS:
        symbols.append(Gdk.keyval_from_name(KEYS[key.lower()]))
    elif len(key) == 1 and key.isprintable():
        if modifiers and key.isascii() and key.isalpha():
            key = key.upper() if "shift" in modifiers else key.lower()
        symbols.append(Gdk.unicode_to_keyval(ord(key)))
    else:
        raise ValueError("Use one printable character or a named key. Pass modifiers separately.")
    return symbols
