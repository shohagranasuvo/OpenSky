"""Accessible controls of the active window, pressed by id instead of guessed pixels.

Adapted from Freefall's element tables. The table holds only the focused app's
visible controls: role, name and state. Pressing re-reads the element and refuses
a stale target whose role or name changed. Password fields are never listed.
Each press still passes OpenSky's takeover and review checks in server.py.
"""
import json
import re
import threading
import time

import os

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib  # noqa: E402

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
    """None for a missing element: browsers and others report children that no longer exist."""
    if element is None:
        return None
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


_bus = {"checked": 0.0, "ok": False}


def available():
    """libatspi aborts the whole process when the accessibility bus is missing, so check
    it over plain D-Bus first, with short timeouts. Cached for 30 seconds."""
    now = time.monotonic()
    if now - _bus["checked"] < 30:
        return _bus["ok"]
    ok = False
    try:
        address = os.environ.get("AT_SPI_BUS_ADDRESS")
        if not address:
            session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            address = session.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress",
                                        None, GLib.VariantType("(s)"), Gio.DBusCallFlags.NO_AUTO_START,
                                        800, None).unpack()[0]
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        Gio.DBusConnection.new_for_address_sync(address, flags, None, None).close_sync(None)
        ok = True
    except GLib.Error:
        ok = False
    _bus.update(checked=now, ok=ok)
    return ok


def snapshot(budget=0.4):
    """Number the active window's visible controls. Returns (app name, rows)."""
    deadline = time.monotonic() + budget
    if not available():
        with lock:
            table.clear()
        return "", []
    with lock:
        table.clear()
        try:
            app, window = active_window()
        except GLib.Error:
            return "", []
        rows, queue = [], [window] if window else []
        while queue and len(rows) < MAX and time.monotonic() < deadline:
            element = queue.pop(0)
            if element is None:
                continue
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


FOCUS_ROLES = {"password text": "secure", "combo box": "combobox", "terminal": "terminal",
               "document text": "document", "document web": "document", "document frame": "document",
               "push button": "button", "toggle button": "toggle", "check box": "checkbox",
               "radio button": "radio", "menu item": "menuitem", "link": "link", "page tab": "tab",
               "list item": "item", "tree item": "item", "table cell": "cell"}


def focus_role(role, multi_line, name=""):
    """An AT-SPI role in the words Freefall's safety gate reads (field, document, secure…)."""
    if role in ("entry", "text", "spin button", "editbar", "paragraph"):
        if "password" in name.lower():
            return "secure"
        return "document" if multi_line else "field"
    return FOCUS_ROLES.get(role, role.replace(" ", ""))


def focus(budget=0.25):
    """The focused element of the active window as Freefall's client.state ax_focus:
    {role, title, context?}. Never a field's value. None when nothing can be named."""
    if not available():
        return None
    deadline = time.monotonic() + budget
    try:
        app, window = active_window()
    except GLib.Error:
        return None
    if window is None:
        return None
    try:
        dialog = clean(window.get_name()) if window.get_role_name() in ("dialog", "alert", "file chooser") else None
    except GLib.Error:
        dialog = None
    queue = [window]
    seen = 0
    while queue and time.monotonic() < deadline and seen < 1500:
        element = queue.pop(0)
        seen += 1
        try:
            state = states(element)
            if state is None or not state.contains(Atspi.StateType.SHOWING):
                continue
            if state.contains(Atspi.StateType.FOCUSED):
                role = element.get_role_name()
                name = clean(element.get_name()) or clean(element.get_description())
                parent, hops = element.get_parent(), 0
                while not name and parent is not None and hops < 4:
                    name, parent, hops = clean(parent.get_name()), parent.get_parent(), hops + 1
                report = {"role": focus_role(role, state.contains(Atspi.StateType.MULTI_LINE), name),
                          "title": name}
                if dialog is not None:
                    report["context"] = dialog
                return report
            count = element.get_child_count()
            queue.extend(element.get_child_at_index(i) for i in range(min(count, 200)))
        except GLib.Error:
            continue
    return None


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


# ---------------------------------------------------------------- Private mode

# Visible app windows, bottom to top, as the GNOME Shell overlay reports them (Wayland tells
# no client where windows are). Process id, app name and rectangles only, never titles.
_windows = {"at": 0.0, "list": [], "monitor": None}


def _rect(value):
    if (isinstance(value, list) and len(value) == 4 and all(isinstance(v, int) and not isinstance(v, bool)
                                                           and abs(v) < 100000 for v in value)
            and value[2] > 0 and value[3] > 0):
        return value
    return None


def report_windows(argument):
    """Store one report from the overlay. Malformed reports are dropped whole."""
    try:
        data = json.loads(argument)
        rows = []
        for item in data["windows"][:30]:
            pid, app = item["pid"], item["app"]
            buffer, frame = _rect(item["buffer"]), _rect(item["frame"])
            if not (isinstance(pid, int) and pid > 0 and isinstance(app, str) and len(app) <= 128
                    and isinstance(item.get("focused"), bool) and buffer and frame):
                return False
            rows.append({"pid": pid, "app": clean(app), "focused": item["focused"],
                         "buffer": buffer, "frame": frame})
        monitor = _rect(data.get("monitor"))
    except (ValueError, KeyError, TypeError):
        return False
    with lock:
        _windows.update(at=time.monotonic(), list=rows, monitor=monitor)
    return True


def windows(max_age=3.0):
    """(windows bottom to top, primary monitor rect), or ([], None) when no fresh report."""
    with lock:
        if not _windows["monitor"] or time.monotonic() - _windows["at"] > max_age:
            return [], None
        return list(_windows["list"]), _windows["monitor"]


def frontmost(exclude_pid=0):
    """The focused app window as {pid, app}, or None. OpenSky's own windows never count."""
    rows, _ = windows()
    for row in reversed(rows):
        if row["focused"] and row["pid"] != exclude_pid:
            return {"pid": row["pid"], "app": row["app"]}
    return None


def private_mask(pid, size):
    """A mask (PIL "L", frame size) that shows only `pid`'s windows: their visible frames,
    minus every other window stacked above them. None when that cannot be known, so the
    caller sends a black frame instead of the screen."""
    from PIL import Image, ImageDraw
    rows, monitor = windows()
    if not monitor:
        return None
    mx, my, mw, mh = monitor
    sx, sy = size[0] / mw, size[1] / mh

    def box(rect):
        x, y, w, h = rect
        return ((x - mx) * sx, (y - my) * sy, (x - mx + w) * sx - 1, (y - my + h) * sy - 1)
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    shown = False
    for row in rows:  # bottom to top: a later window covers an earlier one
        if row["pid"] == pid:
            draw.rectangle(box(row["frame"]), fill=255)
            shown = True
        elif shown:
            draw.rectangle(box(row["buffer"]), fill=0)
    return mask if shown else Image.new("L", size, 0)
