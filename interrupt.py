"""Emergency stop and local manual takeover for an approved Ubuntu session."""
import fcntl
import os
from pathlib import Path
import select
import struct
import subprocess
import threading
import time
from gi.repository import Gio

INTERFACE = "org.local.UbuntuDesktopControl"
OBJECT = "/org/local/UbuntuDesktopControl"
STOP_COMMAND = f"/usr/bin/gdbus emit --session --object-path {OBJECT} --signal {INTERFACE}.Stop"
MEDIA = "org.gnome.settings-daemon.plugins.media-keys"
LOCATION = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/ubuntu-desktop-mcp/"
KEY = "<Control><Alt>x"


def shortcut(action="status"):
    group = Gio.Settings.new(MEDIA)
    items = group.get_strv("custom-keybindings")
    binding = Gio.Settings.new_with_path(MEDIA + ".custom-keybinding", LOCATION)
    if action == "remove":
        if LOCATION in items and binding.get_string("command") == STOP_COMMAND:
            group.set_strv("custom-keybindings", [row for row in items if row != LOCATION])
            for field in ("binding", "name", "command"):
                binding.reset(field)
    elif action == "install" and LOCATION not in items:
        if binding.get_string("command") not in ("", STOP_COMMAND):
            raise RuntimeError("Shortcut path in use.")
        for path in items:
            existing = Gio.Settings.new_with_path(MEDIA + ".custom-keybinding", path)
            key = existing.get_string("binding").lower().replace("primary","control").replace("ctrl","control")
            if key in ("<control><alt>x","<alt><control>x"):
                raise RuntimeError("Ctrl+Alt+X already assigned.")
        binding.set_string("name", "Stop OpenSky sharing")
        binding.set_string("command", STOP_COMMAND)
        binding.set_string("binding", KEY)
        group.set_strv("custom-keybindings", [*items, LOCATION])
    if action != "status":
        Gio.Settings.sync()
    return (LOCATION in group.get_strv("custom-keybindings")
            and binding.get_string("command") == STOP_COMMAND
            and binding.get_string("binding") == KEY)


def subscribe_stop(bus, closed):
    # A local signal can only revoke permission. It can never grant or resume it.
    return bus.signal_subscribe(None, INTERFACE, "Stop", OBJECT, None,
                                Gio.DBusSignalFlags.NONE, lambda *_: closed.set(), None)


def physical_devices():
    """Only hardware keyboards, mice and touchpads, excluding virtual devices."""
    for sysdev in Path("/sys/class/input").glob("event*"):
        try:
            if "/devices/virtual/" in str(sysdev.resolve()):
                continue
            numbers = (sysdev / "dev").read_text().strip()
            flags = set(Path("/run/udev/data/c" + numbers).read_text().splitlines())
            if flags.intersection({"E:ID_INPUT_KEYBOARD=1", "E:ID_INPUT_MOUSE=1",
                                   "E:ID_INPUT_TOUCHPAD=1", "E:ID_INPUT_TOUCHSCREEN=1"}):
                yield Path("/dev/input") / sysdev.name
        except OSError:
            continue


def inform(message):
    try:
        subprocess.run(["/usr/bin/notify-send","--app-name=OpenSky",
                        "--expire-time=2600","--transient","OpenSky",message],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=1, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


EVENT = struct.Struct("llHHi")        # struct input_event: time, type, code, value
EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3   # not KEY: that is the stop shortcut above
BTN_TOUCH = 0x14a
TOOLS = range(0x140, 0x150)           # finger, palm, double-tap…: contact, not a decision
BUTTONS = range(0x110, 0x118)
MOVE_COUNTS = 80                      # how far a mouse must get within WINDOW to count as "I want control":
                                      # about 2 mm on a desk. 25 paused tasks for a bumped table.
MOVE_MM = 5                           # the same for a finger on a touchpad
WINDOW = 1.0
TAP = .25                             # a touch this short is a tap, which clicks


class Hand:
    """Decides whether one device's events are a person taking over.

    Pressing a key or button, tapping, scrolling and moving the pointer on purpose are. A finger
    resting on the touchpad, jitter, key releases and keyboard lights are not: treating those
    as a takeover paused nearly every task on a laptop. Only the kind of event and the distance
    are looked at. Which key was pressed is never kept, logged or passed on."""
    def __init__(self, fd):
        self.travel = [0, 0]
        self.since = time.monotonic()
        self.origin, self.touched = {}, None
        self.limits = {}
        for axis in (0, 1):
            try:
                raw = fcntl.ioctl(fd, 0x80184540 + axis, bytes(24))          # EVIOCGABS
                _, low, high, _, _, per_mm = struct.unpack("6i", raw)
                self.limits[axis] = per_mm * MOVE_MM if per_mm else max(1, (high - low) * .05)
            except OSError:
                pass
        try:
            props = fcntl.ioctl(fd, 0x80044509, bytes(4))                    # EVIOCGPROP
            self.direct = bool(props[0] & 2)                                 # a touchscreen
        except OSError:
            self.direct = False

    def judge(self, data, now):
        """"" while nothing deliberate happened, else what did, in words."""
        if not data or len(data) % EVENT.size:
            return "used the mouse or keyboard"      # not understood: hand over control
        if now - self.since > WINDOW:
            self.travel, self.since, self.origin = [0, 0], now, {}
        for _, _, kind, code, value in EVENT.iter_unpack(data):
            if kind == EV_SYN and code == 3:            # events were lost, so there were many
                return "used the mouse or keyboard"
            if kind == EV_KEY and code == BTN_TOUCH:
                if value and self.direct:
                    return "touched the screen"
                if value:
                    self.touched, self.origin = now, {}
                elif self.touched is not None and now - self.touched < TAP:
                    return "tapped the touchpad"
                else:
                    self.touched = None
            elif kind == EV_KEY and value == 1 and code not in TOOLS:
                return "clicked" if code in BUTTONS else "pressed a key"
            elif kind == EV_REL and code in (0, 1):
                self.travel[code] += value      # distance, so trembling on the spot adds up to nothing
                if max(map(abs, self.travel)) >= MOVE_COUNTS:
                    return "moved the pointer"
            elif kind == EV_REL and value:
                return "scrolled"
            elif kind == EV_ABS and code in self.limits:
                if abs(value - self.origin.setdefault(code, value)) >= self.limits[code]:
                    return "moved the pointer"
        return ""


class Takeover:
    """Hand control back the moment a person deliberately uses the mouse or keyboard.

    Until OpenSky sends its first input of a task, local input is the user giving the
    instruction (Enter, a click on Send, moving the mouse away). It is discarded by reopening
    the devices. From the first input onward, deliberate local input pauses automation
    (see Hand); `reason` then says what it was."""
    def __init__(self, closed, paused):
        self.closed, self.paused = closed, paused
        self.disarmed = threading.Event()
        self.ready = threading.Event()
        self.live = threading.Event()
        self.going_live = threading.Event()
        self.devices = 0
        self.reason = ""
        self.thread = threading.Thread(target=self._watch, daemon=True, name="manual-takeover")

    def disarm(self):
        self.disarmed.set()
        self.thread.join(timeout=1)
        if self.thread.is_alive():
            self.closed.set()

    def arm(self):
        self.thread.start()
        if not self.ready.wait(1.0) or not self.devices:
            self.paused.set()
            raise RuntimeError("Manual takeover could not be armed. Desktop input remains paused.")

    def go_live(self):
        """Called before OpenSky's first input. Earlier local input is forgotten."""
        if self.live.is_set():
            return
        self.going_live.set()
        if not self.live.wait(1.0):
            self.paused.set()
            raise RuntimeError("Manual takeover did not start. Desktop input remains paused.")

    def _open(self, paths):
        fds, poll = [], select.poll()
        for path in paths:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOFOLLOW)
            except OSError:
                continue
            fds.append(fd)
            poll.register(fd, select.POLLIN)
        return fds, poll

    @staticmethod
    def _close(fds):
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass

    def _watch(self):
        paths = set(physical_devices())
        fds, poll = self._open(paths)
        hands = {}
        try:
            self.devices = len(fds) if len(fds) == len(paths) else 0
            self.ready.set()
            if not self.devices:
                return
            next_scan = time.monotonic() + 1
            while not (self.closed.is_set() or self.paused.is_set() or self.disarmed.is_set()):
                if not self.live.is_set() and self.going_live.is_set():
                    self._close(fds)
                    fds, poll = self._open(paths)
                    if len(fds) != len(paths):
                        self.paused.set()
                        break
                    hands = {fd: Hand(fd) for fd in fds}
                    self.live.set()
                ready = poll.poll(60)
                if ready and self.live.is_set():
                    for fd, _ in ready:
                        try:
                            data = os.read(fd, EVENT.size * 64)
                        except BlockingIOError:
                            continue
                        except OSError:              # the device was unplugged
                            data = b""
                        self.reason = hands[fd].judge(data, time.monotonic())
                        if self.reason:
                            self.paused.set()
                            break
                elif ready:
                    # The user is still giving the instruction. Drop it without reading.
                    self._close(fds)
                    fds, poll = self._open(paths)
                    if len(fds) != len(paths):
                        self.paused.set()
                        break
                    continue
                if time.monotonic() >= next_scan:
                    if set(physical_devices()) != paths:
                        self.paused.set()
                        break
                    next_scan = time.monotonic() + 1
        finally:
            self._close(fds)
        if self.paused.is_set() and not self.closed.is_set() and not self.disarmed.is_set():
            if os.environ.get("OPENSKY_CONTROL"):
                inform("Task paused. Open OpenSky to resume or stop.")
                return
            inform("Input paused. Screen sharing is still on. Ctrl+Alt+X stops sharing.")


if __name__ == "__main__":
    import argparse
    import sys
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["status", "install", "remove"])
    choice = parser.parse_args().action
    os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{os.getuid()}/bus")
    ready = shortcut(choice)
    if choice != "status":
        end = time.monotonic() + 3           # settings are saved by another process
        while ready != (choice == "install") and time.monotonic() < end:
            time.sleep(.1)
            # A new process: this one may keep seeing the settings as they were before.
            ready = subprocess.run([sys.executable, "-I", __file__, "status"], capture_output=True,
                                   text=True).stdout.startswith("Ctrl")
    print("Ctrl+Alt+X registered" if ready else "Shortcut not registered")
    raise SystemExit(choice != "status" and ready != (choice == "install"))
