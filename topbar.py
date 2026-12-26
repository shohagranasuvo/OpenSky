"""One Ubuntu AppIndicator. Keep GTK 3 in its own process, separate from GTK 4."""
from pathlib import Path
import json
import os
import re
import subprocess
import sys
import threading

from gi.repository import GLib

# Never export requests, transcript fragments, OCR or provider output to the panel.
STEPS = {
    "Waiting for planner": "Waiting for planner",
    "Checking the desktop": "Checking screen",
    "Checking the screen": "Checking screen",
    "Looking at the screen": "Reading screen",
    "Checking desktop access": "Checking access",
    "Using a keyboard shortcut": "Pressing keys",
    "Moving or clicking the pointer": "Using pointer",
    "Scrolling": "Scrolling",
    "Entering text": "Typing",
    "Starting the local planner": "Planning",
    "Planning task": "Planning", "Plan updated": "Replanning",
    "Moving pointer": "Moving pointer", "Clicking": "Clicking",
    "Right-clicking": "Right-clicking", "Middle-clicking": "Middle-clicking",
    "Double-clicking": "Double-clicking", "Dragging": "Dragging",
    "Verifying result": "Verifying result", "Checking a blocked step": "Checking issue",
    "Waiting for Ubuntu screen sharing": "Waiting for Ubuntu",
    "Ending screen sharing": "Ending sharing",
}


LOCAL = {
    "Open brave": "Opening Brave", "Open files": "Opening Files",
    "Open calculator": "Opening calculator", "Open firefox": "Opening Firefox",
    "Open youtube": "Opening YouTube", "Open facebook": "Opening Facebook",
    "Open chess": "Opening Chess.com", "Open github": "Opening GitHub",
    "Open settings": "Opening Settings", "Open text editor": "Opening Text Editor",
    "Open only office": "Opening ONLYOFFICE", "Open browser": "Opening browser",
    "Open canva": "Opening Canva", "Open google": "Opening Google",
    "Scroll down": "Scrolling down", "Scroll up": "Scrolling up",
    "Show desktop": "Showing desktop", "Next tab": "Next tab",
    "Previous tab": "Previous tab", "Zoom in": "Zooming in",
    "Zoom out": "Zooming out", "Reset zoom": "Resetting zoom",
    "Switch window": "Switching windows", "New tab": "Opening tab",
}


def navigation_status(action):
    if action.startswith("move pointer to "):
        return "Moving pointer"
    return LOCAL.get(action.capitalize(), "Pressing keys")


def step(value):
    return STEPS.get(value, "Working…")


def goal(task):
    """Select a fixed public label without copying any private task content."""
    words = re.sub(r"^(?:please |can you |could you |now )+", "", task.strip().lower())
    return {
        "find": "Finding items", "search": "Searching", "look": "Searching",
        "open": "Opening item", "launch": "Opening app", "play": "Starting playback",
        "summarize": "Summarizing", "summarise": "Summarizing", "read": "Reading",
        "translate": "Translating", "check": "Checking", "review": "Reviewing",
        "write": "Writing", "draft": "Drafting", "create": "Creating",
        "switch": "Switching", "change": "Updating", "compare": "Comparing",
        "explain": "Explaining", "show": "Locating",
    }.get(words.partition(" ")[0], "Working")


def describe(status, live=False, waiting=0, sharing=False, activity="", elapsed=0,
             number=0, speech="", active_model=""):
    title, detail = {
        "": ("Ready · Mic off", "Press F8, then Enter in OpenSky to start voice"),
        "Listening…": ("Listening · Online" if live or "online" in speech.lower() else "Listening", "Speak now. Say “cancel” to interrupt or “stop listening” to end"),
        "Model info": ("Model info · Open menu", "Voice and Drive model details below"),
        "Hearing you": ("Hearing you…", "Pause briefly to send your command"),
        "Starting task": ("Planning", "Preparing the next action"),
        "Switching tasks": ("Switching tasks", "Stopping the old task before starting another"),
        "Cancelled": ("Cancelled", "Waiting commands cleared"),
        "Task ended": ("Finished", "Open OpenSky to see the result"),
        "Starting mic": ("Starting microphone…", "Wait for Listening before speaking"),
        "Sharing": ("Sharing · Mic off", "Desktop connected and ready for a task"),
        "Connecting…": ("Connecting to Ubuntu…", "Check for a screen sharing prompt"),
        "Working…": ("Working on task", "Open OpenSky to see the latest step"),
        "Paused": ("Paused · Check OpenSky", "Review the task before resuming"),
        "Say confirm": ("Waiting for confirmation", "Say confirm or cancel"),
        "Check OpenSky": ("Task interrupted", "Open OpenSky for details"),
        "Voice error": ("Voice issue", "Check OpenSky for details and try again"),
        "Mic on · Translating": ("Translating speech", "You can keep speaking"),
        "Mic on · Transcribing": ("Recognizing speech", "You can keep speaking"),
    }.get(status, (status, "Open OpenSky for task details"))
    if activity:
        operation = "Planning" if status == "Working…" else title
        title = f"{activity} · {operation}" if activity != operation else operation
        if number:
            detail = f"Step {number}  ·  {operation}"
            title = f"{number}. {title}"
        if elapsed >= 5:
            title += f" · {elapsed // 60}:{elapsed % 60:02d}"
    if active_model and len(active_model) <= 26:
        # Preserve space for the action and mic state. Full names stay in the menu.
        if status in ("Mic on · Translating", "Mic on · Transcribing", "Translating…", "Transcribing…"):
            title = ("Translating" if "Translating" in status else "Transcribing") + " · " + active_model
        elif activity and not waiting and not speech and len(title) <= 26:
            title = active_model + " · " + title
    if live and status not in ("Listening…", "Hearing you"):
        title += " · " + (speech or "Mic on")
    if waiting:
        title += f" · {waiting} waiting"
        detail += "  ·  Commands run in order"
    if sharing and status != "Sharing":
        detail += "  ·  Screen sharing on"
    return title, detail


class TopBar:
    def __init__(self, show, stop, cancel, quit_all=None, settings=None):
        self.child = None
        self.last = None
        self.display = None
        self.ready = False
        try:
            self.child = subprocess.Popen(
                ["/usr/bin/python3", "-I", str(Path(__file__).resolve())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        except OSError:
            return

        child = self.child

        def receive():
            for event in child.stdout:
                if event.strip() == "ready":
                    self.ready = True
                elif event.strip() == "offline":
                    self.ready = False
                elif event.strip() == "show":
                    GLib.idle_add(show)
                elif event.strip() == "settings" and settings:
                    GLib.idle_add(settings)
                elif event.strip() == "cancel":
                    GLib.idle_add(cancel)
                elif event.strip() == "stop":
                    GLib.idle_add(stop)
                elif event.strip() == "quit" and quit_all:
                    GLib.idle_add(quit_all)
            self.ready = False
            child.wait()
        threading.Thread(target=receive, daemon=True, name="opensky-indicator").start()

    def update(self, label, *, models=("", ""), **state):
        display = (*describe(label, **state), *models)
        self.last = label
        if not self.child or display == self.display or self.child.poll() is not None:
            return
        try:
            self.child.stdin.write(json.dumps(display) + "\n")
            self.display = display
        except (OSError, ValueError):
            pass

    def close(self):
        """Take the tray icon away now. The process ends itself when its input closes."""
        child, self.child, self.ready = self.child, None, False
        if child:
            try:
                child.stdin.close()
            except OSError:
                pass
            try:
                child.wait(1)
            except subprocess.TimeoutExpired:
                child.terminate()


def report(event, quit):
    """Report to OpenSky. If OpenSky has gone, quit quietly instead of raising."""
    try:
        print(event, flush=True)
        return True
    except (BrokenPipeError, ValueError):
        try:
            # Stop Python's own exit-time flush from raising again.
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        quit()
        return False


def run():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import Gtk, AyatanaAppIndicator3 as A
    icon = str(Path(__file__).with_name("opensky.svg"))

    send = lambda event: report(event, lambda: GLib.idle_add(Gtk.main_quit))
    item = A.Indicator.new("opensky", icon, A.IndicatorCategory.APPLICATION_STATUS)
    item.set_title("OpenSky")
    menu = Gtk.Menu()
    headline, explanation = Gtk.MenuItem(), Gtk.MenuItem()
    speech_info, planner_info = Gtk.MenuItem(), Gtk.MenuItem()
    for row in (headline, explanation, speech_info, planner_info):
        row.set_sensitive(False)
        menu.append(row)
    menu.append(Gtk.SeparatorMenuItem())
    rows = {}
    for name, event in (("Open OpenSky", "show"), ("Settings", "settings"), ("Cancel current voice task", "cancel"),
                        ("Stop task, mic and sharing", "stop"), (None, None), ("Quit OpenSky", "quit")):
        if name is None:
            menu.append(Gtk.SeparatorMenuItem())
            continue
        rows[event] = Gtk.MenuItem(label=name)
        rows[event].connect("activate", lambda _, code=event: send(code))
        menu.append(rows[event])
    menu.show_all()
    item.set_menu(menu)
    item.set_status(A.IndicatorStatus.ACTIVE)
    item.connect("connection-changed", lambda _, connected: send("ready" if connected else "offline"))

    def render(title, detail, speech, planner):
        speech_info.set_label(speech)
        planner_info.set_label(planner)
        idle = title == describe("")[0]
        item.set_label("" if idle else title, "")   # idle: just the icon
        for event in ("cancel", "stop"):
            rows[event].set_visible(not idle)
        headline.set_label(title)
        explanation.set_label(detail)
        return False

    def messages():
        for line in sys.stdin:
            GLib.idle_add(render, *json.loads(line))
        GLib.idle_add(Gtk.main_quit)
    threading.Thread(target=messages, daemon=True).start()
    Gtk.main()


if __name__ == "__main__":
    run()
