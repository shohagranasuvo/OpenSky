"""End to end: real OpenSky window code, real Codex Drive tasks, real overlay extension,
all on a disposable nested GNOME Shell. Drives the overlay like a user (clicks, typing).

    bench/isolated.sh bench/overlay_e2e.py                    # Drive on the Fast engine
    bench/isolated.sh bench/overlay_e2e.py --engine classic   # the original Codex engine

Uses your Codex account. Never touches your own desktop, documents or settings.
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import nested  # noqa: E402
from overlay_check import find, has  # noqa: E402

UUID = "opensky-activity@opensky.local"
out = HERE / "results" / "overlay-e2e"
out.mkdir(parents=True, exist_ok=True)
results = []
LONG = "In the text editor type the numbers from 1 to 60, one per line, typing each line separately."


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)


def main():
    shell = nested.Shell(out / "shell.log", extensions=[ROOT / "overlay/gnome" / UUID])
    ok, info = shell.enable_extension(UUID)
    check("extension enabled", ok and info.get("state") == 1, info.get("error", ""))
    os.environ.update(WAYLAND_DISPLAY=nested.DISPLAY, GDK_BACKEND="wayland")
    os.environ.pop("DISPLAY", None)

    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk
    import voice_window
    import fastdrive
    fastdrive.save_settings(confirm=True)  # this check is about the approval buttons
    engine = sys.argv[sys.argv.index("--engine") + 1] if "--engine" in sys.argv else "fast"
    fastdrive.save_settings(engine=engine)  # throwaway state folder (bench/isolated.sh)
    # The engine lives in the real data folder, not the throwaway one.
    fastdrive.BRAIN = fastdrive.Brain(Path.home() / ".local/share/opensky-engines/freefall-v0.3.1")

    app = Gtk.Application(application_id="org.opensky.Voice")
    state = {"panel": None, "events": []}

    def on_main(fn, timeout=10):
        done, box = threading.Event(), {}

        def run():
            try:
                box["value"] = fn()
            except Exception as exc:  # report, do not hang the test
                box["error"] = exc
            done.set()
            return False
        GLib.idle_add(run)
        done.wait(timeout)
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def wait_event(kinds, since, timeout, where=None):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for event in state["events"][since:]:
                if event["type"] in kinds and (where is None or where(event)):
                    return event
            time.sleep(.2)
        return None

    def mark():
        return len(state["events"])

    def click(name, session, roles=("button", "push button")):
        point = find(name, roles=roles)
        if point:
            session.screenshot()
            session.pointer(*point, "left")
        return point

    def approve(session):
        """The panel's Approve, or Now on the pill beside the button a question is about."""
        return click("Approve", session) or click("Allow this step now", session)

    def expand(session):
        if not find("Stop now"):
            click("OpenSky activity", session)
            time.sleep(1)

    def shot(session, name):
        (out / f"{name}.jpg").write_bytes(session.capture.picture()[0])

    def codex_children():
        rows = subprocess.run(["ps", "-eo", "pid,ppid,args"], capture_output=True, text=True).stdout
        return [r for r in rows.splitlines()
                if " exec " in r and "codex" in r and r.split()[1] == str(os.getpid())]

    def run_task(panel, text):
        since = mark()
        on_main(lambda: (panel.entry.set_text(text), panel.send_text()))
        return since

    def scenarios():
        try:
            panel = state["panel"]
            deadline = time.monotonic() + 15
            while not panel.overlay.subscribers and time.monotonic() < deadline:
                time.sleep(.2)
            check("overlay connected to the real app", panel.overlay.subscribers)

            editor = shell.launch("gnome-text-editor", "--new-window")
            time.sleep(4)
            desk = nested.NestedSession()
            desk.start()
            eye = nested.NestedSession()  # separate stream for screenshots and overlay clicks
            eye.start()
            on_main(lambda: panel.hold_access(desk))

            # 1. A normal task: every overlay status comes from real Codex and tool events.
            since = run_task(panel, "Type Ocean 42 in the text editor")
            action = wait_event({"action.started"}, since, 60)
            time.sleep(.3)
            shot(eye, "1-working")
            check("real tool activity shown", action, action and action["message"])
            check("capsule shows the live step", has("Working") or has("Thinking"))
            check("main window minimized while working", on_main(lambda: not panel.window.is_active()))
            # Fast Drive asks before typing spaced text right after a click (Freefall's gate
            # cannot know the click focused a field): approve in the overlay like a user.
            prompts, start = 0, since
            while True:
                done = wait_event({"task.completed", "task.failed", "task.cancelled", "approval.required"}, start, 120)
                if not done or done["type"] != "approval.required" or prompts >= 3:
                    break
                prompts += 1
                time.sleep(1)
                start = mark()
                approve(eye)
            print(f"  note: {prompts} safety prompt(s) approved during the first task")
            if not (done and done["type"] == "task.completed"):
                for event in state["events"][since:][-14:]:
                    print("    overlay:", event["type"], str(event.get("message", ""))[:140])
            check("task completes and overlay says so", done and done["type"] == "task.completed",
                  done and done["message"])
            reply = [e for e in state["events"][since:] if e["type"] == "assistant.message"]
            check("AI reply shown in overlay", reply and has(reply[-1]["message"][:25]),
                  reply and reply[-1]["message"][:80])
            shot(eye, "1-done")

            # 2. A sensitive action waits for approval in the overlay; Approve allows it once.
            time.sleep(1)
            since = run_task(panel, "Close the text editor window and discard the unsaved changes.")
            approval = wait_event({"approval.required"}, since, 120)
            check("sensitive action asks for approval", approval, approval and approval["message"])
            if not approval:
                for event in state["events"][since:][-12:]:
                    print("    overlay:", event["type"], str(event.get("message", ""))[:120])
                job = on_main(lambda: panel.job or panel.paused_job)
                worker = getattr(job, "worker", job)
                for line in getattr(worker, "lines", []):
                    print("    line:", line)
            if approval:
                time.sleep(1)
                shot(eye, "2-approval")
                check("approval buttons visible", (find("Approve") and find("Reject")) or (find("Allow this step now") and find("Skip this step")))
                check("never approved automatically", wait_event({"approval.resolved"}, since, 3) is None)
                after = mark()
                approve(eye)
                resolved = wait_event({"approval.resolved"}, since, 10)
                check("Approve click resolves the request", resolved and resolved.get("outcome") == "approve")
                more = 0
                while True:  # Fast Drive asks before each sensitive line (Ctrl+W, then Alt+F4)
                    done = wait_event({"task.completed", "task.failed", "approval.required"}, after, 120)
                    if not done or done["type"] != "approval.required" or more >= 3:
                        break
                    more += 1
                    time.sleep(1)
                    shot(eye, f"2-approval-{more + 1}")
                    after = mark()
                    approve(eye)
                print(f"  note: {more} more prompt(s) approved after the first")
                time.sleep(1)
                shot(eye, "2-after")
                check("approved action ran exactly once (editor closed)", editor.poll() is not None)
                print(f"  note: task then ended as {done and done['type']}: {done and done['message']}")
                if not done or done["type"] != "task.completed":
                    print("    recorded:", [t["steps"] for t in fastdrive.history()["tasks"][:1]])
                if not done:
                    job = on_main(lambda: panel.job or panel.paused_job)
                    worker = getattr(job, "worker", job)
                    print("    lines:", getattr(worker, "lines", None), "timings:", getattr(worker, "timings", None))
                    for event in state["events"][after:][-8:]:
                        print("    overlay:", event["type"], str(event.get("message", ""))[:120])

            # 3. Stop from the overlay cancels the real agent.
            if on_main(lambda: panel.grant) is None:
                desk = nested.NestedSession()
                desk.start()
                on_main(lambda: panel.hold_access(desk))
            editor = shell.launch("gnome-text-editor", "--new-window")
            time.sleep(4)
            since = run_task(panel, LONG)
            # Fast Drive may first ask before typing line breaks: a prompt means it started.
            check("long task started", wait_event({"action.started", "approval.required"}, since, 60))
            expand(eye)
            pressed = click("Stop now", eye)
            stopped = wait_event({"task.cancelled"}, since, 15)
            check("Stop button cancels the task", pressed and stopped)
            time.sleep(2)
            check("Codex process ended after stop", not codex_children(), str(codex_children())[:120])
            shot(eye, "3-stopped")

            # 4. A new instruction typed into the overlay while a task runs replaces it.
            time.sleep(1)
            if on_main(lambda: panel.grant) is None:
                desk = nested.NestedSession()
                desk.start()
                on_main(lambda: panel.hold_access(desk))
            since = run_task(panel, LONG)
            wait_event({"action.started", "approval.required"}, since, 60)
            expand(eye)
            if click("Instruction for OpenSky", eye, roles=None):
                time.sleep(.4)
                eye.type_text("Type the word DONE in the text editor")
                from portal import key_symbols
                eye.chord(key_symbols("Return", []))
            second = wait_event({"task.started"}, since + 1, 40, where=lambda e: "DONE" in e.get("task", ""))
            check("overlay instruction replaces the running task", second)
            if second:
                after = state["events"].index(second)
                done = wait_event({"task.completed", "task.failed"}, after, 120)
                check("replacement task completes", done and done["type"] == "task.completed",
                      done and done["message"])
            shot(eye, "4-replaced")

            # 5. Closing OpenSky: checked after the app exits (see main).
            eye.close()
            on_main(lambda: (panel.end_access(), panel.overlay.close(), app.release(), app.quit()))
        except Exception as exc:
            check("scenario error", False, repr(exc))
            GLib.idle_add(app.quit)

    def activate(application):
        panel = voice_window.Panel(application)
        state["panel"] = panel
        publish = panel.overlay.publish

        def recorded(kind, message="", **kw):
            event = publish(kind, message, **kw)
            if event and kind != "microphone.level":
                state["events"].append(event)
                print(f"  event {event['state']:<20} {kind:<20} {event['message'][:70]}", flush=True)
            return event
        panel.overlay.publish = recorded
        application.hold()
        panel.window.present()
        threading.Thread(target=scenarios, daemon=True).start()

    app.connect("activate", activate)
    try:
        app.run(None)
        app = None  # OpenSky is gone; its D-Bus name is released with the connection
        time.sleep(2)
        check("the capsule leaves with OpenSky", not any(has(w) for w in ("Offline", "Ready for your next", "Done")))
    finally:
        shell.close()
    passed = sum(ok for _, ok in results)
    print(f"SUMMARY {passed}/{len(results)} passed -> {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
