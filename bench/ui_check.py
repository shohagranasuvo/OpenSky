"""Screenshots of every OpenSky window in the nested desktop, for looking at.

    bench/isolated.sh bench/ui_check.py [light]
The real panel and settings run here; only the task on show is made up.
"""
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bench"), str(ROOT)]
import nested  # noqa: E402

THEME = "light" if "light" in sys.argv else "dark"
out = ROOT / "bench/results/ui" / THEME
out.mkdir(parents=True, exist_ok=True)
shell = nested.Shell(out / "shell.log", settings={
    ("org/gnome/desktop/interface", "color-scheme"): f"'prefer-{THEME}'"})
os.environ.update(shell.app_env())
os.environ["OPENSKY_QUIET"] = "1"
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402
import fastdrive  # noqa: E402
import settings_window  # noqa: E402
import voice_window  # noqa: E402

now = time.time()
for ago, outcome, task in ((200000, "finished", "Turn on dark mode in Settings"),
                           (9000, "failed", "Download last month's invoice"),
                           (1500, "finished", "Open Files and sort Downloads by date"),
                           (300, "finished", "Find the next flight from Dhaka to Singapore")):
    fastdrive.record_task({"task": task, "outcome": outcome, "at": now - ago, "steps": [], "answer": "Done."})
app = Gtk.Application(application_id="org.opensky.Voice")


def on_main(function, *args):
    done = threading.Event()
    GLib.idle_add(lambda: (function(*args), done.set(), False)[2])
    done.wait(10)


def script(panel):
    session = nested.NestedSession()
    session.start()

    def shot(name):
        time.sleep(1)
        session.screenshot()
        (out / f"{name}.jpg").write_bytes(session.capture.picture()[0])
    try:
        on_main(lambda: panel.overlay_notice.set_visible("notice" in sys.argv))   # as once installed
        shot("1-home")
        on_main(lambda: (panel.text_panel.set_visible(False), panel.title.set_text("Listening…"),
                         panel.meter.set_visible(True), panel.heard.set_text("open firefox and find the news"),
                         panel.heard.set_visible(True)))
        shot("2-listening")

        def working():
            panel.idle("")
            panel.text_panel.set_visible(False)
            panel.activity.set_visible(True)
            panel.command_label.set_text("Open Firefox and find upcoming hackathons near me")
            panel.title.set_text("Now")
            panel.stop_button.set_visible(False)       # as start_job leaves them
            worker = SimpleNamespace(lines=[("open Firefox", "ok"), ("click e12", "ok"), ("type hackathons", "…")],
                                     line_seconds={0: 1.2, 1: .6}, steps=[])
            panel.job = worker
            keep, voice_window.FastJob = voice_window.FastJob, SimpleNamespace
            panel.show_steps(worker)
            panel.clock.set_text("0:14")
            panel.status_word.set_text("Working")
            panel.status_dot.set_css_classes(["dot", "live"])
            panel.layout()
            voice_window.FastJob = keep
            panel.controls.set_visible(True)
        on_main(working)
        shot("3-working")

        def answered():
            panel.job = None
            panel.title.set_text("Finished")
            panel.pause_button.set_visible(False)
            panel.status_word.set_text("Ready")
            panel.status_dot.set_css_classes(["dot", "ready"])
            panel.log.set_text("I found three:\n\n• Dhaka AI Hack, 14 January\n• Open Source Weekend, 21 January\n"
                               "• Climate Hack, 2 February\n\nThe first one closes registration this Friday.")
            panel.layout()
        on_main(answered)
        shot("4-answer")
        on_main(panel.idle, "")
        on_main(panel.mode.set_selected, 3)
        shot("5-background")
        on_main(panel.mode.set_selected, 0)
        on_main(panel.open_settings)
        for name, *_ in settings_window.Settings.PAGES:
            on_main(panel.settings_window.select, name)
            shot(f"6-settings-{name}")
        on_main(panel.settings_window.window.close)
        on_main(lambda: settings_window.Onboarding(panel).present())
        shot("7-setup")
    finally:
        session.close()
        shell.close()
        os._exit(0)


def activate(application):
    panel = voice_window.Panel(application)
    panel.window.present()
    threading.Thread(target=script, args=(panel,), daemon=True).start()


app.connect("activate", activate)
app.run(None)
