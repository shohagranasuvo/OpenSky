"""Accessible controls of the active window, pressed by id instead of guessed pixels.

Adapted from Freefall's element tables. The table holds only the focused app's
visible controls: role, name and state. Pressing re-reads the element and refuses
a stale target whose role or name changed. Password fields are never listed.
Each press still passes OpenSky's takeover and review checks in server.py.
"""
import re
import threading
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

ROLES = {"push button": "button", "button": "button", "toggle button": "toggle", "check box": "checkbox",
         "radio button": "radio", "menu item": "menuitem", "check menu item": "menuitem",
         "radio menu item": "menuitem", "link": "link", "page tab": "tab", "combo box": "combobox",
         "entry": "entry", "text": "text", "spin button": "spin", "list item": "item",
         "tree item": "item", "slider": "slider", "switch": "switch"}
TEXTUAL = {"entry", "text", "spin"}
LEAF = {"button", "toggle", "checkbox", "radio", "link", "menuitem", "switch"}
SKIP_APPS = {"gnome-shell", "xdg-desktop-portal-gtk", "xdg-desktop-portal-gnome", "ibus-extension-gtk3",
             "OpenSky", "voice_window.py", "mutter-x11-frames"}
MAX = 80
lock = threading.Lock()
table = {}  # "e12" -> (element, role, name)


def clean(text):
    text = re.sub(r"[​-‏‪-‮⁦-⁩]", "", text or "")
    return " ".join(text.split())[:60]


def states(element):
    try:
        return element.get_state_set()
    except GLib.Error:
        return None


def usable(state):
    # GTK 4 reports SENSITIVE; GTK 3, Qt and browsers report ENABLED.
    return state.contains(Atspi.StateType.ENABLED) or state.contains(Atspi.StateType.SENSITIVE)


def active_window():
    """The focused window, else the only visible app window. Never guess between several."""
    desktop = Atspi.get_desktop(0)
    showing = []
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app is None or (app.get_name() or "") in SKIP_APPS:
            continue
        for k in range(app.get_child_count()):
            window = app.get_child_at_index(k)
            state = states(window) if window else None
            if state and state.contains(Atspi.StateType.ACTIVE):
                return app.get_name() or "", window
            if state and state.contains(Atspi.StateType.SHOWING):
                showing.append((app.get_name() or "", window))
    return showing[0] if len(showing) == 1 else ("", None)


def snapshot(budget=0.4):
    """Number the active window's visible controls. Returns (app name, rows)."""
    deadline = time.monotonic() + budget
    with lock:
        table.clear()
        try:
            app, window = active_window()
        except GLib.Error:
            return "", []
        rows, queue = [], [window] if window else []
        while queue and len(rows) < MAX and time.monotonic() < deadline:
            element = queue.pop(0)
            try:
                role = element.get_role_name()
                state = states(element)
                if state is None or not state.contains(Atspi.StateType.SHOWING):
                    continue
                name = clean(element.get_name())
                count = element.get_child_count()
            except GLib.Error:
                continue
            if role == "password text" or (role in ("entry", "text") and "password" in name.lower()):
                continue
            kind = ROLES.get(role)
            if kind and (name or kind in TEXTUAL):
                number = f"e{len(table) + 1}"
                table[number] = (element, role, name)
                flags = []
                if state.contains(Atspi.StateType.FOCUSED):
                    flags.append("focused")
                if state.contains(Atspi.StateType.CHECKED):
                    flags.append("checked")
                if not usable(state):
                    flags.append("disabled")
                rows.append(f"{number}: {kind} \"{name or 'text field'}\"" + (f" ({', '.join(flags)})" if flags else ""))
                if kind in LEAF:
                    continue  # a control's children are only its label
            queue.extend(element.get_child_at_index(i) for i in range(min(count, 400)))
        return app, rows


def describe(app, rows):
    if not rows:
        return ""
    return (f"Accessible controls in the active window ({clean(app)}). For these use "
            "desktop_control(element=\"eN\", name=...): it is exact. Use pixels only for targets "
            "not listed.\n" + "\n".join(rows))


def lookup(number):
    with lock:
        if number not in table:
            raise ValueError("Unknown element. Observe again for a fresh element list.")
        element, role, name = table[number]
    try:
        if element.get_role_name() != role or clean(element.get_name()) != name:
            raise ValueError("That element changed. Observe again before acting.")
        state = states(element)
        if state is None or not state.contains(Atspi.StateType.SHOWING):
            raise ValueError("That element is no longer visible. Observe again.")
        if not usable(state):
            raise ValueError("That element is disabled.")
    except GLib.Error as error:
        raise ValueError("That element is gone. Observe again.") from error
    return element, role, name


def press(number):
    """Activate a listed control. Accessibility errors never end the desktop session."""
    try:
        return _press(number)
    except GLib.Error as error:
        # Menu buttons can open their popover without confirming over D-Bus.
        raise ValueError("The app did not confirm the action. It may still have happened: "
                         "observe before retrying, and use the pointer if nothing changed.") from error


def _press(number):
    element, role, name = lookup(number)
    action = element.get_action_iface()
    count = action.get_n_actions() if action else 0
    if count < 1 or ROLES.get(role) in TEXTUAL:
        component = element.get_component_iface()
        if component is None or not component.grab_focus():
            raise ValueError("That element cannot be pressed. Use the pointer instead.")
        return name
    names = [action.get_action_name(i) for i in range(count)]
    index = next((i for i, n in enumerate(names) if n in ("click", "press", "activate", "toggle", "jump")), 0)
    if not action.do_action(index):
        raise ValueError("The app refused the action. Use the pointer instead.")
    return name


def name_of(number):
    with lock:
        entry = table.get(number)
    return entry[2] if entry else ""
