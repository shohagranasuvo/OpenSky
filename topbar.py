"""One Ubuntu AppIndicator. Keep GTK 3 in its own process, separate from GTK 4."""
from pathlib import Path
import subprocess
import sys
import threading

from gi.repository import GLib

# Never export requests, transcript fragments, OCR or provider output to the panel.
STEPS = {
    "Checking the desktop": "Checking screen",
    "Checking the screen": "Checking screen",
    "Looking at the screen": "Reading screen",
    "Checking desktop access": "Checking access",
    "Using a keyboard shortcut": "Pressing keys",
    "Moving or clicking the pointer": "Using pointer",
    "Scrolling": "Scrolling",
    "Entering text": "Typing",
    "Starting the local planner": "Planning",
}


LOCAL = {
    "Open brave": "Opening Brave", "Open files": "Opening Files",
    "Open calculator": "Opening calculator", "Open firefox": "Opening Firefox",
    "Open youtube": "Opening YouTube", "Open facebook": "Opening Facebook",
    "Open chess": "Opening Chess.com", "Open github": "Opening GitHub",
    "Scroll down": "Scrolling down", "Scroll up": "Scrolling up",
    "Switch window": "Switching windows", "New tab": "Opening tab",
}


def step(value):
    return STEPS.get(value, "Working…")


class TopBar:
    def __init__(self, show, stop):
        self.child = None
        self.last = None
        self.ready = False
        try:
            self.child = subprocess.Popen(
                ["/usr/bin/python3", "-I", str(Path(__file__).resolve())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        except OSError:
            return

        def receive():
            for event in self.child.stdout:
                if event.strip() == "ready":
                    self.ready = True
                elif event.strip() == "offline":
                    self.ready = False
                elif event.strip() == "show":
                    GLib.idle_add(show)
                elif event.strip() == "stop":
                    GLib.idle_add(stop)
            self.ready = False
            self.child.wait()
        threading.Thread(target=receive, daemon=True, name="opensky-indicator").start()

    def update(self, label):
        if not self.child or label == self.last or self.child.poll() is not None:
            return
        try:
            self.child.stdin.write(label + "\n")
            self.last = label
        except (OSError, ValueError):
            pass

    def close(self):
        if self.child:
            try:
                self.child.stdin.close()
            except OSError:
                pass


def run():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import Gtk, AyatanaAppIndicator3 as A
    icon = str(Path(__file__).with_name("opensky.svg"))
    item = A.Indicator.new("opensky", icon, A.IndicatorCategory.APPLICATION_STATUS)
    item.set_title("OpenSky")
    menu = Gtk.Menu()
    for name, event in (("Show OpenSky", "show"), ("Stop task and sharing", "stop")):
        row = Gtk.MenuItem(label=name)
        row.connect("activate", lambda _, code=event: print(code, flush=True))
        menu.append(row)
    menu.show_all()
    item.set_menu(menu)
    item.set_status(A.IndicatorStatus.ACTIVE)
    item.connect("connection-changed", lambda _, connected: print("ready" if connected else "offline", flush=True))

    def messages():
        for line in sys.stdin:
            GLib.idle_add(item.set_label, line.strip(), "")
        GLib.idle_add(Gtk.main_quit)
    threading.Thread(target=messages, daemon=True).start()
    Gtk.main()


if __name__ == "__main__":
    run()
