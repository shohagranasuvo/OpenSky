#!/usr/bin/python3 -I
"""OpenSky Live Activity fallback window for desktops without the GNOME Shell extension.

GTK 3 in its own process, like topbar.py. Placement, best first:
  * wlr layer-shell (KDE Plasma, Hyprland, Sway, labwc, ...): a true top overlay that takes
    keyboard focus only while the instruction field is in use;
  * X11 (XFCE and others): an undecorated keep-above window that does not accept focus
    until the field is clicked;
  * any other Wayland compositor: a small normal window. The compositor decides where it goes.
It reads the same private events as the GNOME extension. OpenSky starts it and trusts only
this process id.

Only one copy runs. For desktop shortcuts, a second launch hands a command to it:
  overlay_window.py stop | voice | mic | show | panel | hide
"stop" also sends OpenSky's emergency stop, so it works even when no overlay is running.
"""
import json
import os
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

try:
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import GtkLayerShell  # noqa: E402
except (ValueError, ImportError):
    GtkLayerShell = None

BUS, PATH, IFACE = "org.opensky.Voice", "/org/opensky/Activity", "org.opensky.Activity"
COLORS = {
    "IDLE": "#8a8f98", "LISTENING": "#22d3ee", "PROCESSING": "#a78bfa", "EXECUTING": "#3b82f6",
    "SPEAKING": "#2dd4bf", "WAITING_FOR_INPUT": "#38bdf8", "WAITING_FOR_APPROVAL": "#f59e0b",
    "PAUSED": "#fb923c", "COMPLETED": "#22c55e", "ERROR": "#ef4444", "DISCONNECTED": "#6b7280",
}
LABELS = {
    "IDLE": "Ready", "LISTENING": "Listening", "PROCESSING": "Thinking", "EXECUTING": "Working",
    "SPEAKING": "Reply", "WAITING_FOR_INPUT": "Your turn", "WAITING_FOR_APPROVAL": "Approval needed",
    "PAUSED": "Paused", "COMPLETED": "Done", "ERROR": "Problem", "DISCONNECTED": "Offline",
}
CSS = b"""
window.opensky { background-color: transparent; }
.capsule { background-color: rgba(14,20,33,0.90); border-radius: 999px; padding: 6px 14px 6px 6px;
           border: 1px solid rgba(255,255,255,0.10); color: #eef3ff; }
.panel { background-color: rgba(14,20,33,0.95); border-radius: 16px; padding: 12px 14px;
         border: 1px solid rgba(255,255,255,0.10); color: #eef3ff; margin-top: 6px; }
.badge { font-weight: bold; font-size: 9pt; }
.message { font-size: 10pt; color: #eef3ff; }
.title { font-size: 8pt; font-weight: bold; color: rgba(238,243,255,0.5); }
.approval { background-color: rgba(245,158,11,0.12); border: 1px solid rgba(245,158,11,0.45);
            border-radius: 12px; padding: 10px; }
.approval-title { font-weight: bold; color: #fde68a; }
button.approve { background-image: none; background-color: #16a34a; color: white; border-radius: 9px; border: none; }
button.reject { background-image: none; background-color: rgba(239,68,68,0.25); color: #fecaca; border-radius: 9px; border: none; }
button.plain, button.round { background-image: none; background-color: rgba(255,255,255,0.08); color: #eef3ff;
                             border-radius: 9px; border: none; }
button.stop { background-image: none; background-color: rgba(239,68,68,0.85); color: white; border-radius: 9px; border: none; }
entry { background-color: rgba(255,255,255,0.08); color: #eef3ff; border-radius: 9px;
        border: 1px solid rgba(255,255,255,0.12); }
"""
FORWARD = {"stop", "voice", "mic", "show", "panel", "hide"}  # never approve: that needs a click
STOP_PATH, STOP_IFACE = "/org/local/UbuntuDesktopControl", "org.local.UbuntuDesktopControl"
QUIET = ("transcript.partial", "action.completed", "session.ready", "microphone.started", "microphone.stopped")


class Overlay(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="OpenSky activity", application=app)
        self.app = app
        self.state = {"state": "DISCONNECTED", "message": "OpenSky is not running.", "timeline": [],
                      "controls": {}, "mic": "off", "approval": None, "response": "", "task": "",
                      "partial": "", "instruction": ""}
        self.levels = [0.0] * 18
        self.session, self.sequence, self.connected = "", 0, False
        self.expanded = self.pinned = self.auto = False
        self.subscription = self.watch = 0
        self.layer = bool(GtkLayerShell and GtkLayerShell.is_supported())
        self.get_style_context().add_class("opensky")
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.set_visual(visual)
        self.set_app_paintable(True)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        if self.layer:
            GtkLayerShell.init_for_window(self)
            GtkLayerShell.set_namespace(self, "opensky-activity")
            GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
            GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, 6)
            GtkLayerShell.set_exclusive_zone(self, 0)  # sit below panels, reserve no space
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        else:
            self.set_keep_above(True)
            self.set_accept_focus(False)
            self.set_focus_on_map(False)
            self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
            self.stick()

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(outer)
        self.capsule = Gtk.EventBox()
        capsule_box = Gtk.Box(spacing=9)
        capsule_box.get_style_context().add_class("capsule")
        self.capsule.add(capsule_box)
        self.capsule.connect("button-press-event", lambda *_: self.toggle(True))
        icon = Gtk.Image()
        try:
            from gi.repository import GdkPixbuf
            icon.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "opensky.svg"), 24, 24))
        except GLib.Error:
            icon.set_from_icon_name("dialog-information-symbolic", Gtk.IconSize.LARGE_TOOLBAR)
        self.badge = Gtk.Label(xalign=0)
        self.badge.get_style_context().add_class("badge")
        self.message = Gtk.Label(xalign=0, max_width_chars=48, ellipsize=Pango.EllipsizeMode.END)
        self.message.get_style_context().add_class("message")
        self.wave = Gtk.DrawingArea()
        self.wave.set_size_request(60, 18)
        self.wave.connect("draw", self.draw_wave)
        self.mic = Gtk.Image()
        for widget in (icon, self.badge, self.message, self.wave, self.mic):
            capsule_box.pack_start(widget, False, False, 0)
        outer.pack_start(self.capsule, False, False, 0)

        self.panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.panel.get_style_context().add_class("panel")
        self.panel.set_size_request(420, -1)
        self.approval = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.approval.get_style_context().add_class("approval")
        self.approval_title = Gtk.Label(xalign=0, wrap=True)
        self.approval_title.get_style_context().add_class("approval-title")
        self.approval_detail = Gtk.Label(xalign=0, wrap=True)
        row = Gtk.Box(spacing=8, homogeneous=True)
        for label, action, style in (("Approve", "approve", "approve"), ("Reject", "reject", "reject"),
                                     ("Cancel", "cancel", "plain")):
            button = Gtk.Button(label=label)
            button.get_style_context().add_class(style)
            button.connect("clicked", lambda _b, a=action: self.answer(a))
            row.pack_start(button, True, True, 0)
        for widget in (self.approval_title, self.approval_detail, row):
            self.approval.pack_start(widget, False, False, 0)
        self.panel.pack_start(self.approval, False, False, 0)
        self.fields = {}
        for key, title in (("task", "Task"), ("message", "Now"), ("response", "OpenSky")):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            heading = Gtk.Label(label=title, xalign=0)
            heading.get_style_context().add_class("title")
            value = Gtk.Label(xalign=0, wrap=True, max_width_chars=56)
            value.get_style_context().add_class("message")
            box.pack_start(heading, False, False, 0)
            box.pack_start(value, False, False, 0)
            self.panel.pack_start(box, False, False, 0)
            self.fields[key] = (box, value)
        heading = Gtk.Label(label="Recent activity", xalign=0)
        heading.get_style_context().add_class("title")
        self.timeline = Gtk.Label(xalign=0, wrap=True, max_width_chars=56)
        self.panel.pack_start(heading, False, False, 0)
        self.panel.pack_start(self.timeline, False, False, 0)
        inputs = Gtk.Box(spacing=6)
        self.entry = Gtk.Entry(placeholder_text="Tell OpenSky what to do…", hexpand=True)
        self.entry.connect("activate", lambda *_: self.send())
        self.entry.connect("button-press-event", self.want_keyboard)
        self.entry.connect("focus-out-event", lambda *_: self.release_keyboard())
        inputs.pack_start(self.entry, True, True, 0)
        inputs.pack_start(self.small("Send", lambda *_: self.send()), False, False, 0)
        self.panel.pack_start(inputs, False, False, 0)
        controls = Gtk.Box(spacing=6)
        self.mic_button = self.small("Mic", lambda *_: self.command("mic"))
        self.pause_button = self.small("Pause", lambda *_: self.command("pause"))
        self.resume_button = self.small("Resume", lambda *_: self.command("resume"))
        self.stop_button = self.small("Stop", lambda *_: self.command("stop"), "stop")
        self.hint = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, hexpand=True)
        for widget in (self.mic_button, self.pause_button, self.resume_button, self.stop_button, self.hint,
                       self.small("Open", lambda *_: self.command("show")),
                       self.small("Collapse", lambda *_: self.toggle(True, False))):
            controls.pack_start(widget, widget is self.hint, widget is self.hint, 0)
        self.panel.pack_start(controls, False, False, 0)
        outer.pack_start(self.panel, False, False, 0)

        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.subscription = self.bus.signal_subscribe(BUS, IFACE, "Event", PATH, None, Gio.DBusSignalFlags.NONE,
                                                      self.on_event, None)
        self.watch = Gio.bus_watch_name_on_connection(self.bus, BUS, Gio.BusNameWatcherFlags.NONE,
                                                      lambda *_: self.subscribe(), lambda *_: self.vanished())
        self.connect("destroy", self.cleanup)
        self.show_all()
        self.panel.hide()
        self.render()

    def small(self, label, callback, style="round"):
        button = Gtk.Button(label=label)
        button.get_style_context().add_class(style)
        button.connect("clicked", callback)
        return button

    # ---- keyboard only while typing ---------------------------------------------------
    def want_keyboard(self, *_):
        if self.layer:
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.ON_DEMAND)
        else:
            self.set_accept_focus(True)
            self.present()
        self.entry.grab_focus()
        return False

    def release_keyboard(self):
        if self.layer:
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        else:
            self.set_accept_focus(False)
        return False

    # ---- D-Bus -----------------------------------------------------------------------
    def call(self, method, params, reply, callback):
        def done(bus, result):
            try:
                value = bus.call_finish(result)
            except GLib.Error as error:
                callback(None, error)
                return
            callback(value, None)
        self.bus.call(BUS, PATH, IFACE, method, params, GLib.VariantType(reply) if reply else None,
                      Gio.DBusCallFlags.NO_AUTO_START, 4000, None, done)

    def subscribe(self, attempt=0):
        def done(reply, error):
            if error:
                if attempt < 20:  # OpenSky owns its name a moment before the object exists
                    GLib.timeout_add(500, self.subscribe, attempt + 1)
                return
            snapshot = json.loads(reply.unpack()[0])
            self.session, self.sequence, self.connected = snapshot["session_id"], snapshot["sequence"], True
            self.apply(snapshot)
        self.call("Subscribe", None, "(s)", done)
        return False

    def vanished(self):
        self.connected, self.session, self.sequence = False, "", 0
        self.state.update(state="DISCONNECTED", message="OpenSky is not running.", approval=None,
                          controls={}, mic="off", partial="")
        self.render()
        GLib.timeout_add_seconds(5, self.leave_if_gone)

    def leave_if_gone(self):
        # The fallback belongs to one OpenSky run: leave after showing "offline" briefly.
        if not self.connected:
            self.destroy()
        return False

    def on_event(self, _bus, _sender, _path, _iface, _signal, params, *_):
        if not self.connected:
            return
        try:
            event = json.loads(params.unpack()[0])
        except (ValueError, TypeError):
            return
        if event.get("session_id") != self.session:
            self.subscribe()
            return
        if event.get("sequence", 0) <= self.sequence:
            return  # duplicate or stale
        self.sequence = event["sequence"]
        self.apply(event)

    def command(self, action, argument=""):
        def done(reply, error):
            ok, message = reply.unpack() if reply else (False, "OpenSky did not respond.")
            if message or not ok:
                self.hint.set_text(message or "Not available right now.")
            if action == "instruct" and ok:
                self.entry.set_text("")
                self.release_keyboard()
        self.call("Command", GLib.Variant("(ss)", (action, argument)), "(bs)", done)

    def answer(self, action):
        approval = self.state.get("approval")
        if approval:
            self.command(action, approval["id"])

    def send(self):
        text = self.entry.get_text().strip()
        if text:
            self.command("instruct", text)

    # ---- state -----------------------------------------------------------------------
    def apply(self, event):
        s = self.state
        if event["type"] == "snapshot":
            s.update(event)
        elif event["type"] == "microphone.level":
            if s.get("mic") == "listening":
                self.levels = self.levels[1:] + [float(event.get("level", 0))]
                self.wave.queue_draw()
            return
        else:
            for key in ("state", "controls", "mic", "task", "instruction", "response", "partial", "approval"):
                if key in event:
                    s[key] = event[key]
            if event.get("message"):
                s["message"] = event["message"]
                if event["type"] not in QUIET:
                    s["timeline"] = (s.get("timeline") or [])[-13:] + [
                        {"time": event["timestamp"], "message": event["message"]}]
        needs = bool(s.get("approval")) or s["state"] == "WAITING_FOR_INPUT"
        if needs and not self.expanded:
            self.toggle(False, True)
        elif not needs and self.auto and not self.pinned:
            self.toggle(False, False)
        self.render()

    def toggle(self, by_user, value=None):
        new = (not self.expanded) if value is None else value
        if by_user:
            self.pinned = new
        self.auto = (not by_user) and new
        self.expanded = new
        self.panel.set_visible(new)
        if not new:
            self.release_keyboard()
        self.resize(1, 1)
        return True

    def render(self):
        s = self.state
        color = COLORS.get(s["state"], "#8a8f98")
        label = GLib.markup_escape_text(LABELS.get(s["state"], ""))
        self.badge.set_markup(f"<span foreground='{color}'>{label}</span>")
        text = s.get("message") or ""
        if s.get("approval"):
            text = s["approval"]["title"]
        elif s.get("mic") == "listening" and s.get("partial"):
            text = f"“{s['partial']}”"
        elif s["state"] in ("COMPLETED", "SPEAKING", "WAITING_FOR_INPUT") and s.get("response"):
            text = s["response"]
        self.message.set_text(text)
        listening = s.get("mic") == "listening"
        self.wave.set_visible(listening)
        self.mic.set_from_icon_name("audio-input-microphone-symbolic" if listening else
                                    "microphone-sensitivity-muted-symbolic" if s.get("mic") == "muted"
                                    else "microphone-disabled-symbolic", Gtk.IconSize.MENU)
        approval = s.get("approval")
        self.approval.set_visible(bool(approval))
        if approval:
            self.approval_title.set_text(approval["title"])
            self.approval_detail.set_text(approval.get("detail") or "")
        for key, (box, value) in self.fields.items():
            value.set_text(s.get(key) or "")
            box.set_visible(bool(s.get(key)))
        self.timeline.set_text("\n".join(
            f"{GLib.DateTime.new_from_unix_local(int(item['time'])).format('%H:%M:%S')}  {item['message']}"
            for item in (s.get("timeline") or [])[-6:][::-1]))
        controls = s.get("controls") or {}
        self.pause_button.set_visible(bool(controls.get("pause")))
        self.resume_button.set_visible(bool(controls.get("resume")))
        online = s["state"] != "DISCONNECTED"
        for widget in (self.stop_button, self.mic_button, self.entry):
            widget.set_sensitive(online)
        self.place()

    def place(self):
        if self.layer:
            return  # the compositor centres a top-anchored layer surface below its panels
        display = Gdk.Display.get_default()
        seat = display.get_default_seat()
        pointer = seat.get_pointer() if seat else None
        monitor = None
        if pointer:
            _screen, x, y = pointer.get_position()
            monitor = display.get_monitor_at_point(x, y)
        monitor = monitor or display.get_primary_monitor() or display.get_monitor(0)
        if not monitor:
            return
        area = monitor.get_workarea()  # excludes the desktop's top panel
        width, _height = self.get_size()
        self.move(area.x + (area.width - width) // 2, area.y + 6)

    def draw_wave(self, widget, cr):
        width, height = widget.get_allocated_width(), widget.get_allocated_height()
        cr.set_source_rgba(0.13, 0.83, 0.93, 0.95)
        step = width / len(self.levels)
        for i, level in enumerate(self.levels):
            h = max(2, level * (height - 2))
            cr.rectangle(i * step + step * .22, (height - h) / 2, step * .56, h)
        cr.fill()

    def cleanup(self, *_):
        if self.subscription:
            self.bus.signal_unsubscribe(self.subscription)
            self.subscription = 0
        if self.watch:
            Gio.bus_unwatch_name(self.watch)
            self.watch = 0
        if self.connected:
            self.bus.call(BUS, PATH, IFACE, "Unsubscribe", None, None, Gio.DBusCallFlags.NO_AUTO_START,
                          1000, None, None)
        self.app.quit()

    def shortcut(self, action):
        if action == "stop":
            self.command("stop")
        elif action in ("voice", "mic", "show"):
            self.command(action)
        elif action == "panel":
            self.set_visible(True)
            self.toggle(True)
        elif action == "hide":
            self.set_visible(not self.get_visible())


def emergency_stop():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    bus.emit_signal(None, STOP_PATH, STOP_IFACE, "Stop", None)
    bus.flush_sync(None)


def main(argv=None):
    argv = sys.argv if argv is None else argv
    GLib.set_prgname("opensky-overlay")
    GLib.set_application_name("OpenSky activity")
    app = Gtk.Application(application_id="org.opensky.Overlay",
                          flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    window = None

    def command_line(application, line):
        nonlocal window
        args = line.get_arguments()[1:]
        action = args[0] if args else ""
        if action and action not in FORWARD:
            line.printerr_literal(f"Unknown command {action!r}. Use one of: {', '.join(sorted(FORWARD))}.\n")
            return 2
        if action == "stop":
            emergency_stop()
        if window is None:
            if action:
                return 0  # no overlay here: a shortcut must not open one
            window = Overlay(application)
        elif action:
            window.shortcut(action)
        return 0

    app.connect("command-line", command_line)
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(main())
