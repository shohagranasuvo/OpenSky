"""The real OpenSky app from launch to Quit in the nested desktop: window, floating circle, tray,
planner. Nothing may be left on screen or running after Quit.

    bench/isolated.sh bench/lifecycle.py
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.argv = sys.argv[:1]
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bench"), str(ROOT)]
import orb_check  # noqa: E402
from orb_check import UUID, check, difference, nested, pump, results  # noqa: E402
from gi.repository import Gio, GLib  # noqa: E402

out = orb_check.out = ROOT / "bench/results/lifecycle"
out.mkdir(parents=True, exist_ok=True)
# The planner starts for real (it makes no request until there is a task).
engines = Path(os.environ["XDG_DATA_HOME"]) / "opensky-engines"


def tree(pid):
    """This process and every one below it, plus planners it started in their own group."""
    parents = {}
    for folder in Path("/proc").iterdir():
        if folder.name.isdigit():
            try:
                parents[int(folder.name)] = int(folder.joinpath("stat").read_text().rsplit(")", 1)[1].split()[1])
            except OSError:
                pass
    found, before = {pid}, 0
    while len(found) != before:
        before = len(found)
        found |= {child for child, parent in parents.items() if parent in found}
    return found


def alive(pids):
    left = {}
    for pid in pids:
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z":
                left[pid] = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()[:400]
        except OSError:
            pass
    return left


def window_shown():
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if not app or app.get_name() != "opensky":
            continue
        for k in range(app.get_child_count()):
            try:
                frame = app.get_child_at_index(k)
                if frame.get_name() == "OpenSky" and frame.get_state_set().contains(Atspi.StateType.SHOWING):
                    return True
            except GLib.Error:
                pass
    return False


def main():
    from overlay_check import find
    from portal import key_symbols
    shell = nested.Shell(out / "shell.log", extensions=[ROOT / "overlay/gnome" / UUID], settings={
        ("org/gnome/desktop/interface", "color-scheme"): "'prefer-dark'",
        ("org/gnome/shell/extensions/opensky-activity", "orb-position"): "(-1, 1.0, 0.5)"})
    link = Path(shell.home) / "data/opensky-engines"
    link.symlink_to(Path.home() / ".local/share/opensky-engines")
    session = None
    log = open(out / "app.log", "w")
    env = dict(shell.app_env(), OPENSKY_QUIET="1", PYTHONFAULTHANDLER="1")
    command = [str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "voice_window.py")]
    state = Path(shell.home) / "state/opensky-access"
    state.mkdir(mode=0o700)
    (state / "fast-drive.json").write_text('{"onboarded": true}')
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)

    def launch():
        return subprocess.Popen(command, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL)

    def owned():
        return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
                             GLib.Variant("(s)", ("org.opensky.Voice",)), None, 0, 1000, None).unpack()[0]

    def wait(test, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if test():
                return True
            pump(.05)
        return False

    def press(name):
        spot = find(name)
        if spot:
            session.screenshot()
            session.pointer(*spot, "left")
            pump(.6)
        return bool(spot)
    try:
        shell.enable_extension(UUID)
        session = nested.NestedSession()
        session.start()
        pump(1)
        empty = shot = orb_check.shot(session, "0-before")
        W, H = nested.SIZE
        x, y = W - 66, round(10 + .5 * (H - 76))
        spot = (x, y, x + 56, y + 56)

        def circle(name):
            return difference(empty, orb_check.shot(session, name), spot) > 6

        def orb_up():
            session.screenshot()
            session.pointer(x + 28, y + 28, "left")
            pump(.6)
        app = launch()
        check("launch shows the window", wait(window_shown, 12))
        pump(5)
        check("launch shows the circle", circle("1-launched"))
        children = tree(app.pid)
        names = " ".join(alive(children).values())
        check("the planner and the tray icon run", "freefall" in names and "topbar" in names, names)
        for combo in (("h", ["super"]),):
            session.screenshot()
            session.chord(key_symbols(*combo))
            pump(1)
        check("minimized: the circle stays", circle("2-minimized"))
        subprocess.run(command, env=env, timeout=20)
        pump(1)
        restored = orb_check.shot(session, "2-restored")
        check("the window is really on screen again", difference(empty, restored, (430, 80, 850, 700)) > 8)
        check("a second launch restores the one window", window_shown() and app.poll() is None)
        session.screenshot()
        session.chord(key_symbols("F4", ["alt"]))
        pump(1.2)
        check("closing the window hides it", not window_shown())
        check("closed: the app runs on and the circle stays", app.poll() is None and circle("3-closed"))
        cost = orb_check.usage(app.pid, 5)
        print(f"INFO  OpenSky with its window closed: {cost:.1f}% CPU")
        check("closed to the tray it costs next to nothing", cost < 2, f"{cost:.1f}%")
        orb_up()
        check("the panel opens the window again", press("Open OpenSky") and wait(window_shown, 3))
        again = orb_check.shot(session, "4-reopened")
        check("and it is in front", difference(empty, again, (430, 80, 850, 700)) > 8)

        children = tree(app.pid)
        orb_up()
        check("Quit is in the panel", press("Quit OpenSky"))
        check("quit removes the circle at once", not circle("5-quit"))
        check("quit ends the app", wait(lambda: app.poll() is not None, 8), app.poll())
        pump(.5)
        check("quit leaves no process behind", not alive(children), alive(children))
        check("and gives up its name", not owned())

        app = launch()
        check("relaunch brings back window and circle", wait(window_shown, 12) and (pump(4) or circle("6-relaunched")))
        children = tree(app.pid)
        app.send_signal(signal.SIGTERM)
        check("a logout or kill ends it cleanly too", wait(lambda: app.poll() is not None, 8)
              and (pump(.5) or not alive(children)), alive(children))
        check("with no circle left", not circle("7-terminated"))

        app = launch()
        wait(window_shown, 12)
        pump(4)
        children = tree(app.pid)
        app.kill()
        app.wait()
        pump(.6)
        check("after a crash the circle is gone", not circle("8-crashed"))
        app = launch()
        wait(window_shown, 12)
        pump(5)
        left = alive(children)
        check("the next start clears a crashed planner", not left, left)
        app.terminate()
        app.wait(10)
        for file, words in ((out / "app.log", ("Traceback", "CRITICAL", "Error")), (out / "shell.log", ("opensky",))):
            bad = [line for line in file.read_text(errors="replace").splitlines() if any(w in line for w in words)
                   and "bench" not in line and "Broken pipe" not in line and "libayatana" not in line
                   and "gtk_widget_get_scale_factor" not in line]  # the AppIndicator library's own
            check(f"nothing wrong in {file.name}", not bad, "\n".join(bad[:6]))
    finally:
        if session:
            session.close()
        shell.close()
    passed = sum(ok for _, ok in results)
    print(f"SUMMARY {passed}/{len(results)} passed -> {out}")
    return passed != len(results)


if __name__ == "__main__":
    sys.exit(main())
