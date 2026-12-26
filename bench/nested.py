"""A disposable headless GNOME desktop for end-to-end Drive tests.

Run only inside `dbus-run-session`, so the shell, its portal and every app use a
private bus and a virtual monitor. Nothing reaches the user's real screen,
keyboard or pointer. Mutter's own RemoteDesktop API replaces the portal dialog.
"""
from contextlib import suppress
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gi.repository import Gio, GLib  # noqa: E402
import portal  # noqa: E402

V = GLib.Variant
DISPLAY = f"opensky-bench-{os.getpid()}"
RD, SC = "org.gnome.Mutter.RemoteDesktop", "org.gnome.Mutter.ScreenCast"
SIZE = (1280, 800)


def require_private_bus():
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    if "/run/user/" in address and address.endswith("/bus"):
        sys.exit("Run under dbus-run-session so the test never touches the real desktop.")


def isolated_env(home):
    """Throwaway XDG folders and in-memory settings: apps never see the user's documents,
    drafts, sessions or dconf. HOME stays real so the Codex CLI keeps its sign-in."""
    env = dict(os.environ, GSETTINGS_BACKEND="memory", XDG_SESSION_TYPE="wayland")
    for name in ("DATA", "CONFIG", "STATE", "CACHE"):
        folder = Path(home) / name.lower()
        folder.mkdir(parents=True, exist_ok=True)
        env[f"XDG_{name}_HOME"] = str(folder)
    return env


class Shell:
    def __init__(self, log, extensions=(), settings=None, x11=False):
        require_private_bus()
        self.log = open(log, "w")
        self.home = tempfile.mkdtemp(prefix="opensky-bench-home-")
        env = isolated_env(self.home)
        self.keyfile = None
        if settings is not None:  # settings a test can read and change while the shell runs
            self.keyfile = Path(self.home) / "config/glib-2.0/settings/keyfile"
            self.keyfile.parent.mkdir(parents=True)
            env["GSETTINGS_BACKEND"] = "keyfile"
            for (group, key), value in settings.items():
                self.setting(group, key, value)
        for source in extensions:  # installed only into this throwaway home
            shutil.copytree(source, Path(self.home) / "data/gnome-shell/extensions" / Path(source).name)
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("DISPLAY", None)
        self.proc = subprocess.Popen(
            ["gnome-shell", "--headless", "--wayland", *([] if x11 else ["--no-x11"]),
             "--virtual-monitor", "%dx%d" % SIZE, "--wayland-display", DISPLAY],
            stdout=self.log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        bus = portal.session_bus()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with suppress(GLib.Error):
                bus.call_sync(RD, "/org/gnome/Mutter/RemoteDesktop", "org.freedesktop.DBus.Peer",
                              "Ping", None, None, 0, 1000, None)
                time.sleep(2.5)  # let the shell finish its startup animation
                return
            time.sleep(.3)
        raise RuntimeError("Headless GNOME Shell did not start.")

    def setting(self, group, key, value=None):
        """Read one of the nested desktop's settings, or change it (GVariant text)."""
        file = GLib.KeyFile.new()
        with suppress(GLib.Error):
            file.load_from_file(str(self.keyfile), GLib.KeyFileFlags.NONE)
        if value is None:
            with suppress(GLib.Error):
                return file.get_value(group, key)
            return None
        file.set_value(group, key, value)
        self.keyfile.write_text(file.to_data()[0])
        return value

    def app_env(self):
        env = dict(isolated_env(self.home), WAYLAND_DISPLAY=DISPLAY, GDK_BACKEND="wayland")
        if self.keyfile:
            env["GSETTINGS_BACKEND"] = "keyfile"
        env.pop("DISPLAY", None)
        return env

    def x11_env(self):
        """For an app that runs through this desktop's own Xwayland (needs x11=True)."""
        found = re.search(r"X11 display (:\d+)", Path(self.log.name).read_text(errors="replace"))
        if not found:
            raise RuntimeError("The nested desktop has no X11 display.")
        env = dict(self.app_env(), DISPLAY=found[1], GDK_BACKEND="x11")
        env.pop("WAYLAND_DISPLAY", None)
        # Mutter starts Xwayland on the first connection and passes it its own cookie file.
        started = Path(f"/proc/{self.proc.pid}").stat().st_mtime
        files = [f for f in Path(os.environ["XDG_RUNTIME_DIR"]).glob(".mutter-Xwaylandauth.*")
                 if f.stat().st_mtime >= started]
        if len(files) != 1:
            raise RuntimeError("Could not tell which Xwayland cookie belongs to the nested desktop.")
        env["XAUTHORITY"] = str(files[0])
        return env

    def enable_extension(self, uuid):
        bus = portal.session_bus()
        ok, = bus.call_sync("org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell.Extensions",
                            "EnableExtension", GLib.Variant("(s)", (uuid,)), None, 0, 5000, None).unpack()
        for _ in range(8):                       # a slow start knows the extension a little later
            time.sleep(1)
            info, = bus.call_sync("org.gnome.Shell", "/org/gnome/Shell", "org.gnome.Shell.Extensions",
                                  "GetExtensionInfo", GLib.Variant("(s)", (uuid,)), None, 0, 5000, None).unpack()
            if info.get("state") in (1, 3):      # enabled, or failed
                break
        return ok, info

    def reset(self):
        """Fresh app documents, drafts and sessions for the next case."""
        for name in ("data", "state", "cache"):
            folder = Path(self.home) / name
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir()

    def launch(self, *args):
        return subprocess.Popen(list(args), env=self.app_env(), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)

    def close(self):
        with suppress(ProcessLookupError):
            os.killpg(self.proc.pid, 15)
        with suppress(subprocess.TimeoutExpired):
            self.proc.wait(5)
        self.log.close()
        shutil.rmtree(self.home, ignore_errors=True)


class Guard:
    """No physical input exists in the nested desktop, so takeover never fires."""
    def __init__(self):
        self.thread = threading.Thread(target=threading.Event().wait, daemon=True)
        self.thread.start()
        self.live = threading.Event()

    def arm(self):
        pass

    def go_live(self):
        self.live.set()

    def disarm(self):
        pass


class NestedSession(portal.Session):
    """portal.Session over Mutter's private API, for the nested shell only."""
    remember = True

    def __init__(self):
        require_private_bus()
        super().__init__()
        self.stream = None

    def unlocked(self):
        return True

    def mutter(self, dest, path, iface, method, params=None):
        return self.bus.call_sync(dest, path, iface, method, params, None, 0, 5000, None).unpack()

    def start(self):
        self.path, = self.mutter(RD, "/org/gnome/Mutter/RemoteDesktop", RD, "CreateSession")
        session_id = self.bus.call_sync(RD, self.path, "org.freedesktop.DBus.Properties", "Get",
                                        V("(ss)", (RD + ".Session", "SessionId")), None, 0, 3000,
                                        None).unpack()[0]
        cast, = self.mutter(SC, "/org/gnome/Mutter/ScreenCast", SC, "CreateSession",
                            V("(a{sv})", ({"remote-desktop-session-id": V("s", session_id)},)))
        self.stream, = self.mutter(SC, cast, SC + ".Session", "RecordMonitor",
                                   V("(sa{sv})", ("", {"cursor-mode": V("u", 1)})))
        nodes = []
        ctx = GLib.MainContext.new()
        ctx.push_thread_default()
        try:
            sub = self.bus.signal_subscribe(None, SC + ".Stream", "PipeWireStreamAdded", self.stream,
                                            None, Gio.DBusSignalFlags.NONE,
                                            lambda *a: nodes.append(a[5].unpack()[0]), None)
            self.mutter(RD, self.path, RD + ".Session", "Start")
            deadline = time.monotonic() + 10
            while not nodes and time.monotonic() < deadline:
                if not ctx.iteration(False):
                    time.sleep(.01)
            self.bus.signal_unsubscribe(sub)
        finally:
            ctx.pop_thread_default()
        if not nodes:
            raise RuntimeError("No PipeWire stream from the nested shell.")
        self.node = nodes[0]
        self.logical = SIZE
        self.capture = portal.Capture(f"pipewiresrc path={self.node} do-timestamp=true")
        self.native = self.capture.sample()[1]
        self.started = self.last = time.monotonic()
        self.check()
        self.warm_input()

    def warm_input(self):
        shift = 0xffe1
        self.mutter(RD, self.path, RD + ".Session", "NotifyKeyboardKeysym", V("(ub)", (shift, True)))
        time.sleep(.02)
        self.mutter(RD, self.path, RD + ".Session", "NotifyKeyboardKeysym", V("(ub)", (shift, False)))

    def arm(self):
        self.check()
        self.view = None
        self.last_pointer = None
        self.paused.clear()
        self.parked = False
        self.guard = Guard()
        self.check()

    def notify(self, operation, signature, *args):
        release = operation in ("PointerButton", "KeyboardKeysym") and args[-1] == 0
        if not release:
            self.input_ready()
        if operation == "KeyboardKeysym":
            params = V("(ub)", (args[0], bool(args[1])))
        elif operation == "PointerButton":
            params = V("(ib)", (args[0], bool(args[1])))
        elif operation == "PointerMotionAbsolute":
            params = V("(sdd)", (self.stream, args[1], args[2]))
        elif operation == "PointerMotion":
            params = V("(dd)", args)
        elif operation == "PointerAxisDiscrete":
            params = V("(ui)", args)
        else:
            raise ValueError("Unsupported nested input: " + operation)
        self.mutter(RD, self.path, RD + ".Session", "Notify" + operation, params)

    def close(self):
        self.closed.set()
        if self.path:
            with suppress(GLib.Error):
                self.mutter(RD, self.path, RD + ".Session", "Stop")
            self.path = None
        if self.observer:
            self.observer.close()
            self.observer = None
        self.guard = None
        if self.capture:
            self.capture.close()
            self.capture = None
