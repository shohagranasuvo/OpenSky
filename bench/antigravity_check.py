"""Antigravity and the thinking levels in the real window, in a nested headless GNOME.

    bench/isolated.sh bench/antigravity_check.py           # a stand-in agy and a made-up account
    bench/isolated.sh bench/antigravity_check.py --real    # one task with your own agy; uses its quota
"""
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bench"), str(ROOT)]
import nested  # noqa: E402

REAL = "--real" in sys.argv
out = ROOT / "bench/results/antigravity"
out.mkdir(parents=True, exist_ok=True)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if not ok or REAL else ""), flush=True)


def main():
    shell = nested.Shell(out / "shell.log", settings={("org/gnome/desktop/interface", "color-scheme"): "'prefer-dark'"})
    os.environ.update(WAYLAND_DISPLAY=nested.DISPLAY, GDK_BACKEND="wayland", GSETTINGS_BACKEND="keyfile",
                      XDG_CONFIG_HOME=str(Path(shell.home) / "config"))
    os.environ.pop("DISPLAY", None)
    home = Path(shell.home)
    if not REAL:
        (home / "bin").mkdir()
        shutil.copy(ROOT / "bench/fake_agy.py", home / "bin/agy")
        (home / "models_cache.json").write_text(json.dumps({"models": [{"slug": "gpt-6.3-astra", "visibility": "list", "input_modalities": ["image"],
            "supported_reasoning_levels": [{"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra")]}]}))
        os.environ.update(OPENSKY_AGY=f"{home}/bin/agy", HOME=str(home), CODEX_HOME=str(home), PATH=f"{home}/bin:" + os.environ["PATH"])
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk
    import antigravity
    import connections
    import fastdrive
    import model_info
    import voice_window
    if not REAL:
        voice_window.DRIVE_MODEL = model_info.DRIVE_MODEL = "gpt-6.3-astra"
        patch.object(connections, "read_account", lambda refresh=False: {
            "kind": "chatgpt", "email": "maya@example.com", "workspace": "", "plan": "Plus", "blocked": "", "credits": "", "windows": []}).start()
    if REAL:
        del os.environ["OPENSKY_AGY"]
        # agy keeps its sign-in in the login keyring. Without your own bus it would note "no keyring" for an
        # hour and look signed out everywhere. Its tool server talks to this desktop through the task's socket.
        kept = antigravity.environment
        antigravity.environment = lambda: {**kept(), "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{os.getuid()}/bus"}
    app = Gtk.Application(application_id="org.opensky.Voice")
    state, events = {}, []

    def on_main(function, *args):
        done, box = threading.Event(), []
        GLib.idle_add(lambda: (box.append(function(*args)), done.set(), False)[2])
        done.wait(10)
        return box[0] if box else None

    def task(panel, desk, words, limit):
        on_main(panel.hold_access, desk)
        before = len(events)
        on_main(lambda: (panel.entry.set_text(words), panel.send_text()))
        end = time.monotonic() + limit
        while time.monotonic() < end:
            for kind, value in events[before:]:
                if kind in ("finished", "failed", "paused", "stopped"):
                    return kind, value, events[before:]
            time.sleep(.1)
        return "timeout", "", events[before:]

    def scenario():
        panel = state["panel"]
        original = panel.job_event
        panel.job_event = lambda job, kind, value: (events.append((kind, value)), original(job, kind, value))[1]
        eye, desk = nested.NestedSession(), nested.NestedSession()
        eye.start()
        state["open"] = (eye, desk)

        def shot(name):
            time.sleep(.7)
            eye.screenshot()
            (out / f"{name}.jpg").write_bytes(eye.capture.picture()[0])
        time.sleep(1)
        if REAL:
            shell.launch("gnome-text-editor", "--new-window")
            time.sleep(4)
            fastdrive.save_settings(provider="antigravity:gemini-helium", effort="low")
            desk.start()
            started = time.monotonic()
            kind, value, seen = task(panel, desk, "Type Ocean 42 in the open text editor", 420)
            for line in seen:
                print("   ", str(line)[:200])
            shot("real")
            check("the real task finishes", kind == "finished", f"{kind}: {value} in {time.monotonic() - started:.0f} s")
            return
        on_main(panel.open_settings)
        time.sleep(2)
        page = panel.settings_window.connection
        titles = lambda: [page.thinking.get_model().get_string(i) for i in range(page.thinking.get_model().get_n_items())]
        on_main(lambda: (fastdrive.save_settings(provider="gemini:gemini-3.1-flash-lite"), page.show_level()))
        check("an API-key model says why it has no level", page.thinking_row.get_visible() and not page.thinking.get_visible()
              and "cannot set a level" in page.thinking_note.get_text())
        shot("0-no-level")
        on_main(lambda: (fastdrive.save_settings(provider=""), page.show_level()))
        check("GPT-6.3-Astra offers its five levels", titles() == ["Low", "Medium", "High", "Extra high", "Maximum"], titles())
        check("and starts at Low", page.levels[page.thinking.get_selected()] == "low")
        on_main(page.thinking.set_selected, 3)
        check("a level is saved", fastdrive.settings()["effort"] == "xhigh")
        shot("1-thinking")
        row = page.antigravity
        check("the account is found", row.chip.words.get_text() == "Connected" and "maya" in row.detail.get_text(), row.chip.words.get_text())
        on_main(row.open, True)
        on_main(page.claude.open, True)
        on_main(lambda: page.page.get_ancestor(Gtk.ScrolledWindow).get_vadjustment().set_value(330))
        shot("2-accounts")
        on_main(row.use)
        check("Use plans with it", fastdrive.settings()["provider"] == "antigravity:gemini-helium" and row.use_button.get_label() == "In use")
        check("its own levels are offered", titles() == ["Low", "Medium", "High", "Extra high"], titles())
        on_main(lambda: page.page.get_ancestor(Gtk.ScrolledWindow).get_vadjustment().set_value(0))
        shot("3-in-use")
        on_main(connections.Antigravity.sign_out)
        time.sleep(1.5)
        check("signing out is shown", page.now_chip.words.get_text() == "Signed out" and row.sign_in.get_visible(), page.now_chip.words.get_text())
        on_main(connections.Antigravity.sign_in)
        time.sleep(1.5)
        check("signing in again", row.chip.words.get_text() == "Connected", row.chip.words.get_text())
        on_main(panel.settings_window.window.close)
        desk.start()
        kind, value, seen = task(panel, desk, "press Page Down in the open document", 40)
        check("a task runs through OpenSky's tools", kind == "finished" and "failed" not in value, (kind, value, seen))
        saw = json.loads((home / "agy-task").read_text())
        check("locked down", "command(*)" in saw["settings"]["permissions"]["deny"] and not Path(saw["folder"]).exists())
        shot("4-done")

    def run():
        try:
            scenario()
        except Exception as error:
            check("scenario", False, repr(error))
        for session in state.get("open", ()):
            session.close()
        GLib.idle_add(lambda: (app.release(), app.quit(), False)[2])

    def activate(application):
        fastdrive.save_settings(onboarded=True)
        state["panel"] = voice_window.Panel(application)
        application.hold()
        state["panel"].window.present()
        threading.Thread(target=run, daemon=True).start()
    app.connect("activate", activate)
    try:
        app.run([])
    finally:
        fastdrive.BRAIN.close(final=True)
        shell.close()
    print(f"SUMMARY {sum(results)}/{len(results)} passed -> {out}", flush=True)
    os._exit(not all(results))


main()
