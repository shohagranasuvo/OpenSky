#!/usr/bin/python3 -I
"""The floating assistant for desktops without the GNOME Shell extension.

GTK 3 in its own process, like topbar.py. The same 56 px glass circle that grows into a capsule,
and the same panel, as overlay/gnome/*/orb.js. Placement, best first:
  * wlr layer-shell (KDE Plasma, Hyprland, Sway, labwc, ...): a true top overlay;
  * X11 (XFCE and others): an undecorated keep-above window that does not accept focus;
  * any other Wayland compositor: a small normal window. The compositor decides where it goes.
Only the glass takes the pointer. Without a compositing manager there is no transparency, so the
window itself is cut to the circle. These desktops offer no blur to GTK, so the glass is tinted.
It reads the same private events as the GNOME extension. OpenSky starts it and trusts only
this process id.

Only one copy runs. For desktop shortcuts, a second launch hands a command to it:
  overlay_window.py stop | voice | mic | show | panel | hide
"stop" also sends OpenSky's emergency stop, so it works even when no overlay is running.
"""
import json
import math
import os
import sys
import time

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, PangoCairo  # noqa: E402

try:
    gi.require_foreign("cairo", "Region")
except ImportError:
    sys.exit("The floating assistant needs one more package here: sudo apt install python3-gi-cairo")
try:
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import GtkLayerShell  # noqa: E402
except (ValueError, ImportError):
    GtkLayerShell = None

BUS, PATH, IFACE = "org.opensky.Voice", "/org/opensky/Activity", "org.opensky.Activity"
LABELS = {
    "IDLE": "Ready", "LISTENING": "Listening", "PROCESSING": "Thinking", "EXECUTING": "Working",
    "SPEAKING": "Answer", "WAITING_FOR_INPUT": "Your turn", "WAITING_FOR_APPROVAL": "Needs you",
    "PAUSED": "Paused", "COMPLETED": "Done", "ERROR": "Problem", "DISCONNECTED": "Offline",
}
FORWARD = {"stop", "voice", "mic", "show", "panel", "hide"}  # never approve: that needs a click
STOP_PATH, STOP_IFACE = "/org/local/UbuntuDesktopControl", "org.local.UbuntuDesktopControl"
QUIET = ("transcript.partial", "action.completed", "session.ready", "microphone.started", "microphone.stopped")

SIZE, PAD, TEXT_MAX, EDGE, BARS = 56, 18, 270, 10, 36
WIDE = SIZE + TEXT_MAX + 24
TAU = 2 * math.pi
ACCENT, SKY = (129 / 255, 140 / 255, 248 / 255), (56 / 255, 189 / 255, 248 / 255)
GREEN, RED, GRAY = (52 / 255, 211 / 255, 153 / 255), (248 / 255, 113 / 255, 113 / 255), (148 / 255, 163 / 255, 184 / 255)
DARK = {"glass": (28 / 255, 32 / 255, 42 / 255, .93), "ink": (.973, .98, .988), "ink2": GRAY,
        "card": "#1C202A", "text": "#F8FAFC", "text2": "#94A3B8", "fill": "rgba(148,163,184,0.12)",
        "fill2": "rgba(148,163,184,0.22)", "line": "rgba(148,163,184,0.22)", "accent": "#A5B4FC", "red": "#F87171",
        "segment": "rgba(129,140,248,0.26)"}
LIGHT = {"glass": (1, 1, 1, .95), "ink": (.063, .071, .094), "ink2": (84 / 255, 97 / 255, 122 / 255),
         "card": "#FAFBFE", "text": "#101218", "text2": "#54617A", "fill": "rgba(51,65,95,0.07)",
         "fill2": "rgba(51,65,95,0.13)", "line": "rgba(51,65,95,0.16)", "accent": "#4F46E5", "red": "#DC2626",
         "segment": "#FFFFFF"}
CSS = """
window.opensky {{ background-color: transparent; }}
.os-panel {{ background-color: {card}; border-radius: 18px; border: 1px solid {line}; padding: 14px; }}
.os-panel label {{ color: {text}; font-size: 13.5px; }}
.os-panel label.name {{ font-size: 15px; font-weight: bold; }}
.os-panel label.quiet {{ color: {text2}; font-size: 12.5px; }}
.os-card {{ background-color: {fill}; border-radius: 14px; padding: 12px; }}
.os-ask {{ background-color: {fill}; border: 1px solid {line}; border-radius: 14px; padding: 4px; }}
.os-ask entry {{ background: none; border: none; box-shadow: none; color: {text}; caret-color: #818CF8; min-height: 32px; }}
.os-panel button {{ background: {fill2}; color: {text}; border: 1px solid transparent; border-radius: 10px;
                    box-shadow: none; text-shadow: none; -gtk-icon-shadow: none; padding: 5px 10px; }}
.os-panel button:hover {{ border-color: #818CF8; }}
.os-panel button label {{ font-weight: bold; }}
.os-panel button.icon {{ background: none; color: {text2}; padding: 6px; }}
.os-panel button.icon:hover {{ background: {fill2}; color: {text}; border-color: transparent; }}
.os-panel button.primary, .os-panel button.primary:hover {{ background: #818CF8; color: #101218; }}
.os-panel button.primary label {{ color: #101218; }}
.os-panel button.live {{ background: #38BDF8; color: #101218; }}
.os-panel button.stop {{ color: {red}; }}
.os-segments {{ background-color: {fill}; border-radius: 11px; padding: 3px; }}
.os-segments button {{ background: none; }}
.os-segments button.checked {{ background: {segment}; }}
"""


def clamp(value, low, high):
    return max(low, min(high, value))


def mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def animated():
    return Gtk.Settings.get_default().get_property("gtk-enable-animations")


def prefers_dark(bus):
    """The desktop's own light or dark preference (works on KDE, GNOME, XFCE and others)."""
    try:
        reply = bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                              "org.freedesktop.portal.Settings", "Read",
                              GLib.Variant("(ss)", ("org.freedesktop.appearance", "color-scheme")),
                              None, Gio.DBusCallFlags.NONE, 1500, None).unpack()[0]
    except GLib.Error:
        reply = 0
    if reply in (1, 2):
        return reply == 1
    settings = Gtk.Settings.get_default()       # no preference: XFCE and others only name a dark theme
    return settings.get_property("gtk-application-prefer-dark-theme") \
        or "dark" in (settings.get_property("gtk-theme-name") or "").lower()


def place_file():
    return os.path.join(GLib.get_user_config_dir(), "opensky", "assistant.json")


def surface(window, layer, keyboard=False):
    """The window setup both parts share: no frame, no taskbar entry, above everything."""
    window.get_style_context().add_class("opensky")
    screen = window.get_screen()
    visual = screen.get_rgba_visual()
    if visual and screen.is_composited():
        window.set_visual(visual)
    window.set_app_paintable(True)
    window.set_decorated(False)
    window.set_resizable(False)
    window.set_skip_taskbar_hint(True)
    window.set_skip_pager_hint(True)
    if layer:
        GtkLayerShell.init_for_window(window)
        GtkLayerShell.set_namespace(window, "opensky-activity")
        GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.LEFT):
            GtkLayerShell.set_anchor(window, edge, True)
        GtkLayerShell.set_exclusive_zone(window, -1)
        GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.NONE)
    else:
        window.set_keep_above(True)
        window.set_accept_focus(keyboard)
        window.set_focus_on_map(False)
        window.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        window.stick()


class Orb(Gtk.Window):
    """The circle and capsule. The window is a fixed transparent canvas; the glass moves in it."""

    def __init__(self, owner):
        super().__init__(title="OpenSky")
        self.owner, self.layer = owner, owner.layer
        surface(self, self.layer)
        self.set_default_size(WIDE + 2 * PAD, SIZE + 2 * PAD)
        self.set_size_request(WIDE + 2 * PAD, SIZE + 2 * PAD)
        self.composited = self.get_screen().is_composited() or not isinstance(self.get_display(), Gdk.Display) \
            or "Wayland" in type(self.get_display()).__name__
        self.x = self.y = 0
        self.left = True
        self.width, self.goal, self.speed = float(SIZE), float(SIZE), 0.0
        self.swell = self.swell_goal = 0.0
        self.glow = self.glow_goal = 0.0
        self.text, self.text_alpha = ("", ""), 0.0
        self.mode, self.born = "idle", 0.0
        self.bars = [0.0] * (BARS // 2 + 1)
        self.goals = list(self.bars)
        self.loud = self.loud_goal = 0.0
        self.progress = self.progress_goal = 0.0
        self.tick = self.last = 0
        self.timers = {}
        self.drag = None
        logo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "opensky.svg")
        self.logo = GdkPixbuf.Pixbuf.new_from_file_at_size(logo, 90, 90)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.BUTTON1_MOTION_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("draw", self.draw)
        self.connect("button-press-event", self.press)
        self.connect("motion-notify-event", self.motion)
        self.connect("button-release-event", self.release)
        self.connect("enter-notify-event", lambda *_: self.hover(True))
        self.connect("leave-notify-event", lambda _w, e: e.detail != Gdk.NotifyType.INFERIOR and self.hover(False))
        self.connect("realize", lambda *_: self.reshape())
        accessible = self.get_accessible()
        accessible.set_name("OpenSky")

    # ---- place ----
    def monitor(self):
        display = Gdk.Display.get_default()
        return display.get_monitor_at_point(int(self.x + SIZE / 2), int(self.y + SIZE / 2)) or display.get_monitor(0)

    def restore(self):
        try:
            with open(place_file()) as file:
                index, fx, fy = json.load(file)
        except (OSError, ValueError, TypeError):
            index, fx, fy = -1, 1.0, .72
        display = Gdk.Display.get_default()
        monitor = (display.get_monitor(index) if 0 <= index < display.get_n_monitors() else None) \
            or display.get_primary_monitor() or display.get_monitor(0)
        area = monitor.get_geometry()
        self.go(area.x + EDGE + clamp(fx, 0, 1) * (area.width - SIZE - 2 * EDGE),
                area.y + EDGE + clamp(fy, 0, 1) * (area.height - SIZE - 2 * EDGE), area)

    def remember(self):
        display, monitor = Gdk.Display.get_default(), self.monitor()
        area = monitor.get_geometry()
        index = next((i for i in range(display.get_n_monitors()) if display.get_monitor(i) == monitor), -1)
        share = lambda v, low, free: clamp((v - low - EDGE) / max(1, free), 0, 1)
        os.makedirs(os.path.dirname(place_file()), exist_ok=True)
        with open(place_file(), "w") as file:
            json.dump([index, share(self.x, area.x, area.width - SIZE - 2 * EDGE),
                       share(self.y, area.y, area.height - SIZE - 2 * EDGE)], file)

    def go(self, x, y, area=None):
        """Put the circle's top left corner here, inside its monitor."""
        self.x, self.y = x, y
        area = area or self.monitor().get_geometry()
        self.x = clamp(x, area.x + EDGE, area.x + area.width - SIZE - EDGE)
        self.y = clamp(y, area.y + EDGE, area.y + area.height - SIZE - EDGE)
        self.left = self.x + SIZE / 2 > area.x + area.width / 2
        left = round(self.x - PAD - (WIDE - SIZE if self.left else 0))
        top = round(self.y - PAD)
        if self.layer:
            GtkLayerShell.set_monitor(self, self.monitor())
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, left - area.x)
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, top - area.y)
        else:
            self.move(left, top)
        self.reshape()

    def glass(self):
        """x, y, width, height of the glass inside the canvas."""
        w, more = self.width, self.swell
        x = PAD + (WIDE - w if self.left else 0)
        return x - more, PAD - more, w + 2 * more, SIZE + 2 * more

    def reshape(self):
        """Clicks belong to the glass only; everything around it belongs to the app below."""
        if not self.get_window():
            return
        x, y, w, h = self.glass()
        r, region = h / 2, cairo.Region()
        for row in range(int(h)):
            d = abs(row + .5 - r)
            inset = r - math.sqrt(max(0, r * r - d * d))
            region.union(cairo.RectangleInt(round(x + inset), round(y) + row, max(1, round(w - 2 * inset)), 1))
        self.input_shape_combine_region(region)
        if not self.composited:
            self.shape_combine_region(region)

    # ---- coming, going, talking ----
    def after(self, name, ms, callback):
        self.clear(name)

        def fire():
            self.timers.pop(name, None)
            callback()
            return False
        self.timers[name] = GLib.timeout_add(ms, fire)

    def clear(self, name):
        if timer := self.timers.pop(name, 0):
            GLib.source_remove(timer)

    def appear(self):
        if self.get_visible():
            return
        self.restore()
        self.swell = -9.0 if animated() else 0.0
        self.show_all()
        self.restore()                          # some window managers place a window as it maps
        self.run()

    def hide_now(self):
        for name in list(self.timers):
            self.clear(name)
        self.width = self.goal = float(SIZE)
        self.text_alpha = self.swell = self.swell_goal = self.glow = self.glow_goal = 0.0
        self.mode, self.drag = "idle", None
        self.hide()

    def say(self, title, line, ms):
        if self.owner.panel.get_visible() or not title or (self.drag and self.drag["moved"]):
            return
        self.text = (title, " ".join(str(line or "").split()))
        widths = [self.layout(words, size)[0].get_pixel_size()[0] for words, size in zip(self.text, (12, 13.5))]
        self.goal = float(SIZE + min(TEXT_MAX, max(widths)) + 24)
        self.clear("collapse")
        if ms:
            self.after("collapse", ms, self.settle)
        self.run()

    def collapse(self):
        self.clear("collapse")
        self.goal = float(SIZE)
        self.run()

    def settle(self):
        s = self.owner.state
        if (s.get("partial") and s.get("mic") == "listening") or (self.swell_goal > 0 and s["state"] != "IDLE"):
            self.after("collapse", 900, self.settle)
        else:
            self.collapse()

    def set_mode(self, mode):
        if mode == self.mode:
            return
        self.mode, self.born = mode, time.monotonic()
        self.bars = [0.0] * len(self.bars)
        self.goals = list(self.bars)
        self.loud = self.loud_goal = 0.0
        if mode != "work":
            self.progress = 0.0
        self.get_accessible().set_name("OpenSky: " + (LABELS.get(self.owner.state["state"], "Ready")))
        self.run()

    def push(self, level):
        self.loud_goal = math.sqrt(clamp(level, 0, 1))
        self.goals = [self.loud_goal, *self.goals[:-1]]
        self.run()

    # ---- animation: ticks only while something moves ----
    def run(self):
        self.queue_draw()
        if not self.tick and self.get_visible():
            self.last = 0
            self.tick = self.add_tick_callback(self.frame)

    def frame(self, _widget, clock):
        now = clock.get_frame_time()
        ms = min(64, (now - self.last) / 1000) if self.last else 16
        self.last = now
        still = not animated()

        def near(value, goal, tau):
            value = goal if still else value + (goal - value) * (1 - math.exp(-ms / tau))
            return goal if abs(goal - value) < .004 else value
        if still:
            self.width, self.speed = self.goal, 0.0
        left = ms / 1000
        while left > 0:
            dt = min(left, .004)
            self.speed += (340 * (self.goal - self.width) - 31 * self.speed) * dt
            self.width = max(SIZE, self.width + self.speed * dt)
            left -= dt
        if abs(self.goal - self.width) < .4 and abs(self.speed) < 6:
            self.width, self.speed = self.goal, 0.0
        self.swell = near(self.swell, self.swell_goal, 55)
        self.glow = near(self.glow, self.glow_goal, 70)
        text_goal = 1.0 if self.goal > SIZE else 0.0
        self.text_alpha = near(self.text_alpha, text_goal, 60)
        self.bars = [near(v, g, 45 if v < g else 110) for v, g in zip(self.bars, self.goals)]
        self.loud = near(self.loud, self.loud_goal, 50 if self.loud < self.loud_goal else 130)
        self.progress = near(self.progress, self.progress_goal, 260)
        self.reshape()
        self.queue_draw()
        moving = (self.width != self.goal or self.speed or self.swell != self.swell_goal or self.glow != self.glow_goal
                  or self.text_alpha != text_goal or time.monotonic() - self.born < .45
                  or (self.mode in ("think", "work") and not still) or (self.mode == "wave" and self.bars != self.goals)
                  or (self.mode == "speak" and self.loud != self.loud_goal)
                  or (self.mode == "work" and self.progress != self.progress_goal))
        if not moving:
            self.tick = 0
            return False
        return True

    # ---- pointer ----
    def hover(self, on):
        self.swell_goal, self.glow_goal = (1.5, 1.0) if on else (0.0, 0.0)
        self.clear("peek")
        if on and self.owner.state["state"] != "IDLE":
            self.after("peek", 320, lambda: self.say(*self.owner.describe(), 1200))
        self.run()

    def press(self, _widget, event):
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return True
        if event.button == 1:
            self.drag = {"x": event.x, "y": event.y, "rx": event.x_root, "ry": event.y_root,
                         "ox": self.x, "oy": self.y, "moved": False}
            self.swell_goal = -1.5
            self.run()
        elif event.button == 3:
            self.owner.toggle()
        return True

    def motion(self, _widget, event):
        d = self.drag
        if not d:
            return False
        dx, dy = (event.x - d["x"], event.y - d["y"]) if self.layer else (event.x_root - d["rx"], event.y_root - d["ry"])
        if not d["moved"]:
            if math.hypot(dx, dy) < 7:
                return True
            d["moved"] = True
            self.owner.panel.shut()
            self.width = self.goal = float(SIZE)
            self.swell_goal = 1.5
            if not self.layer and "Wayland" in type(self.get_display()).__name__:
                self.drag = None                # here only the compositor may move a window
                self.begin_move_drag(1, int(event.x_root), int(event.y_root), event.time)
                return True
        if self.layer:                          # coordinates move along with the surface
            was = self.left
            self.go(self.x + dx, self.y + dy)
            if self.left != was:
                d["x"] += (WIDE - SIZE) * (1 if self.left else -1)
        else:
            self.go(d["ox"] + dx, d["oy"] + dy)
        self.run()
        return True

    def release(self, _widget, event):
        d, self.drag = self.drag, None
        if not d or event.button != 1:
            return True
        self.swell_goal = 1.5 if self.glow_goal else 0.0
        self.run()
        if d["moved"]:
            self.remember()
        else:
            self.owner.toggle()
        return True

    # ---- drawing ----
    def layout(self, words, size, width=-1):
        layout = self.create_pango_layout(words)
        font = self.get_pango_context().get_font_description().copy()
        font.set_absolute_size(size * Pango.SCALE)
        font.set_weight(Pango.Weight.MEDIUM if size < 13 else Pango.Weight.SEMIBOLD)
        layout.set_font_description(font)
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        layout.set_single_paragraph_mode(True)
        layout.set_width(int(width * Pango.SCALE) if width > 0 else -1)
        return layout, layout.get_pixel_size()[1]

    @staticmethod
    def pill(cr, x, y, w, h):
        r = h / 2
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, math.pi / 2)
        cr.arc(x + r, y + r, r, math.pi / 2, 1.5 * math.pi)
        cr.close_path()

    def draw(self, _widget, cr):
        look = self.owner.look
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        x, y, w, h = self.glass()
        if self.composited:
            for i in range(9, 0, -1):           # a soft shadow, and the hover glow around it
                cr.set_source_rgba(.02, .03, .07, .020 if look is DARK else .012)
                self.pill(cr, x - i, y - i + 3, w + 2 * i, h + 2 * i)
                cr.fill()
                if self.glow:
                    cr.set_source_rgba(*ACCENT, .035 * self.glow)
                    self.pill(cr, x - i * 1.3, y - i * 1.3, w + 2.6 * i, h + 2.6 * i)
                    cr.fill()
            cr.set_operator(cairo.OPERATOR_SOURCE)
        self.pill(cr, x, y, w, h)
        cr.set_source_rgba(*look["glass"][:3], look["glass"][3] if self.composited else 1)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_OVER)
        rim = cairo.LinearGradient(x, y, x + w, y + h)
        rim.add_color_stop_rgba(0, 1, 1, 1, .34 if look is DARK else .95)
        rim.add_color_stop_rgba(.45, *ACCENT, .30)
        rim.add_color_stop_rgba(1, *SKY, .55)
        self.pill(cr, x + .6, y + .6, w - 1.2, h - 1.2)
        cr.set_source(rim)
        cr.set_line_width(1.2)
        cr.stroke()
        if self.width > SIZE + 1 and self.text_alpha:
            self.words(cr, look)
        cr.translate(PAD + (WIDE - SIZE if self.left else 0) + SIZE / 2, PAD + SIZE / 2)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        grown = min(1, (time.monotonic() - self.born) / .42) if animated() else 1
        self.face(cr, look, 1 - (1 - grown) ** 3)

    def words(self, cr, look):
        inner = self.goal - SIZE - 24 if self.goal > SIZE else self.width - SIZE - 24
        if inner < 8:
            return
        x, y, w, h = self.glass()
        cr.save()
        self.pill(cr, x, y, w, h)
        cr.clip()
        at = PAD + (WIDE - SIZE - inner - 4 if self.left else SIZE + 4)
        (title, high), (line, low) = self.layout(self.text[0], 12, inner), self.layout(self.text[1], 13.5, inner)
        top = PAD + (SIZE - high - (low if self.text[1] else 0)) / 2
        cr.set_source_rgba(*look["ink2"], self.text_alpha)
        cr.move_to(at, top)
        PangoCairo.show_layout(cr, title)
        if self.text[1]:
            cr.set_source_rgba(*look["ink"], self.text_alpha)
            cr.move_to(at, top + high)
            PangoCairo.show_layout(cr, line)
        cr.restore()

    def mark(self, cr, size):
        cr.save()
        cr.scale(size / 90, size / 90)
        Gdk.cairo_set_source_pixbuf(cr, self.logo, -45, -45)
        cr.paint()
        cr.restore()

    @staticmethod
    def ring(cr, r, color, alpha, width=2.0, start=0.0, end=TAU):
        cr.new_sub_path()
        cr.arc(0, 0, r, start, end)
        cr.set_source_rgba(*color, alpha)
        cr.set_line_width(width)
        cr.stroke()

    def comet(self, cr, alpha):
        cr.save()
        if animated():
            cr.rotate(time.monotonic() / 1.15 % 1 * TAU)
        pieces, sweep = 48, 1.62 * math.pi
        cr.set_line_cap(cairo.LINE_CAP_BUTT)
        for i in range(pieces):
            k = i / pieces
            self.ring(cr, 24, mix(ACCENT, SKY, k), k * k * alpha, 2.5, k * sweep, (k + 1 / pieces) * sweep + .01)
        cr.restore()

    def face(self, cr, look, t):
        mode = self.mode
        if mode == "wave":
            loud = min(1, max(self.bars) * 2)
            colour = cairo.LinearGradient(0, -25, 0, 25)
            colour.add_color_stop_rgba(0, *ACCENT, .5 + .5 * loud)
            colour.add_color_stop_rgba(1, *SKY, .5 + .5 * loud)
            cr.set_source(colour)
            cr.set_line_width(2)
            for i in range(BARS):
                angle, outer = -math.pi / 2 + i * TAU / BARS, 17.5 + 8 * self.bars[min(i, BARS - i)]
                cr.move_to(math.cos(angle) * 16.5, math.sin(angle) * 16.5)
                cr.line_to(math.cos(angle) * outer, math.sin(angle) * outer)
            cr.stroke()
            self.mark(cr, 30 - 11 * t)
        elif mode == "think":
            self.comet(cr, t)
            self.mark(cr, 30 - 5 * t)
        elif mode == "work":
            self.ring(cr, 24, GRAY, .26, 2.5)
            self.comet(cr, .45 * t)
            end = self.progress * TAU
            for i in range(40 if end > .02 else 0):
                a = -math.pi / 2 + end * i / 40
                self.ring(cr, 24, mix(ACCENT, SKY, i / 40), 1, 2.5, a, a + end / 40 + .01)
            self.mark(cr, 30 - 5 * t)
        elif mode == "speak":
            self.ring(cr, 15 + 9 * self.loud, SKY, .16 + .3 * self.loud)
            r = (9.5 + 6.5 * self.loud) * max(.1, t)
            fill = cairo.LinearGradient(-r, -r, r, r)
            fill.add_color_stop_rgb(0, *ACCENT)
            fill.add_color_stop_rgb(1, *SKY)
            cr.arc(0, 0, r, 0, TAU)
            cr.set_source(fill)
            cr.fill()
        elif mode == "done":
            self.ring(cr, 24, GREEN, 1, 2.5, -math.pi / 2, -math.pi / 2 + TAU * min(1, t * 1.25) + .001)
            cr.set_line_width(3.2)
            k = clamp((t - .35) / .65, 0, 1)
            if k:
                one, two = min(1, k / .4), clamp((k - .4) / .6, 0, 1)
                cr.move_to(-8.5, .5)
                cr.line_to(-8.5 + 6 * one, .5 + 6 * one)
                if two:
                    cr.line_to(-2.5 + 11.5 * two, 6.5 - 12.5 * two)
                cr.stroke()
        elif mode == "error":
            self.ring(cr, 24, RED, .85 * t)
            cr.set_source_rgba(*RED, t)
            cr.set_line_width(3.2)
            cr.move_to(0, -8.5)
            cr.line_to(0, 1.5)
            cr.stroke()
            cr.arc(0, 7.5, 2, 0, TAU)
            cr.fill()
        elif mode == "pause":
            self.ring(cr, 24, GRAY, .5 * t)
            cr.set_source_rgba(*GRAY, t)
            cr.set_line_width(4)
            for x in (-5, 5):
                cr.move_to(x, -6.5)
                cr.line_to(x, 6.5)
            cr.stroke()
        elif mode == "wait":
            self.ring(cr, 24, ACCENT, .9 * t)
            cr.set_source_rgba(*ACCENT, t)
            for x in (-8, 0, 8):
                cr.new_sub_path()
                cr.arc(x, 0, 2.4, 0, TAU)
                cr.fill()
        elif mode == "mute":
            cr.set_source_rgba(*(GRAY if look is DARK else look["ink2"]), t)
            cr.set_line_width(2.2)
            cr.new_sub_path()
            cr.arc(0, -6.5, 3.9, math.pi, 0)
            cr.arc(0, -.5, 3.9, 0, math.pi)
            cr.close_path()
            cr.stroke()
            cr.arc(0, -.5, 8, .12 * math.pi, .88 * math.pi)
            cr.move_to(0, 7.5)
            cr.line_to(0, 11)
            cr.move_to(-9, -10)
            cr.line_to(9, 9.5)
            cr.stroke()
        else:
            self.mark(cr, 30)


class Panel(Gtk.Window):
    """The controls next to the circle. It takes the keyboard only while you type in it."""

    def __init__(self, owner):
        super().__init__(title="OpenSky controls")
        self.owner, self.layer = owner, owner.layer
        surface(self, self.layer)
        self.left = True
        vertical = Gtk.Orientation.VERTICAL
        box = self.box = Gtk.Box(orientation=vertical, spacing=12)
        box.get_style_context().add_class("os-panel")
        box.set_size_request(344, -1)
        self.add(box)

        self.status = self.words("Ready", "quiet")
        header = Gtk.Box(spacing=6)
        header.pack_start(self.words("OpenSky", "name"), True, True, 0)
        header.pack_start(self.status, False, False, 0)
        header.pack_start(self.icon("window-close-symbolic", "Close this panel", self.shut), False, False, 0)
        box.pack_start(header, False, False, 0)

        self.approval = Gtk.Box(orientation=vertical, spacing=8)
        self.approval.get_style_context().add_class("os-card")
        self.approval_title, self.approval_detail = self.words("", "name"), self.words("", "quiet")
        row = Gtk.Box(spacing=8, homogeneous=True)
        self.choices = {}
        for label, action, style in (("Yes", "approve", "primary"), ("No", "reject", ""), ("Cancel", "cancel", "")):
            self.choices[action] = self.button(label, lambda a=action: owner.answer(a), style)
            row.pack_start(self.choices[action], True, True, 0)
        for widget in (self.approval_title, self.approval_detail, row):
            self.approval.pack_start(widget, False, False, 0)
        box.pack_start(self.approval, False, False, 0)

        ask = Gtk.Box(spacing=4)
        ask.get_style_context().add_class("os-ask")
        self.mic = self.icon("audio-input-microphone-symbolic", "Talk", lambda: owner.command("voice"))
        self.entry = Gtk.Entry(placeholder_text="Ask OpenSky to do something…")
        self.entry.get_accessible().set_name("Instruction for OpenSky")
        self.entry.connect("activate", lambda *_: owner.send())
        self.entry.connect("button-press-event", lambda *_: self.keyboard(True) or False)
        self.entry.connect("key-press-event", lambda _w, e: e.keyval == Gdk.KEY_Escape and (self.shut() or True))
        ask.pack_start(self.mic, False, False, 0)
        ask.pack_start(self.entry, True, True, 0)
        ask.pack_start(self.icon("go-up-symbolic", "Send", owner.send, "primary"), False, False, 0)
        box.pack_start(ask, False, False, 0)

        self.modes = {}
        modes = Gtk.Box(spacing=3, homogeneous=True)
        modes.get_style_context().add_class("os-segments")
        for mode, label in (("drive", "Drive"), ("guide", "Guide")):
            self.modes[mode] = self.button(label, lambda m=mode: owner.command("mode", m))
            modes.pack_start(self.modes[mode], True, True, 0)
        box.pack_start(modes, False, False, 0)

        self.fields = {}
        for key, title in (("task", "Task"), ("message", "Now"), ("response", "Answer")):
            field = Gtk.Box(orientation=vertical, spacing=2)
            value = self.words("")
            field.pack_start(self.words(title, "quiet"), False, False, 0)
            field.pack_start(value, False, False, 0)
            box.pack_start(field, False, False, 0)
            self.fields[key] = (field, value)

        controls = Gtk.Box(spacing=2)
        self.pause = self.icon("media-playback-pause-symbolic", "Pause task", lambda: owner.command("pause"))
        self.resume = self.icon("media-playback-start-symbolic", "Resume task", lambda: owner.command("resume"))
        self.stop = self.icon("media-playback-stop-symbolic", "Stop now", lambda: owner.command("stop"), "stop")
        self.hint = self.words("", "quiet")
        self.hint.set_line_wrap(False)
        self.hint.set_ellipsize(Pango.EllipsizeMode.END)
        for widget in (self.pause, self.resume, self.stop):
            controls.pack_start(widget, False, False, 0)
        controls.pack_start(self.hint, True, True, 6)
        for name, tip, action in (("view-restore-symbolic", "Open OpenSky", "show"),
                                  ("system-shutdown-symbolic", "Quit OpenSky", "quit")):
            controls.pack_start(self.icon(name, tip, lambda a=action: (owner.command(a), self.shut())), False, False, 0)
        box.pack_start(controls, False, False, 0)
        box.show_all()

    @staticmethod
    def words(value, style=None):
        label = Gtk.Label(label=value, xalign=0, wrap=True, max_width_chars=40)
        if style:
            label.get_style_context().add_class(style)
        return label

    @staticmethod
    def button(label, callback, style=""):
        button = Gtk.Button(label=label)
        if style:
            button.get_style_context().add_class(style)
        button.connect("clicked", lambda *_: callback())
        return button

    @staticmethod
    def icon(name, tip, callback, style=""):
        button = Gtk.Button(tooltip_text=tip)
        button.add(Gtk.Image.new_from_icon_name(name, Gtk.IconSize.MENU))
        button.get_accessible().set_name(tip)
        for item in ("icon", style):
            if item:
                button.get_style_context().add_class(item)
        button.connect("clicked", lambda *_: callback())
        return button

    def keyboard(self, on):
        if self.layer:
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.ON_DEMAND if on else
                                            GtkLayerShell.KeyboardMode.NONE)
        else:
            self.set_accept_focus(on)
            if on:
                self.present()
        if on:
            self.entry.grab_focus()

    def open(self):
        self.render()
        self.owner.orb.collapse()
        self.show()
        self.place()

    def shut(self):
        self.owner.auto = False
        self.keyboard(False)
        self.hide()

    def place(self):
        self.resize(1, 1)
        orb = self.owner.orb
        width, height = self.get_preferred_width()[1], self.get_preferred_height()[1]
        area, work = orb.monitor().get_geometry(), orb.monitor().get_workarea()
        x = orb.x - 12 - width if orb.left else orb.x + SIZE + 12
        y = clamp(orb.y + SIZE / 2 - height / 2, work.y + 8, max(work.y + 8, work.y + work.height - height - 8))
        if self.layer:
            GtkLayerShell.set_monitor(self, orb.monitor())
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, round(x - area.x))
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, round(y - area.y))
        else:
            self.move(round(x), round(y))

    def render(self):
        s, controls = self.owner.state, self.owner.state.get("controls") or {}
        busy, listening = s["state"] in ("PROCESSING", "EXECUTING"), s.get("mic") == "listening"
        self.status.set_text("Listening" if listening and s["state"] == "IDLE" else LABELS.get(s["state"], ""))
        approval = s.get("approval")
        self.approval.set_visible(bool(approval))
        if approval:
            self.approval_title.set_text(approval["title"])
            self.approval_detail.set_text(approval.get("detail") or "")
            for name, button in self.choices.items():
                button.set_visible(name in (approval.get("options") or self.choices))
        for key, (box, value) in self.fields.items():
            value.set_text((s.get(key) or "")[:420])
            box.set_visible(bool(s.get(key)) and (key != "message" or busy or s["state"] in ("PAUSED", "ERROR")))
        self.pause.set_visible(bool(controls.get("pause")))
        self.resume.set_visible(bool(controls.get("resume")))
        self.stop.set_visible(busy or listening or bool(controls.get("stop") or controls.get("resume")))
        for name, button in self.modes.items():
            style = button.get_style_context()
            (style.add_class if name == s.get("mode", "drive") else style.remove_class)("checked")
        style = self.mic.get_style_context()
        (style.add_class if listening else style.remove_class)("live")
        if self.get_visible():
            self.place()


class Overlay:
    def __init__(self, app):
        self.app = app
        self.state = {"state": "DISCONNECTED", "message": "", "timeline": [], "controls": {}, "mic": "off",
                      "approval": None, "response": "", "task": "", "partial": "", "instruction": "", "mode": "drive"}
        self.session, self.sequence, self.connected = "", 0, False
        self.auto = self.speaking = self.working = self.celebrate = self.hidden = False
        self.steps = 0
        self.subscription = self.watch = 0
        self.layer = bool(GtkLayerShell and GtkLayerShell.is_supported())
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.look = DARK
        self.panel = Panel(self)
        self.orb = Orb(self)
        for window in (self.orb, self.panel):
            app.add_window(window)
            window.connect("delete-event", lambda *_: True)
        self.theme()
        self.theming = self.bus.signal_subscribe(
            "org.freedesktop.portal.Desktop", "org.freedesktop.portal.Settings", "SettingChanged",
            "/org/freedesktop/portal/desktop", "org.freedesktop.appearance", Gio.DBusSignalFlags.NONE,
            lambda *_: self.theme(), None)
        self.subscription = self.bus.signal_subscribe(BUS, IFACE, "Event", PATH, None, Gio.DBusSignalFlags.NONE,
                                                      self.on_event, None)
        self.watch = Gio.bus_watch_name_on_connection(self.bus, BUS, Gio.BusNameWatcherFlags.NONE,
                                                      lambda *_: self.subscribe(), lambda *_: self.vanished())

    def theme(self):
        self.look = DARK if prefers_dark(self.bus) else LIGHT
        self.provider.load_from_data(CSS.format(**self.look).encode())
        self.orb.queue_draw()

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
        """OpenSky quit or crashed: off the screen at once. A quick restart finds this process."""
        self.connected, self.session, self.sequence = False, "", 0
        self.orb.hide_now()
        self.panel.hide()
        GLib.timeout_add_seconds(5, self.leave_if_gone)

    def leave_if_gone(self):
        if not self.connected:
            self.leave()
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
        if event["type"] == "session.closing":
            self.vanished()
        else:
            self.apply(event)

    def command(self, action, argument=""):
        def done(reply, error):
            ok, message = reply.unpack() if reply else (False, "OpenSky did not respond.")
            if message or not ok:
                self.panel.hint.set_text(message or "Not available right now.")
            if action == "instruct" and ok:
                self.panel.entry.set_text("")
                self.panel.shut()
        self.call("Command", GLib.Variant("(ss)", (action, argument)), "(bs)", done)

    def answer(self, action):
        approval = self.state.get("approval")
        if approval:
            self.command(action, approval["id"])

    def send(self):
        text = self.panel.entry.get_text().strip()
        if text:
            self.command("instruct", text)

    # ---- state -----------------------------------------------------------------------
    def describe(self):
        s = self.state
        if s.get("approval"):
            return LABELS[s["state"]], s["approval"]["title"]
        if s.get("mic") == "listening" and s.get("partial"):
            return "Listening", s["partial"]
        if s["state"] in ("COMPLETED", "SPEAKING", "WAITING_FOR_INPUT") and s.get("response"):
            return LABELS[s["state"]], s["response"]
        return LABELS.get(s["state"], ""), s.get("message") or ""

    def apply(self, event):
        s, kind, was = self.state, event["type"], self.state["state"]
        if kind == "microphone.level":
            if s.get("mic") == "listening":
                self.orb.push(float(event.get("level", 0)))
            return
        if kind == "speech.level":
            changed, self.speaking = self.speaking != event["speaking"], event["speaking"]
            if changed:
                self.draw()
            if self.speaking:
                self.orb.push(float(event.get("level", 0)))
            return
        if kind.startswith("companion.") or kind == "window.raise":
            return
        if kind == "snapshot":
            s.update(event)
            self.speaking = bool(event.get("speaking"))
            self.hidden = False
        else:
            for key in ("state", "controls", "mic", "task", "instruction", "response", "partial", "approval", "mode"):
                if key in event:
                    s[key] = event[key]
            if event.get("message"):
                s["message"] = event["message"]
        if kind in ("snapshot", "task.started"):
            self.steps, self.working = 0, False
        self.steps += kind == "action.completed"
        now = s["state"]
        self.working = now == "EXECUTING" or (now == "PROCESSING" and self.working)
        self.orb.progress_goal = 1 - .86 ** (self.steps + (.6 if self.working else 0))
        if now == "COMPLETED" and was != now:
            self.celebrate = True

            def over():
                self.celebrate = False
                self.draw()
            self.orb.after("done", 2400, over)
        elif now != "COMPLETED":
            self.celebrate = False
        self.draw()
        if not self.hidden:
            self.orb.appear()
        self.talk(kind, now, was)
        needs = bool(s.get("approval"))
        if needs and not self.panel.get_visible():
            self.auto = True
            self.panel.open()
        elif not needs and self.auto:
            self.panel.shut()
        elif self.panel.get_visible():
            self.panel.render()

    def talk(self, kind, now, was):
        """When the circle opens into a capsule, and for how long. The same rules as orb.js."""
        s, orb = self.state, self.orb
        title, line = self.describe()
        if s.get("approval") or now in ("WAITING_FOR_INPUT", "WAITING_FOR_APPROVAL"):
            orb.say(title, line, 0)
        elif s.get("mic") == "listening" and s.get("partial"):
            orb.say(title, line, 1800)
        elif kind == "snapshot":
            orb.collapse()
        elif now != was and now in ("COMPLETED", "SPEAKING", "ERROR", "PAUSED"):
            orb.say(title, line, clamp(2200 + 45 * len(line), 3200, 8000))
        elif kind == "task.started":
            orb.say(title, s.get("task") or line, 2600)
        elif now == "EXECUTING" and was != now and not self.steps:
            orb.say(title, line, 2600)
        elif orb.goal > SIZE:
            orb.say(title, line, 1600) if now != "IDLE" else orb.collapse()

    def draw(self):
        s, now = self.state, self.state["state"]
        busy = now in ("PROCESSING", "EXECUTING")
        self.orb.set_mode(
            "speak" if self.speaking else "error" if now == "ERROR" else "pause" if now == "PAUSED" else
            "wait" if s.get("approval") or now in ("WAITING_FOR_INPUT", "WAITING_FOR_APPROVAL") else
            "done" if self.celebrate else "work" if self.working else "think" if busy else
            "wave" if s.get("mic") == "listening" else "mute" if s.get("mic") == "muted" else "idle")

    def toggle(self):
        self.auto = False
        self.panel.shut() if self.panel.get_visible() else self.panel.open()

    def leave(self):
        if self.subscription:
            self.bus.signal_unsubscribe(self.subscription)
            self.bus.signal_unsubscribe(self.theming)
            self.subscription = 0
        if self.watch:
            Gio.bus_unwatch_name(self.watch)
            self.watch = 0
        self.app.quit()

    def shortcut(self, action):
        if not self.connected:
            return
        if action in ("stop", "voice", "mic", "show"):
            self.command(action)
        elif action == "panel":
            self.hidden = False
            self.orb.appear()
            self.toggle()
            if self.panel.get_visible():
                self.panel.keyboard(True)
        elif action == "hide":
            self.hidden = not self.hidden
            if self.hidden:
                self.panel.shut()
                self.orb.hide_now()
            else:
                self.orb.appear()


def emergency_stop():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    bus.emit_signal(None, STOP_PATH, STOP_IFACE, "Stop", None)
    bus.flush_sync(None)


def main(argv=None):
    argv = sys.argv if argv is None else argv
    GLib.set_prgname("opensky-overlay")
    GLib.set_application_name("OpenSky assistant")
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
            application.hold()
        elif action:
            window.shortcut(action)
        return 0

    app.connect("command-line", command_line)
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(main())
