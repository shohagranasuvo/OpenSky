"""The floating assistant in a nested headless GNOME: real screenshots, real pointer.

    bench/isolated.sh bench/orb_check.py [light]
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bench"), str(ROOT)]
import nested  # noqa: E402
from gi.repository import Gio, GLib  # noqa: E402

UUID = "opensky-activity@opensky.local"
THEME = "light" if "light" in sys.argv else "dark"
out = ROOT / "bench/results/orb" / THEME
out.mkdir(parents=True, exist_ok=True)
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if not ok and detail else ""), flush=True)


def pump(seconds):
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        time.sleep(.005)


def shot(session, name):
    pump(.12)
    session.screenshot()
    path = out / f"{name}.jpg"
    path.write_bytes(session.capture.picture()[0])
    from PIL import Image
    return Image.open(path).convert("RGB")


def crop(image, box, name, zoom=4):
    from PIL import Image
    part = image.crop(tuple(int(v) for v in box))
    part = part.resize((part.width * zoom, part.height * zoom), Image.LANCZOS)
    part.save(out / f"{name}.png")
    return part


def difference(a, b, box):
    """Mean change per channel between two screenshots inside `box`."""
    from PIL import ImageChops, ImageStat
    box = tuple(int(v) for v in box)
    return sum(ImageStat.Stat(ImageChops.difference(a.crop(box), b.crop(box))).mean) / 3


def cpu(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def usage(pid, seconds):
    before = cpu(pid)
    start = time.monotonic()
    pump(seconds)
    return 100 * (cpu(pid) - before) / (time.monotonic() - start)


def activity_hub(commands=None):
    """Stand in for the OpenSky app: own its bus name and wait for the assistant to connect."""
    import activity
    commands = [] if commands is None else commands
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    owner = Gio.bus_own_name_on_connection(bus, "org.opensky.Voice", Gio.BusNameOwnerFlags.NONE, None, None)
    hub = activity.Hub(bus, lambda *c: (commands.append(c), (True, ""))[1] if c[0] != "window" else (True, ""))
    end = time.monotonic() + 8
    while not hub.subscribers and time.monotonic() < end:
        pump(.05)
    pump(.7)
    return hub, owner, commands


def main():
    from overlay_check import find, has
    group = "org/gnome/shell/extensions/opensky-activity"
    shell = nested.Shell(out / "shell.log", extensions=[ROOT / "overlay/gnome" / UUID], settings={
        ("org/gnome/desktop/interface", "color-scheme"): f"'prefer-{THEME}'",
        ("org/gnome/desktop/interface", "enable-animations"): "true"})
    session = None
    clicks = out / "clicks.txt"
    try:
        shell.launch(str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "bench/backdrop.py"), str(clicks), THEME)
        pump(2.5)
        ok, info = shell.enable_extension(UUID)
        check("extension loads", ok and info.get("state") == 1, f"{info.get('state')} {info.get('error')}")
        session = nested.NestedSession()
        session.start()
        # Close the overview if the shell opened in it.
        empty = shot(session, "00-not-running")
        commands = []

        def run():
            return activity_hub(commands)[:2]

        def end(hub, owner):
            hub.close()
            Gio.bus_unown_name(owner)
        idle_cost = usage(shell.proc.pid, 4)
        hub, owner = run()
        W, H = nested.SIZE
        x = W - 56 - 10
        y = round(10 + .72 * (H - 56 - 20))
        around = (x - 24, y - 24, W, y + 80)
        wide = (x - 330, y - 30, W, y + 86)
        idle = shot(session, "01-idle")
        crop(idle, around, "01-idle-zoom")
        check("circle appears when OpenSky runs", difference(empty, idle, (x, y, x + 56, y + 56)) > 6)
        corners = [difference(empty, idle, (cx, cy, cx + 5, cy + 5)) for cx in (x + 1, x + 50) for cy in (y + 1, y + 50)]
        check("nothing but a soft shadow in the corners", max(corners) < 32, corners)
        cost = usage(shell.proc.pid, 5)
        print(f"INFO  shell CPU without {idle_cost:.1f}%, with the idle circle {cost:.1f}%")
        check("an idle circle costs nothing", cost - idle_cost < 1.5, f"{cost:.1f} vs {idle_cost:.1f}")

        session.screenshot()
        session.pointer(x + 28, y + 28, "move")
        pump(.6)
        crop(shot(session, "02-hover"), around, "02-hover-zoom")
        session.pointer(300, 300, "move")
        pump(.4)

        hub.microphone("listening")
        hub.status("Listening…")
        frames = []
        for level in (.05, .5, .9, .4, .7, .2, .8, .3, .6, .9, .5, .2, .7, .4, .9, .3):
            hub.last_level = 0
            hub.level(level)
            pump(.07)
            if level == .9:
                frames.append(shot(session, "03-listening"))
        crop(frames[-1], around, "03-listening-zoom")
        for _ in range(20):
            hub.last_level = 0
            hub.level(0)
            pump(.05)
        pump(.5)
        quiet = shot(session, "03-listening-quiet")
        crop(quiet, around, "03-listening-quiet-zoom")
        check("the waveform follows the microphone", difference(frames[-1], quiet, (x, y, x + 56, y + 56)) > 3)
        cost = usage(shell.proc.pid, 4)
        check("listening to silence costs nothing", cost - idle_cost < 1.5, f"{cost:.1f}")
        hub.partial("open firefox and find the news")
        pump(.6)
        crop(shot(session, "04-transcript"), wide, "04-transcript-zoom", 3)
        hub.partial("")
        hub.microphone("off")
        hub.task_started("Open Firefox and find upcoming hackathons near me", controlling=True)
        pump(.12)
        crop(shot(session, "05-morph"), wide, "05-morph-zoom", 3)
        pump(.6)
        crop(shot(session, "05-task"), wide, "05-task-zoom", 3)
        pump(3.4)
        one = shot(session, "06-thinking")
        pump(.25)
        two = shot(session, "06-thinking-b")
        crop(one, around, "06-thinking-zoom")
        check("the capsule closes by itself", difference(empty, one, (x - 200, y, x - 30, y + 56)) < 3)
        check("the thinking ring turns", difference(one, two, (x, y, x + 56, y + 56)) > 1)
        print(f"INFO  shell CPU while thinking {usage(shell.proc.pid, 4):.1f}%")
        for _ in range(4):
            hub.action("started", "desktop_pointer", {"action": "click"})
            pump(.1)
            hub.action("completed", "desktop_pointer", {"action": "click"})
        hub.action("started", "desktop_pointer", {"action": "click"})
        pump(3.4)
        crop(shot(session, "07-working"), around, "07-working-zoom")

        # OpenSky clicks where the circle is: the click must reach the app below.
        clicks.write_text("")
        hub.companion(x + 28, y + 28)
        pump(.35)
        session.screenshot()
        session.pointer(x + 28, y + 28, "left")
        pump(.4)
        check("OpenSky's own click passes through", clicks.read_text().strip(), clicks.read_text())
        session.pointer(300, 300, "move")
        pump(1.8)
        hub.speech(0.0)
        for level in (.2, .6, .9, .7, .9):
            pump(.08)
            hub.last_speech = 0
            hub.speech(level)
        pump(.15)
        crop(shot(session, "08-speaking"), around, "08-speaking-zoom")
        hub.speech(None)
        hub.finished("finished", "I found five hackathons. The next one is on Saturday.")
        pump(.7)
        crop(shot(session, "09-success"), wide, "09-success-zoom", 3)
        pump(9)
        hub.publish("task.failed", "The page did not load.", state="ERROR")
        pump(.8)
        crop(shot(session, "10-error"), wide, "10-error-zoom", 3)
        hub.publish("session.ready", "", state="IDLE")
        hub.microphone("muted")
        pump(.8)
        crop(shot(session, "11-muted"), around, "11-muted-zoom")
        hub.microphone("off")
        pump(.4)

        # Clicks next to the circle, in its square's corners, belong to the app below.
        clicks.write_text("")
        for cx, cy in ((x + 3, y + 3), (x + 53, y + 53)):
            session.screenshot()
            session.pointer(cx, cy, "left")
            pump(.25)
        check("transparent corners let clicks through", len(clicks.read_text().split()) == 2, clicks.read_text())

        session.screenshot()
        session.pointer(x + 28, y + 28, "left")
        pump(.7)
        crop(shot(session, "12-panel"), (x - 380, y - 330, W, y + 220), "12-panel-zoom", 2)
        entry = find("Instruction for OpenSky", roles=None)
        check("a click opens the panel", entry)
        if entry:
            session.screenshot()
            session.pointer(*entry, "left")
            pump(.4)
            session.type_text("summarize this page")
            from portal import key_symbols
            session.chord(key_symbols("Return", []))
            pump(.8)
        check("a typed instruction reaches OpenSky", ("instruct", "summarize this page") in commands, commands[-2:])
        check("the panel closes after sending", not find("Instruction for OpenSky", roles=None))

        # Drag, release, and find it there again after OpenSky restarts.
        session.screenshot()
        session.pointer(x + 28, y + 28, "drag", 400, 300)
        pump(.8)
        moved = shot(session, "13-dragged")
        crop(moved, (330, 230, 470, 370), "13-dragged-zoom")
        saved = shell.setting(group, "orb-position")
        check("dragging moves it and saves the place", saved and difference(empty, moved, (372, 272, 428, 328)) > 5, saved)
        check("dragging is not a click", not find("Instruction for OpenSky", roles=None))
        end(hub, owner)
        pump(.25)
        gone = shot(session, "14-quit")
        check("quit removes it at once", difference(empty, gone, (340, 240, 460, 360)) < 1.5,
              difference(empty, gone, (340, 240, 460, 360)))
        hub, owner = run()
        back = shot(session, "15-relaunched")
        check("a relaunch brings it back to the same place", difference(empty, back, (372, 272, 428, 328)) > 5)
        hub.task_started("Write a short note", controlling=False)
        pump(.8)
        crop(shot(session, "16-right-capsule"), (340, 230, 800, 370), "16-right-capsule-zoom", 3)
        hub.closing()
        pump(.2)
        check("quit in the middle of a task removes it too",
              difference(empty, shot(session, "17-quit-busy"), (340, 240, 800, 360)) < 1.5)
        end(hub, owner)
        pump(.3)
        hub, owner = run()
        shell.setting("org/gnome/desktop/interface", "enable-animations", "false")
        pump(.6)
        hub.status("Connecting…")
        pump(.3)
        a = shot(session, "18-reduced-motion")
        pump(.3)
        check("reduced motion holds still", difference(a, shot(session, "18-b"), (372, 272, 428, 328)) < .6)
        log = (out / "shell.log").read_text(errors="replace").splitlines()
        errors = [i for i, line in enumerate(log) if "opensky" in line.lower() and
                  any(w in line.lower() for w in ("error", "warn", "critical", "exception", "js "))]
        check("no errors in the shell log", not errors, "\n".join(log[i] for i in errors[:4]))
        end(hub, owner)
    finally:
        if session:
            session.close()
        shell.close()
    passed = sum(ok for _, ok in results)
    print(f"SUMMARY {passed}/{len(results)} passed -> {out}")
    return passed != len(results)


if __name__ == "__main__":
    sys.exit(main())
