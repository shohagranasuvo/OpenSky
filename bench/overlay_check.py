"""Check the GNOME overlay extension on a disposable nested GNOME Shell.

    bench/isolated.sh bench/overlay_check.py              # GNOME Shell extension
    bench/isolated.sh bench/overlay_check.py --fallback   # GTK 3 window for other desktops

Installs the extension only into the nested shell's throwaway home, drives the activity hub
through the same methods OpenSky calls, saves screenshots, and clicks and types into the
overlay like a user. Prints PASS/FAIL per check.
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


def ocr_find(path, word):
    """Screen position of a button label read from a screenshot (lowest match wins, so
    button rows beat the same word in a sentence above them). GTK 3 on Wayland reports
    accessibility positions relative to its window, so the fallback test reads pixels."""
    from PIL import Image, ImageOps
    from vision import LANG, TESS
    best = None
    scale = 3
    with Image.open(path) as image:
        full = image.convert("L")
        # The overlay is the large dark area below the top bar: read only that region.
        body = full.crop((0, 40, full.width, full.height))
        box = body.point(lambda v: 255 if v < 26 else 0).getbbox()
        left, top = (box[0], box[1] + 40) if box else (0, 40)
        gray = full.crop((left, top, box[2], box[3] + 40) if box else (0, 40, full.width, full.height))
        for index, variant in enumerate((gray, ImageOps.invert(gray))):
            big = path.with_suffix(f".ocr{index}.png")
            variant.resize((gray.width * scale, gray.height * scale), Image.LANCZOS).save(big)
            try:
                tsv = subprocess.run([str(TESS), str(big), "-", "--tessdata-dir", str(LANG), "-l", "eng",
                                      "--psm", "11", "-c", "tessedit_create_tsv=1"],
                                     capture_output=True, text=True).stdout
            finally:
                big.unlink(missing_ok=True)
            for line in tsv.splitlines()[1:]:
                cols = line.split("\t")
                if len(cols) == 12 and cols[11].strip().strip(".,") == word:
                    x, y, w, h = (int(v) // scale for v in cols[6:10])
                    if best is None or y + top > best[1]:
                        best = (x + w // 2 + left, y + h // 2 + top)
    return best


def window_origin(path):
    """Top-left of the fallback window on screen: the first long run of its dark glass.
    (Stray dark wallpaper pixels never form a 150-pixel-wide row.)"""
    from PIL import Image
    with Image.open(path) as image:
        gray = image.convert("L")
        width, height = gray.size
        pixels = gray.load()
        for y in range(40, height):
            dark = [x for x in range(width) if pixels[x, y] < 26]
            if len(dark) >= 150:
                # The capsule's corners are rounded: its left edge is lower down.
                left = min(next(x for x in range(width) if pixels[x, row] < 26)
                           for row in range(y, min(height, y + 30))
                           if any(pixels[x, row] < 26 for x in range(width)))
                return left, y
    return 0, 0


def fallback_find(path, name, roles=("button", "push button")):
    """GTK 3 on Wayland reports positions relative to its window; add the window origin."""
    point = find(name, roles)
    if not point:
        return None
    x, y = window_origin(path)
    return point[0] + x, point[1] + y


def fallback():
    """The GTK 3 fallback window, as used on KDE, Hyprland, XFCE and other desktops."""
    global APP
    APP = "opensky-overlay"
    shell = nested.Shell(out / "shell-fallback.log")
    session = child = None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        owner = Gio.bus_own_name_on_connection(bus, "org.opensky.Voice", Gio.BusNameOwnerFlags.NONE, None, None)
        import activity
        commands = []
        hub = activity.Hub(bus, lambda action, argument: (commands.append((action, argument)), (True, ""))[1])
        child = subprocess.Popen(["/usr/bin/python3", "-I", str(ROOT / "overlay_window.py")],
                                 env=shell.app_env(), stdout=subprocess.DEVNULL, start_new_session=True,
                                 stderr=open(out / "fallback.log", "w"))
        hub.trusted_pids.add(child.pid)
        session = nested.NestedSession()
        session.start()
        deadline = time.monotonic() + 15
        while not hub.subscribers and time.monotonic() < deadline:
            pump(.1)
        check("fallback subscribed", hub.subscribers)
        hub.task_started("Open Firefox", controlling=True)
        hub.action("started", "desktop_type", {"text": "hunter2"})
        pump(1)
        shot(session, "f1-working")
        check("fallback shows live step", has("Typing text") and not has("hunter2"))
        approval = hub.approval("review", "Allow OpenSky to Press “Send”?", "Approve lets it do exactly this once.")
        pump(1.5)
        path = shot(session, "f2-approval")
        approve = fallback_find(path, "Approve")
        check("fallback approval buttons", approve and find("Reject") and find("Cancel"))
        if approve:
            session.screenshot()
            session.pointer(*approve, "left")
            pump(1)
        check("fallback Approve reaches OpenSky", ("approve", approval) in commands,
              f"{commands} clicked={approve} raw={find('Approve')} origin={window_origin(path)}")
        path = shot(session, "f3-after-approve")  # panel stays open until OpenSky resolves
        stop = fallback_find(path, "Stop")
        if stop:
            session.screenshot()
            session.pointer(*stop, "left")
            pump(1)
        hub.resolve("approve")
        check("fallback Stop reaches OpenSky", ("stop", "") in commands, f"{commands[-1:]}")
        # Desktop shortcuts: a second launch forwards to the running overlay, opens no window.
        before = len(commands)
        second = subprocess.run(["/usr/bin/python3", "-I", str(ROOT / "overlay_window.py"), "voice"],
                                env=shell.app_env(), capture_output=True, timeout=15)
        pump(1)
        check("shortcut launch forwards to the running overlay",
              second.returncode == 0 and ("voice", "") in commands[before:], f"{commands[before:]}")
        approve_try = subprocess.run(["/usr/bin/python3", "-I", str(ROOT / "overlay_window.py"), "approve"],
                                     env=shell.app_env(), capture_output=True, timeout=15)
        pump(1)
        check("shortcuts cannot approve", approve_try.returncode != 0
              and not any(c[0] == "approve" for c in commands[before:]))
        # OpenSky restarts quickly: the same overlay reconnects, no second window starts.
        hub.close()
        Gio.bus_unown_name(owner)
        pump(1.5)
        owner = Gio.bus_own_name_on_connection(bus, "org.opensky.Voice", Gio.BusNameOwnerFlags.NONE, None, None)
        hub = activity.Hub(bus, lambda action, argument: (commands.append((action, argument)), (True, ""))[1])
        import voice_window
        os.environ["OPENSKY_OVERLAY"] = "window"
        spawned = voice_window.start_overlay_window(hub)
        deadline = time.monotonic() + 8
        while not hub.subscribers and time.monotonic() < deadline:
            pump(.1)
        check("quick restart reuses the open overlay", spawned is None and hub.subscribers and child.poll() is None)
        hub.close()
        Gio.bus_unown_name(owner)
        pump(7)
        check("fallback window exits after OpenSky closes", child.poll() is not None)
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

        shot(session, "01-idle")
        check("idle capsule visible", has("Ready") and find("OpenSky activity"))

        hub.microphone("listening")
        for level in (.1, .5, .9, .4, .7, .2, .8, .3, .6, .9, .5, .2, .7, .4, .9, .3, .6, .8):
            hub.last_level = 0
            hub.level(level)
            pump(.07)
        hub.partial("open firefox and search for")
        shot(session, "02-listening")
        check("listening with live transcript", has("Listening") and has("open firefox and search for"))

        hub.final("Open Firefox and search for upcoming hackathons")
        hub.task_started("Open Firefox and search for upcoming hackathons", controlling=True)
        hub.status("Opening Firefox")
        shot(session, "03-executing")
        check("executing shows the real action", has("Working") and has("Opening Firefox"))

        # Companion (Freefall's Drop): flies to the action target, then fades so the planner's
        # frames show the app, not the pointer drawing.
        def orange_near(path, x, y):
            from PIL import Image
            with Image.open(path) as image:
                sx = image.width / (session.logical or session.native)[0]
                box = image.convert("RGB").crop((int(x * sx), int(y * sx), int((x + 30) * sx), int((y + 30) * sx)))
                return sum(1 for r, g, b in box.getdata() if r > 200 and 60 < g < 160 and b < 110)
        hub.companion(900, 420)
        pump(.9)
        landed = orange_near(shot(session, "03b-companion"), 900, 420)
        check("companion lands on the action target", landed > 40, f"{landed} orange pixels")
        pump(1.4)
        faded = orange_near(shot(session, "03c-companion-faded"), 900, 420)
        check("companion fades after landing", faded < 5, f"{faded} orange pixels")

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
        orange = colour_in(drawn, (410, 370, 530, 530), lambda r, g, b: r > 200 and 60 < g < 160 and b < 110)
        check("arrow drawn in canopy", orange > 60, f"{orange} orange pixels")
        hub.draw(fastdrive.drawing("clear", screen, screen, engine))
        pump(.6)
        cleared = colour_in(shot(session, "03f-guide-clear"), (150, 290, 390, 380), lambda r, g, b: b > 200 and r < 90)
        check("clear removes drawings", cleared < 10, f"{cleared} blue pixels")

        # Confirmation pill at the step: Skip and Now, a countdown, and no panel pop-up.
        asked = hub.approval("confirm", "Allow OpenSky to click “Delete”?", "Fast Drive stopped.",
                             countdown=60, at=(700, 360))
        pump(1.2)
        shot(session, "03d-confirm-pill")
        now_button = find("Allow this step now")
        check("confirmation pill at the step", now_button and find("Skip this step") and has("s"),
              f"{now_button}")
        check("step question does not open the panel", not find("Reject"))
        if now_button:
            session.screenshot()  # sets the pointer's coordinate space
            session.pointer(*now_button, "left")
            pump(.8)
        check("Now reaches OpenSky as approve", ("approve", asked) in commands, f"{commands[-1:]}")
        hub.resolve("approve", "Approved once.")
        pump(.6)
        check("pill closes after the answer", not find("Allow this step now"))

        hub.action("started", "desktop_type", {"text": "my password is hunter2"})
        shot(session, "04-typing")
        check("typed text never shown", has("Typing text") and not has("hunter2"))

        approval = hub.approval("review", "Allow OpenSky to Press “Send”?",
                                "OpenSky stopped before a sensitive action. Approve lets it do exactly this once.")
        shot(session, "05-approval")
        approve = find("Approve")
        check("approval expands with buttons", approve and find("Reject") and find("Cancel"))
        if approve:
            session.screenshot()
            session.pointer(*approve, "left")
            pump(1)
        check("Approve click reaches OpenSky", ("approve", approval) in commands, f"{commands}")
        hub.resolve("approve", "Approved once. Resuming…")
        shot(session, "06-resolved")
        check("panel collapses after approval", not find("Reject"))

        # Expand by clicking the capsule, then type a new instruction into the entry.
        capsule = find("OpenSky activity")
        if capsule:
            session.screenshot()
            session.pointer(*capsule, "left")
            pump(1)
        shot(session, "07-expanded")
        entry = find("Instruction for OpenSky", roles=None)
        check("capsule click expands panel", entry and has("Recent"))
        check("popover shows the talk shortcut", has("Hold Super+Alt+Space to talk"))
        guide = find("Guide: OpenSky shows you where, never clicks")
        check("Drive / Guide switch present", guide and find("Drive: OpenSky does the task"))
        if guide:
            session.screenshot()
            session.pointer(*guide, "left")
            pump(1)
        check("Guide switch reaches OpenSky", ("mode", "guide") in commands, f"{commands[-2:]}")
        hub.mode_changed("guide")
        pump(.4)
        shot(session, "07b-popover-guide")
        if entry:
            session.screenshot()
            session.pointer(*entry, "left")
            pump(.5)
            session.type_text("summarize this page")
            from portal import key_symbols
            session.chord(key_symbols("Return", []))
            pump(1)
        check("typed instruction reaches OpenSky", ("instruct", "summarize this page") in commands,
              f"{commands[-2:]}")
        shot(session, "08-after-typing")

        hub.finished("finished", "I found five relevant events.")
        shot(session, "09-completed")
        check("completion message shown", has("I found five relevant events") and has("Done"))

        # Stop button sends a real stop command.
        stop = find("Stop now")
        if stop:
            session.screenshot()
            session.pointer(*stop, "left")
            pump(1)
        check("Stop button reaches OpenSky", ("stop", "") in commands, f"{commands[-1:]}")

        before = len(hub.timeline)
        hub.publish("task.progress", "same message", state="PROCESSING")
        hub.publish("task.progress", "same message", state="PROCESSING")
        check("duplicate events suppressed", len(hub.timeline) == before + 1)

        hub.close()
        Gio.bus_unown_name(owner)
        pump(1.5)
        shot(session, "10-disconnected")
        check("disconnect shows offline", has("Offline") and has("not running"))
        pump(7)
        shot(session, "11-hidden")
        check("offline overlay hides after a few seconds", not has("Offline"))

        # Opened by the user, then OpenSky closes while idle: the capsule must not stay behind.
        owner = Gio.bus_own_name_on_connection(bus, "org.opensky.Voice", Gio.BusNameOwnerFlags.NONE, None, None)
        hub = activity.Hub(bus, command)
        pump(3)
        for _ in range(2):                       # hide it, then ask for it back
            session.screenshot()
            session.chord(key_symbols("o", ["super", "alt"]))
            pump(1)
        shot(session, "12-brought-back")
        check("the shortcut brings the capsule back", hub.subscribers and (has("Ready") or has("OpenSky")))
        hub.close()
        Gio.bus_unown_name(owner)
        pump(1.5)
        shot(session, "12-closed-idle")
        check("the capsule leaves when OpenSky closes", not has("Offline") and not has("not running"))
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
