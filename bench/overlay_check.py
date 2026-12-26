"""What the assistant does around a task, on a disposable nested GNOME Shell: the pointer that shows
each action, Guide drawings, hold-to-talk, shortcuts and questions. orb_check.py tests its looks.

    bench/isolated.sh bench/overlay_check.py              # GNOME Shell extension
    bench/isolated.sh bench/overlay_check.py --fallback [light]  # GTK 3 window for other desktops
"""
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import nested  # noqa: E402
from gi.repository import Gio, GLib  # noqa: E402

UUID = "opensky-activity@opensky.local"
out = HERE / "results" / "overlay"
out.mkdir(parents=True, exist_ok=True)
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def pump(seconds):
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while time.monotonic() < end:
        if not context.iteration(False):
            time.sleep(.01)


def shot(session, name):
    path = out / f"{name}.jpg"
    pump(.6)
    path.write_bytes(session.capture.picture()[0])
    return path


APP = "gnome-shell"  # accessibility app that hosts the overlay


def shell_items(*args, **kwargs):
    """Items on screen. The panel changes while it is read, so an item can vanish: read again."""
    from gi.repository import GLib
    for _ in range(5):
        try:
            return list(read_items(*args, **kwargs))
        except GLib.Error:
            time.sleep(.2)
    return []


def read_items():
    """Visible overlay widgets via accessibility: [(role, name, (x, y))]."""
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    items = []

    def walk(node, depth):
        try:
            name, role = node.get_name() or "", node.get_role_name()
            showing = node.get_state_set().contains(Atspi.StateType.SHOWING)
        except GLib.Error:
            return
        if not showing and depth > 1:
            return
        if name:
            box = node.get_extents(Atspi.CoordType.SCREEN)
            items.append((role, name, (box.x + box.width // 2, box.y + box.height // 2)))
        if depth < 30:
            for i in range(node.get_child_count()):
                walk(node.get_child_at_index(i), depth + 1)
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app.get_name() == APP:
            walk(app, 0)
    return items


def has(text):
    return any(text.lower() in name.lower() for _, name, _ in shell_items())


def find(name, roles=("button", "push button")):
    for role, label, center in shell_items():
        if label == name and (roles is None or role in roles):
            return center
    return None


def fallback():
    """The GTK 3 assistant as on XFCE (X11): the same circle, capsule and panel, without a shell
    extension. Mutter is the compositor and its own Xwayland the X server."""
    import json
    from orb_check import activity_hub, difference, usage
    import orb_check
    folder = orb_check.out = out / "fallback"
    folder.mkdir(exist_ok=True)
    global APP
    APP = "opensky-overlay"
    shell = nested.Shell(folder / "shell.log", x11=True)
    session = child = None
    script = str(ROOT / "overlay_window.py")
    launch = ["/usr/bin/python3", "-I", script]
    if extra := os.environ.get("OPENSKY_GI_CAIRO"):
        # python3-gi-cairo unpacked into a folder, for a machine where it is not installed
        launch = ["/usr/bin/python3", "-I", "-c", "import gi, runpy, sys; gi.__path__.append(%r); sys.argv = sys.argv[1:]; "
                  "runpy.run_path(sys.argv[0], run_name='__main__')" % extra, script]
    clicks = folder / "clicks.txt"
    clicks.write_text("")
    place = Path(shell.home) / "config/opensky/assistant.json"
    try:
        shell.launch(str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "bench/backdrop.py"), str(clicks), "dark")
        if "light" not in sys.argv:              # as on XFCE: a dark theme, no colour preference
            theme = Path(shell.home) / "config/gtk-3.0/settings.ini"
            theme.parent.mkdir(parents=True, exist_ok=True)
            theme.write_text("[Settings]\ngtk-theme-name=Adwaita-dark\n")
        pump(5)
        env = shell.x11_env()
        session = nested.NestedSession()
        session.start()
        pump(1)

        def picture(name):
            return orb_check.shot(session, name)
        empty = picture("0-empty")
        import activity
        log = open(folder / "fallback.log", "w")
        real = activity.Hub

        def start_child(*args):
            hub = real(*args)
            nonlocal child
            if not child or child.poll() is not None:
                child = subprocess.Popen(launch, env=env, stdout=log, stderr=log,
                                         start_new_session=True)
            hub.trusted_pids.add(child.pid)
            return hub
        activity.Hub = start_child
        commands = []
        hub, owner, _ = activity_hub(commands)
        check("it connects", hub.subscribers)
        W, H = nested.SIZE
        x, y = W - 66, round(10 + .72 * (H - 76))
        spot = (x, y, x + 56, y + 56)
        wide = (x - 300, y, x - 14, y + 56)   # short of the shadow

        def click(cx, cy, button="left"):
            session.screenshot()
            session.pointer(cx, cy, button)
            pump(.6)

        def press(name):
            point = find(name)
            if point:
                click(*point)
            return bool(point)
        idle = picture("1-idle")
        check("the circle is on screen", difference(empty, idle, spot) > 6)
        corners = [difference(empty, idle, (cx, cy, cx + 4, cy + 4)) for cx in (x, x + 52) for cy in (y, y + 52)]
        check("no rectangle around it", max(corners) < 32 and difference(empty, idle, wide) < 2, corners)
        cost = usage(child.pid, 4)
        check("idle it costs nothing", cost < 1, f"{cost:.1f}%")
        before = clicks.read_text()
        click(x - 60, y + 28)
        check("the invisible canvas lets clicks through", clicks.read_text() != before)
        before = clicks.read_text()
        click(x + 3, y + 3)
        check("so do the circle's corners", clicks.read_text() != before)

        hub.microphone("listening")
        quiet = picture("2-quiet")
        for level in (.1, .5, .9, .4, .7, .9, .8, .9, .6, .9):
            hub.last_level = 0
            hub.level(level)
            pump(.06)
        session.screenshot()
        check("the waveform follows the voice", difference(quiet, picture("2-loud"), spot) > 2)
        hub.partial("open firefox and find the news")
        pump(.5)
        check("words open the capsule", difference(quiet, picture("3-capsule"), wide) > 6)
        session.screenshot()
        session.pointer(200, 740, "move")        # hovering it would keep the capsule open
        hub.microphone("off")
        hub.final("open firefox and find the news")
        hub.task_started("Open Firefox and find the news", controlling=True)
        hub.action("started", "desktop_type", {"text": "hunter2"})
        pump(1)
        one = picture("4-working")
        pump(.3)
        check("the ring turns while it works", difference(one, picture("4-working-b"), spot) > .5)
        pump(3.5)
        left = difference(empty, picture("4-later"), wide)
        check("the capsule closes by itself", left < 2, f"{left:.1f}")
        click(x + 28, y + 28)
        picture("5-panel")
        check("a click opens the panel", find("Quit OpenSky") and has("Typing text") and not has("hunter2"))
        check("Stop reaches OpenSky", press("Stop now") and ("stop", "") in commands, commands[-2:])
        check("Guide reaches OpenSky", press("Guide") and ("mode", "guide") in commands, commands[-2:])
        entry = find("Instruction for OpenSky", roles=None)
        if entry:
            click(*entry)
            session.type_text("summarize this page")
            from portal import key_symbols
            session.chord(key_symbols("Return", []))
            pump(.8)
        check("typing works in the panel", ("instruct", "summarize this page") in commands, commands[-2:])
        check("and sending closes it", not find("Quit OpenSky"))
        hub.finished("finished", "I found five relevant events.")
        pump(.6)
        picture("6-done")

        asked = hub.approval("review", "Allow OpenSky to press “Send”?", "This happens once.")
        pump(1)
        picture("7-question")
        check("a question opens the panel and Yes answers it", press("Yes") and ("approve", asked) in commands, commands[-2:])
        hub.resolve("approve")
        pump(.8)
        check("the panel closes after it", not find("Quit OpenSky"))

        pump(8)
        session.screenshot()
        session.pointer(x + 28, y + 28, "drag", 400, 300)
        pump(1)
        moved = picture("8-dragged")
        there = (372, 272, 428, 328)
        check("it can be dragged anywhere", difference(empty, moved, there) > 6 and difference(empty, moved, spot) < 2)
        check("and the place is saved", place.exists(), place.exists() and json.loads(place.read_text()))

        def run(word):
            code = subprocess.run([*launch, word], env=env, capture_output=True,
                                  timeout=15).returncode
            pump(.8)
            return code
        session.screenshot()
        session.pointer(200, 740, "move")        # the mouse pointer is in these pictures too
        count = len(commands)
        check("a desktop shortcut reaches the running one", run("voice") == 0 and ("voice", "") in commands[count:])
        check("shortcuts cannot approve", run("approve") != 0 and not any(c[0] == "approve" for c in commands[count:]))
        run("hide")
        check("hide hides it", difference(empty, picture("9-hidden"), there) < 2)
        run("hide")
        check("and brings it back", difference(empty, picture("9-back"), there) > 6)

        hub.closing()
        pump(.25)
        check("quit removes it at once", difference(empty, picture("10-quit"), there) < 2)
        hub.close()
        Gio.bus_unown_name(owner)
        old = child
        hub, owner, _ = activity_hub(commands)
        check("a quick restart reuses it, in the same place", child is old and hub.subscribers
              and difference(empty, picture("11-restarted"), there) > 6)
        hub.close()
        Gio.bus_unown_name(owner)
        pump(7)
        check("after OpenSky closes its process ends", child.poll() is not None)
        log.flush()
        errors = [line for line in (folder / "fallback.log").read_text().splitlines()
                  if any(w in line for w in ("Traceback", "Error", "CRITICAL", "WARNING"))
                  and "impl_GetExtents" not in line]       # GTK 3 answering this test's own reading
        check("no errors in its log", not errors, errors[:4])
    finally:
        if child and child.poll() is None:
            child.terminate()
        if session:
            session.close()
        shell.close()


def main():
    if "--fallback" in sys.argv:
        fallback()
        passed = sum(ok for _, ok in results)
        print(f"SUMMARY {passed}/{len(results)} passed -> {out}")
        return 0 if passed == len(results) else 1
    shell = nested.Shell(out / "shell.log", extensions=[ROOT / "overlay/gnome" / UUID])
    session = None
    try:
        ok, info = shell.enable_extension(UUID)
        state = info.get("state")
        check("extension enabled", ok and state == 1, f"state={state} error={info.get('error', '')}")

        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        owner = Gio.bus_own_name_on_connection(bus, "org.opensky.Voice", Gio.BusNameOwnerFlags.NONE,
                                               None, None)
        import activity
        commands = []

        def command(action, argument):
            commands.append((action, argument))
            return True, ""
        hub = activity.Hub(bus, command)
        session = nested.NestedSession()
        session.start()
        deadline = time.monotonic() + 10
        while not hub.subscribers and time.monotonic() < deadline:
            pump(.1)
        check("overlay subscribed over D-Bus", hub.subscribers, f"{list(hub.subscribers)}")

        hub.task_started("Open Firefox and search for upcoming hackathons", controlling=True)
        hub.status("Opening Firefox")

        # Companion (Freefall's Drop): flies to the action target, then fades so the planner's
        # frames show the app, not the pointer drawing.
        def accent_near(path, x, y):
            from PIL import Image
            with Image.open(path) as image:
                sx = image.width / (session.logical or session.native)[0]
                box = image.convert("RGB").crop((int(x * sx), int(y * sx), int((x + 30) * sx), int((y + 30) * sx)))
                return sum(1 for r, g, b in box.getdata() if abs(r - 129) < 45 and abs(g - 140) < 45 and b > 200)
        hub.companion(900, 420)
        pump(.9)
        landed = accent_near(shot(session, "03b-companion"), 900, 420)
        check("companion lands on the action target", landed > 40, f"{landed} accent pixels")
        pump(1.4)
        faded = accent_near(shot(session, "03c-companion-faded"), 900, 420)
        check("companion fades after landing", faded < 5, f"{faded} pixels")

        # Hold-to-talk: hold Super+Alt+Space, release to send. The extension watches the
        # modifiers because Wayland never reports a shortcut's release.
        from gi.repository import Gdk
        keys = [Gdk.keyval_from_name(n) for n in ("Super_L", "Alt_L", "space")]
        session.screenshot()
        for key in keys:
            session.notify("KeyboardKeysym", "iu", key, 1)
            pump(.03)
        pump(.8)
        started = ("talk", "start") in commands
        ended_early = ("talk", "end") in commands
        for key in reversed(keys):
            session.notify("KeyboardKeysym", "iu", key, 0)
            pump(.03)
        pump(.5)
        check("hold-to-talk starts on press and waits while held", started and not ended_early, f"{commands[-2:]}")
        check("releasing the shortcut sends", ("talk", "end") in commands, f"{commands[-2:]}")

        # Guide ink: Freefall's draw lines, parsed by its own parser, drawn by the extension.
        import fastdrive
        engine = Path.home() / ".local/share/opensky-engines/freefall-v0.3.1"
        screen = session.logical or session.native
        for line in ['box 160 300 220 70 "Search field" color=blue', 'arrow 520 520 420 380 "click here"',
                     'step 1 700 300 "first"', 'card 820 480 "Two steps:\\n1. Open Settings\\n2. Pick Wi-Fi"',
                     'circle 1050 300 40']:
            spec = fastdrive.drawing(line, screen, screen, engine)
            check(f"draw line parsed: {line.split()[0]}", spec is not None, str(spec)[:80])
            if spec:
                hub.draw(spec)
        pump(1.0)
        drawn = shot(session, "03e-guide-ink")

        def colour_in(path, box, test):
            from PIL import Image
            with Image.open(path) as image:
                sx = image.width / screen[0]
                crop = image.convert("RGB").crop(tuple(int(v * sx) for v in box))
                return sum(1 for pixel in crop.getdata() if test(*pixel))
        blue = colour_in(drawn, (150, 290, 390, 380), lambda r, g, b: b > 200 and r < 90)
        check("box drawn in its colour", blue > 150, f"{blue} blue pixels")
        accent = colour_in(drawn, (410, 370, 530, 530), lambda r, g, b: abs(r - 129) < 45 and abs(g - 140) < 45 and b > 200)
        check("arrow drawn in the accent colour", accent > 60, f"{accent} pixels")
        hub.draw(fastdrive.drawing("clear", screen, screen, engine))
        pump(.6)
        cleared = colour_in(shot(session, "03f-guide-clear"), (150, 290, 390, 380), lambda r, g, b: b > 200 and r < 90)
        check("clear removes drawings", cleared < 10, f"{cleared} blue pixels")

        hub.action("started", "desktop_type", {"text": "my password is hunter2"})
        pump(.5)
        check("typed text never shown", not has("hunter2"))
        approval = hub.approval("review", "Allow OpenSky to press “Send”?", "This happens once.")
        pump(1)
        shot(session, "05-approval")
        approve = find("Yes")
        check("a question opens the panel", approve and find("No"))
        if approve:
            session.screenshot()
            session.pointer(*approve, "left")
            pump(1)
        check("the answer reaches OpenSky", ("approve", approval) in commands, f"{commands[-2:]}")
        hub.resolve("approve", "Approved once. Resuming…")
        pump(.8)
        check("the panel closes after it", not find("No"))

        from portal import key_symbols
        for combo, wanted in ((("v", ["super", "alt"]), ("voice", "")), (("m", ["super", "alt"]), ("mic", "")),
                              (("x", ["super", "alt"]), ("stop", ""))):
            session.screenshot()
            session.chord(key_symbols(*combo))
            pump(.6)
            check(f"shortcut {wanted[0]}", wanted in commands, f"{commands[-2:]}")
        session.chord(key_symbols("e", ["super", "alt"]))
        pump(.8)
        guide = find("Guide: OpenSky shows you where, never clicks")
        check("shortcut opens the panel", guide and find("Drive: OpenSky does the task"))
        if guide:
            session.screenshot()
            session.pointer(*guide, "left")
            pump(.6)
        check("Guide switch reaches OpenSky", ("mode", "guide") in commands, f"{commands[-2:]}")
        session.chord(key_symbols("e", ["super", "alt"]))
        pump(.6)

        before = len(hub.timeline)
        hub.publish("task.progress", "same message", state="PROCESSING")
        hub.publish("task.progress", "same message", state="PROCESSING")
        check("duplicate events suppressed", len(hub.timeline) == before + 1)
        hub.close()
        Gio.bus_unown_name(owner)
        pump(1)
        log = (out / "shell.log").read_text(errors="replace").splitlines()
        errors = [line for line in log if "opensky" in line.lower()
                  and any(w in line.lower() for w in ("error", "warn", "exception"))]
        check("no extension errors in shell log", not errors, "; ".join(errors[:3]))
    finally:
        if session:
            session.close()
        shell.close()
    passed = sum(ok for _, ok in results)
    print(f"SUMMARY {passed}/{len(results)} passed -> {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
