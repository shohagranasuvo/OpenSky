// OpenSky Live Activity: the floating assistant (orb.js), the pointer companion and Guide's ink.
// The circle is on screen exactly while OpenSky runs: it follows the app's name on the session bus.
// It shows only what the OpenSky app reports over its private D-Bus channel.
// Nothing here simulates progress: every state, message and waveform bar comes from an event.
import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {LABELS, Orb, Panel} from './orb.js';

const BUS = 'org.opensky.Voice';
const PATH = '/org/opensky/Activity';
const IFACE = 'org.opensky.Activity';
const STOP_IFACE = 'org.local.UbuntuDesktopControl';
const STOP_PATH = '/org/local/UbuntuDesktopControl';
// "<Super><Alt>space" -> [ok, key, modifier mask], without Gtk (not loaded in GNOME Shell).
export function parseAccelerator(accel) {
    const names = {super: Clutter.ModifierType.SUPER_MASK, alt: Clutter.ModifierType.MOD1_MASK,
        control: Clutter.ModifierType.CONTROL_MASK, ctrl: Clutter.ModifierType.CONTROL_MASK,
        primary: Clutter.ModifierType.CONTROL_MASK, shift: Clutter.ModifierType.SHIFT_MASK};
    let mods = 0;
    const key = String(accel).replace(/<([A-Za-z]+)>/g, (_m, name) => {
        mods |= names[name.toLowerCase()] || 0;
        return '';
    });
    return [Boolean(key), key, mods];
}

// ---- companion: Freefall's "Drop", ported ------------------------------------------
// A pointer that glides on an arc to where the next action lands, with a trail and a state
// pill. Design tokens, shape and flight math follow Freefall's Theme.swift, BuddyViews.swift
// and Flight.swift (MIT). It never takes input, and it fades soon after landing because the
// shared screen includes GNOME Shell: the planner must see the app, not the companion.
const DROP = {size: 28, pad: 6, tip: 3, pillGap: 37, trail: 12, trailStep: 0.022, maxTilt: 40,
    speed: 1.6, hold: 0.7, fade: 0.4};
const STATE_COLORS = {  // [hi, base, deep] in 0..1
    canopy: [[0.655, 0.702, 0.988], [0.506, 0.549, 0.973], [0.220, 0.741, 0.973]],
    hold: [[0.796, 0.835, 0.882], [0.580, 0.639, 0.722], [0.392, 0.455, 0.545]],
    cutaway: [[0.988, 0.647, 0.647], [0.973, 0.443, 0.443], [0.937, 0.267, 0.267]],
};
const DROP_STATE = {WAITING_FOR_APPROVAL: 'hold', PAUSED: 'hold', WAITING_FOR_INPUT: 'hold', ERROR: 'cutaway'};

function easeInOutCubic(u) {
    return u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
}

export function planFlight(s, t, now) {
    const dx = t.x - s.x, dy = t.y - s.y;
    const d = Math.max(0.001, Math.hypot(dx, dy));
    const mid = {x: (s.x + t.x) / 2, y: (s.y + t.y) / 2};
    let n = {x: -dy / d, y: dx / d};  // the normal that points up the screen
    if (n.y > 0 || (n.y === 0 && n.x > 0))
        n = {x: -n.x, y: -n.y};
    const lift = Math.min(d * 0.22, 110);
    return {start: s, control: {x: mid.x + n.x * lift, y: mid.y + n.y * lift}, end: t,
        duration: Math.min(Math.max(d / 900, 0.55), 1.2) / DROP.speed, startTime: now};
}

export function flightPose(f, time) {
    const u = Math.min(Math.max((time - f.startTime) / f.duration, 0), 1);
    const e = easeInOutCubic(u);
    const a = (1 - e) * (1 - e), b = 2 * (1 - e) * e, c = e * e;
    const point = {x: a * f.start.x + b * f.control.x + c * f.end.x,
        y: a * f.start.y + b * f.control.y + c * f.end.y};
    const tx = 2 * (1 - e) * (f.control.x - f.start.x) + 2 * e * (f.end.x - f.control.x);
    const ty = 2 * (1 - e) * (f.control.y - f.start.y) + 2 * e * (f.end.y - f.control.y);
    let angle = Math.atan2(ty, tx) * 180 / Math.PI + 135;
    while (angle > 180)
        angle -= 360;
    while (angle < -180)
        angle += 360;
    const w = Math.sin(Math.PI * u);
    return {point, tilt: Math.max(-DROP.maxTilt, Math.min(DROP.maxTilt, angle * w)), scale: 1 + 0.12 * w, u};
}

const Drop = GObject.registerClass(
class OpenSkyDrop extends St.DrawingArea {
    _init() {
        const side = DROP.size + DROP.pad * 2;
        super._init({width: side, height: side, reactive: false});
        this.tilt = 0;
        this.colors = STATE_COLORS.canopy;
    }

    vfunc_repaint() {
        const cr = this.get_context();
        const o = DROP.pad, tip = o + DROP.tip;
        cr.translate(tip, tip);
        cr.rotate(this.tilt * Math.PI / 180);
        cr.translate(-tip, -tip);
        // Freefall's DropShape: a point at the top left, a round body at the bottom right.
        const a0 = Math.atan2(7.34 - 16, 18.43 - 16), a1 = Math.atan2(18.43 - 16, 7.34 - 16);
        cr.moveTo(o + 3, o + 3);
        cr.lineTo(o + 18.43, o + 7.34);
        cr.arc(o + 16, o + 16, 9, a0, a1);
        cr.closePath();
        const [hi, base, deep] = this.colors;
        const gradient = new Cairo.LinearGradient(o, o, o + DROP.size, o + DROP.size);
        gradient.addColorStopRGBA(0, ...hi, 1);
        gradient.addColorStopRGBA(0.55, ...base, 1);
        gradient.addColorStopRGBA(1, ...deep, 1);
        cr.setSource(gradient);
        cr.fillPreserve();
        cr.setSourceRGBA(1, 1, 1, 0.92);
        cr.setLineWidth(1.5);
        cr.stroke();
        cr.$dispose();
    }
});

export const Companion = GObject.registerClass(
class OpenSkyCompanion extends St.Widget {
    _init() {
        super._init({reactive: false, visible: false, opacity: 0,
            layout_manager: new Clutter.FixedLayout()});
        this._trail = [];
        for (let i = 0; i < DROP.trail; i++) {
            const dot = new St.Widget({reactive: false, visible: false});
            this._trail.push(dot);
            this.add_child(dot);
        }
        this._drop = new Drop();
        this.add_child(this._drop);
        this._pill = new St.BoxLayout({style_class: 'opensky-companion-pill', reactive: false});
        this._pillDot = new St.Widget({style_class: 'opensky-companion-dot', y_align: Clutter.ActorAlign.CENTER});
        this._pillLabel = new St.Label({style_class: 'opensky-companion-label', y_align: Clutter.ActorAlign.CENTER});
        this._pill.add_child(this._pillDot);
        this._pill.add_child(this._pillLabel);
        this.add_child(this._pill);
        this._tip = null;
        this._flight = null;
        this._landed = 0;
        this._tick = 0;
        this._state = 'IDLE';
        this._kind = 'canopy';
        this._pointUntil = 0;
        this._pointLabel = '';
        this.connect('destroy', () => {
            if (this._tick)
                GLib.source_remove(this._tick);
            this._tick = 0;
        });
    }

    setState(state, word) {
        this._state = state;
        const kind = DROP_STATE[state] || 'canopy';
        if (kind !== this._kind) {
            this._kind = kind;
            this._drop.colors = STATE_COLORS[kind];
            this._drop.queue_repaint();
        }
        if (!this._pointUntil)
            this._pillLabel.text = word || '';
        this._pillDot.style = `background-color: ${{canopy: '#818CF8', hold: '#94A3B8', cutaway: '#F87171'}[kind]};`;
        if (['IDLE', 'COMPLETED', 'DISCONNECTED'].includes(state))
            this._hide();
    }

    pointAt(x, y, label, seconds) {
        this._pointLabel = label;
        this._pointUntil = GLib.get_monotonic_time() / 1e6 + seconds;
        if (label)
            this._pillLabel.text = label;
        this.flyTo(x, y);
    }

    flyTo(x, y) {
        const now = GLib.get_monotonic_time() / 1e6;
        const animate = St.Settings.get().enable_animations;
        if (!this._tip) {
            const [px, py] = global.get_pointer();
            this._tip = {x: px, y: py};
        }
        const from = this._flight ? flightPose(this._flight, now).point : this._tip;
        this._flight = animate ? planFlight(from, {x, y}, now) : null;
        this._tip = {x, y};
        this._landed = animate ? 0 : now;
        this.visible = true;
        this.opacity = 255;
        this._frame(now);
        if (!this._tick)
            this._tick = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 16, () => this._step());
    }

    _step() {
        const now = GLib.get_monotonic_time() / 1e6;
        if (!this._frame(now)) {
            this._tick = 0;
            return GLib.SOURCE_REMOVE;
        }
        return GLib.SOURCE_CONTINUE;
    }

    // Draws one frame; false when there is nothing left to animate.
    _frame(now) {
        let point = this._tip, tilt = 0, scale = 1;
        if (this._flight) {
            const pose = flightPose(this._flight, now);
            ({point, tilt, scale} = pose);
            this._drawTrail(now);
            if (pose.u >= 1) {
                this._flight = null;
                this._landed = now;
                this._drawTrail(null);
            }
        }
        this._drop.tilt = tilt;
        this._drop.set_pivot_point(0.22, 0.22);
        this._drop.set_scale(scale, scale);
        this._drop.set_position(Math.round(point.x - DROP.pad - DROP.tip), Math.round(point.y - DROP.pad - DROP.tip));
        this._drop.queue_repaint();
        const [, pillWidth] = this._pill.get_preferred_width(-1);
        const body = {x: point.x + 13, y: point.y + 13};
        const monitor = Main.layoutManager.primaryMonitor;
        let px = body.x - pillWidth / 2, py = body.y + DROP.pillGap - 12;
        if (monitor) {
            px = Math.max(monitor.x + 8, Math.min(px, monitor.x + monitor.width - pillWidth - 8));
            if (py + 30 > monitor.y + monitor.height - 8)
                py = body.y - DROP.pillGap - 12;
        }
        this._pill.set_position(Math.round(px), Math.round(py));
        this._pill.visible = Boolean(this._pillLabel.text);
        if (this._pointUntil && !this._flight) {
            if (now < this._pointUntil) {
                this.opacity = 255;
                return true;  // Guide points stay up like ink, then fade
            }
            this._pointUntil = 0;
            this._landed = now - DROP.hold;
            this._pillLabel.text = LABELS[this._state] || '';
        }
        if (this._landed) {
            const since = now - this._landed;
            if (since >= DROP.hold + DROP.fade) {
                this._hide();
                return false;
            }
            this.opacity = since <= DROP.hold ? 255 : Math.round(255 * (1 - (since - DROP.hold) / DROP.fade));
        }
        return true;
    }

    _drawTrail(now) {
        this._trail.forEach((dot, i) => {
            const t = now === null ? null : now - (i + 1) * DROP.trailStep;
            if (t === null || !this._flight || t <= this._flight.startTime) {
                dot.visible = false;
                return;
            }
            const k = i / (DROP.trail - 1);
            const size = Math.max(1, Math.round(7 - 6 * k));
            const p = flightPose(this._flight, t).point;
            dot.style = `background-color: rgba(129, 140, 248, ${(0.45 * (1 - k)).toFixed(2)}); ` +
                `border-radius: ${size}px;`;
            dot.set_size(size, size);
            dot.set_position(Math.round(p.x - size / 2), Math.round(p.y - size / 2));
            dot.visible = true;
        });
    }

    _hide() {
        this._flight = null;
        this._landed = 0;
        this.opacity = 0;
        this.visible = false;
        this._drawTrail(null);
    }

});

// ---- Guide ink: Freefall's DrawLayer, ported ---------------------------------------
// Drawings from the brain's draw lines (already parsed by Freefall's own parser and turned
// into screen pixels by OpenSky). Fade after 6 s unless `keep`; at most 24 on screen, 8 kept.
const INK = {life: 6.0, fade: 0.8, drawOn: 0.45, maxOnScreen: 24, maxKept: 8};
const NAMED_COLORS = {red: '#FF3B30', orange: '#FF9500', yellow: '#FFCC00', green: '#34C759', mint: '#00C7BE',
    teal: '#30B0C7', cyan: '#32ADE6', blue: '#007AFF', indigo: '#5856D6', purple: '#AF52DE', pink: '#FF2D55',
    brown: '#A2845E', gray: '#8E8E93', grey: '#8E8E93', white: '#FFFFFF', black: '#000000'};

export function inkColor(spec) {
    let hex = NAMED_COLORS[String(spec || '').toLowerCase()] || String(spec || '');
    if (!/^#([0-9a-f]{6}|[0-9a-f]{8})$/i.test(hex))
        hex = '#818CF8';  // the accent
    const v = n => parseInt(hex.slice(n, n + 2), 16) / 255;
    return [v(1), v(3), v(5), hex.length === 9 ? v(7) : 1];
}

function inkWidth(spec) {
    if (spec.width)
        return Math.max(1, Math.min(24, spec.width));
    return spec.shape === 'marker' ? 16 : ['arrow', 'stroke', 'pen'].includes(spec.shape) ? 3.5 : 3;
}

function plainText(text) {
    return String(text || '').split('\n').map(line => line.replace(/^\s*#{1,6}\s*/, '')
        .replace(/^\s*[-*]\s+/, '• ').replace(/\*\*(.+?)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1')).join('\n');
}

export const InkLayer = GObject.registerClass(
class OpenSkyInkLayer extends St.DrawingArea {
    _init(companion) {
        super._init({reactive: false, visible: false});
        this._companion = companion;
        this._items = [];
        this._tick = 0;
        this.connect('destroy', () => {
            if (this._tick)
                GLib.source_remove(this._tick);
            this._tick = 0;
        });
    }

    add(spec) {
        const now = GLib.get_monotonic_time() / 1e6;
        if (spec.shape === 'clear') {
            this._items = [];
        } else if (spec.shape === 'erase') {
            this._items = this._items.filter(item => {
                if (spec.id)
                    return item.spec.id !== spec.id;
                const [x, y] = this._anchor(item.spec);
                return !(x >= spec.x && x <= spec.x + spec.w && y >= spec.y && y <= spec.y + spec.h);
            });
        } else if (spec.shape === 'point') {
            this._companion?.pointAt(spec.x, spec.y, spec.label || '', INK.life);
            return;
        } else {
            if (spec.id)
                this._items = this._items.filter(item => item.spec.id !== spec.id);
            this._items.push({spec, born: now, until: spec.keep ? Infinity : now + INK.life});
            const kept = this._items.filter(item => item.spec.keep);
            if (kept.length > INK.maxKept)
                this._items.splice(this._items.indexOf(kept[0]), 1);
            while (this._items.length > INK.maxOnScreen) {
                const oldest = this._items.findIndex(item => !item.spec.keep);
                this._items.splice(oldest >= 0 ? oldest : 0, 1);
            }
        }
        this._place();
        this.visible = this._items.length > 0;
        this.queue_repaint();
        if (this._items.length && !this._tick)
            this._tick = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 33, () => this._step());
    }

    clearAll() {
        this._items = [];
        this.visible = false;
        this.queue_repaint();
    }

    _place() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        this.set_position(monitor.x, monitor.y);
        this.set_size(monitor.width, monitor.height);
        this._origin = [monitor.x, monitor.y];
    }

    _step() {
        const now = GLib.get_monotonic_time() / 1e6;
        this._items = this._items.filter(item => now < item.until + INK.fade);
        if (!this._items.length) {
            this.visible = false;
            this._tick = 0;
            return GLib.SOURCE_REMOVE;
        }
        // A few frames past drawOn so the last repaint shows the shape complete.
        const moving = this._items.some(item => now - item.born < INK.drawOn + 0.1 || now > item.until);
        if (moving)
            this.queue_repaint();
        return GLib.SOURCE_CONTINUE;
    }

    _anchor(spec) {
        if ('x1' in spec)
            return [spec.x1, spec.y1];
        if (spec.shape === 'circle')
            return [spec.x, spec.y];
        return [spec.x ?? 0, spec.y ?? 0];
    }

    vfunc_repaint() {
        const cr = this.get_context();
        const now = GLib.get_monotonic_time() / 1e6;
        const [ox, oy] = this._origin || [0, 0];
        cr.translate(-ox, -oy);
        for (const item of this._items) {
            const fade = now > item.until ? Math.max(0, 1 - (now - item.until) / INK.fade) : 1;
            const k = Math.min(1, (now - item.born) / INK.drawOn);
            if (fade > 0)
                this._draw(cr, item.spec, k, fade);
        }
        cr.$dispose();
    }

    _stroke(cr, spec, alpha, build) {
        const [r, g, b] = inkColor(spec.color);
        const w = inkWidth(spec);
        cr.setLineCap(Cairo.LineCap.ROUND);
        cr.setLineJoin(Cairo.LineJoin.ROUND);
        if (spec.shape === 'marker') {
            cr.newPath();
            build();
            cr.setSourceRGBA(r, g, b, 0.38 * alpha);
            cr.setLineWidth(w);
            cr.stroke();
            return;
        }
        // Soft glow, a dark halo for light backgrounds, then the ink (Freefall's three passes).
        for (const [width, rgba] of [[w + 6, [r, g, b, 0.30]], [w + 2.5, [0, 0, 0, 0.28]], [w, [r, g, b, 1]]]) {
            cr.newPath();  // never join the previous shape (cairo keeps a current point)
            build();
            cr.setSourceRGBA(rgba[0], rgba[1], rgba[2], rgba[3] * alpha);
            cr.setLineWidth(width);
            cr.stroke();
        }
    }

    _roundRect(cr, x, y, w, h, radius) {
        const rr = Math.max(0, Math.min(radius, w / 2, h / 2));
        cr.newSubPath();
        cr.arc(x + w - rr, y + rr, rr, -Math.PI / 2, 0);
        cr.arc(x + w - rr, y + h - rr, rr, 0, Math.PI / 2);
        cr.arc(x + rr, y + h - rr, rr, Math.PI / 2, Math.PI);
        cr.arc(x + rr, y + rr, rr, Math.PI, 1.5 * Math.PI);
        cr.closePath();
    }

    _layout(cr, text, size, weight, maxWidth) {
        const layout = PangoCairo.create_layout(cr);
        const font = Pango.FontDescription.from_string(`Ubuntu ${weight} ${size}px`);
        layout.set_font_description(font);
        if (maxWidth) {
            layout.set_width(maxWidth * Pango.SCALE);
            layout.set_wrap(Pango.WrapMode.WORD_CHAR);
        }
        layout.set_text(text, -1);
        const [, logical] = layout.get_pixel_extents();
        return [layout, logical.width, logical.height];
    }

    _pill(cr, text, x, y, color, alpha) {
        if (!text)
            return;
        const [r, g, b] = inkColor(color);
        const [layout, tw, th] = this._layout(cr, text, 12, 'Semi-Bold', 0);
        const w = tw + 20, h = th + 8;
        cr.newPath();
        this._roundRect(cr, x, y - h / 2, w, h, h / 2);
        cr.setSourceRGBA(r, g, b, 0.95 * alpha);
        cr.fillPreserve();
        cr.setSourceRGBA(1, 1, 1, 0.85 * alpha);
        cr.setLineWidth(1);
        cr.stroke();
        cr.moveTo(x + 10, y - th / 2);
        cr.setSourceRGBA(1, 1, 1, alpha);
        PangoCairo.show_layout(cr, layout);
    }

    _card(cr, text, x, y, width, alpha, title = false) {
        const [layout, tw, th] = this._layout(cr, plainText(text), title ? 13.5 : 13, 'Medium', width - 24);
        const w = Math.min(width, tw + 24), h = th + 20;
        cr.newPath();
        this._roundRect(cr, x, y, w, h, 10);
        cr.setSourceRGBA(0.114, 0.122, 0.149, 0.93 * alpha);
        cr.fillPreserve();
        cr.setSourceRGBA(1, 1, 1, 0.12 * alpha);
        cr.setLineWidth(1);
        cr.stroke();
        cr.moveTo(x + 12, y + 10);
        cr.setSourceRGBA(0.953, 0.957, 0.969, alpha);
        PangoCairo.show_layout(cr, layout);
    }

    _draw(cr, spec, k, fade) {
        cr.newPath();
        const alpha = fade * (spec.shape === 'card' || spec.shape === 'answer' ? Math.min(1, k * 2) : 1);
        const shape = spec.shape;
        const label = spec.label;
        if (shape === 'box' || shape === 'highlight') {
            const build = () => this._roundRect(cr, spec.x, spec.y, spec.w, spec.h, Math.min(8, Math.min(spec.w, spec.h) / 3));
            this._stroke(cr, spec, alpha * k, build);
            if (k >= 1) {
                const [r, g, b] = inkColor(spec.color);
                cr.newPath();
                build();
                cr.setSourceRGBA(r, g, b, 0.08 * alpha);
                cr.fill();
            }
            if (label && k > 0.6)
                this._pill(cr, label, spec.x, spec.y + spec.h + 16, spec.color, alpha);
        } else if (shape === 'circle' || shape === 'ellipse') {
            const cx = shape === 'circle' ? spec.x : spec.x + spec.w / 2;
            const cy = shape === 'circle' ? spec.y : spec.y + spec.h / 2;
            const rx = shape === 'circle' ? spec.r : spec.w / 2, ry = shape === 'circle' ? spec.r : spec.h / 2;
            // From the top, the way a hand draws it; the pen sweeps in over drawOn.
            this._stroke(cr, spec, alpha, () => {
                cr.save();
                cr.translate(cx, cy);
                cr.scale(Math.max(1, rx), Math.max(1, ry));
                cr.arc(0, 0, 1, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * k);
                cr.restore();
            });
            if (label && k > 0.6)
                this._pill(cr, label, cx + rx * 0.7 + 6, cy + ry * 0.7 + 12, spec.color, alpha);
        } else if (shape === 'line' || shape === 'arrow') {
            const {x1, y1} = spec;
            const x2 = x1 + (spec.x2 - x1) * k, y2 = y1 + (spec.y2 - y1) * k;
            const d = Math.max(1, Math.hypot(spec.x2 - x1, spec.y2 - y1));
            let n = {x: -(spec.y2 - y1) / d, y: (spec.x2 - x1) / d};
            if (n.y > 0)
                n = {x: -n.x, y: -n.y};
            const bend = shape === 'arrow' && !spec.straight ? Math.min(d * 0.18, 60) * k : 0;
            const c = {x: (x1 + x2) / 2 + n.x * bend, y: (y1 + y2) / 2 + n.y * bend};
            this._stroke(cr, spec, alpha, () => {
                cr.moveTo(x1, y1);
                cr.curveTo(x1 + 2 / 3 * (c.x - x1), y1 + 2 / 3 * (c.y - y1), x2 + 2 / 3 * (c.x - x2), y2 + 2 / 3 * (c.y - y2), x2, y2);
            });
            if (shape === 'arrow' && k > 0.8) {
                const [r, g, b] = inkColor(spec.color);
                const angle = Math.atan2(y2 - c.y, x2 - c.x), size = 11 + inkWidth(spec) * 1.6;
                cr.newPath();
                cr.moveTo(x2, y2);
                cr.lineTo(x2 - size * Math.cos(angle - 0.45), y2 - size * Math.sin(angle - 0.45));
                cr.lineTo(x2 - size * Math.cos(angle + 0.45), y2 - size * Math.sin(angle + 0.45));
                cr.closePath();
                cr.setSourceRGBA(0, 0, 0, 0.28 * alpha);
                cr.setLineWidth(2.5);
                cr.strokePreserve();
                cr.setSourceRGBA(r, g, b, alpha * Math.min(1, (k - 0.8) / 0.2));
                cr.fill();
            }
            if (label && k > 0.6)
                this._pill(cr, label, x1 + 6, y1 - 16, spec.color, alpha);
        } else if (shape === 'stroke' || shape === 'pen' || shape === 'marker') {
            let points = spec.points || [];
            if (shape !== 'stroke') {
                points = [[spec.x, spec.y]];
                for (const [dx, dy] of spec.moves || [])
                    points.push([points.at(-1)[0] + dx, points.at(-1)[1] + dy]);
            }
            const shown = points.slice(0, Math.max(2, Math.ceil(points.length * k)));
            if (shown.length >= 2) {
                this._stroke(cr, spec, alpha, () => {
                    cr.moveTo(...shown[0]);
                    for (let i = 1; i < shown.length - 1; i++) {
                        const mid = [(shown[i][0] + shown[i + 1][0]) / 2, (shown[i][1] + shown[i + 1][1]) / 2];
                        cr.curveTo(shown[i][0], shown[i][1], shown[i][0], shown[i][1], ...mid);
                    }
                    cr.lineTo(...shown.at(-1));
                });
            }
        } else if (shape === 'step') {
            const [r, g, b] = inkColor(spec.color);
            const radius = 13 * (0.6 + 0.4 * k);
            cr.newPath();
            cr.arc(spec.x, spec.y, radius, 0, 2 * Math.PI);
            cr.setSourceRGBA(r, g, b, alpha);
            cr.fillPreserve();
            cr.setSourceRGBA(1, 1, 1, alpha);
            cr.setLineWidth(2);
            cr.stroke();
            const [layout, tw, th] = this._layout(cr, String(spec.n ?? ''), 13, 'Bold', 0);
            cr.moveTo(spec.x - tw / 2, spec.y - th / 2);
            PangoCairo.show_layout(cr, layout);
            if (label && k > 0.6)
                this._pill(cr, label, spec.x + 20, spec.y, spec.color, alpha);
        } else if (shape === 'label') {
            this._pill(cr, spec.text || label || '', spec.x, spec.y, spec.color, alpha);
        } else if (shape === 'text') {
            const [r, g, b] = inkColor(spec.color);
            const [layout] = this._layout(cr, spec.text || '', 15, 'Semi-Bold', 420);
            cr.newPath();
            cr.moveTo(spec.x, spec.y);
            PangoCairo.layout_path(cr, layout);
            cr.setSourceRGBA(0, 0, 0, 0.45 * alpha);
            cr.setLineWidth(3);
            cr.stroke();
            cr.moveTo(spec.x, spec.y);
            cr.setSourceRGBA(r, g, b, alpha);
            PangoCairo.show_layout(cr, layout);
        } else if (shape === 'card') {
            this._card(cr, spec.text || '', spec.x, spec.y, 300, alpha);
        } else if (shape === 'answer') {
            const monitor = Main.layoutManager.primaryMonitor;
            const x = spec.x ?? (monitor ? monitor.x + monitor.width - 400 : 40);
            const y = spec.y ?? (monitor ? monitor.y + 90 : 90);
            this._card(cr, spec.text || '', x, y, 380, alpha, true);
        }
    }
});

export default class OpenSkyActivity extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._state = this._offline();
        this._session = '';
        this._sequence = 0;
        this._connected = false;
        this._cancellable = new Gio.Cancellable();
        this._lastWindows = '';
        this._windowsSent = 0;
        this._windowTimer = this._raising = 0;
        this.panel = null;
        this.orb = new Orb(this);
        this.panel = new Panel(this);
        // Above every window, fullscreen ones too. Hidden chrome takes no input at all.
        Main.layoutManager.addTopChrome(this.panel);
        Main.layoutManager.addTopChrome(this.orb);
        // Not chrome: these add no input region, so they can never take a click.
        this.ink = new InkLayer(null);
        Main.layoutManager.uiGroup.add_child(this.ink);
        this.companion = new Companion();
        Main.layoutManager.uiGroup.add_child(this.companion);
        this.ink._companion = this.companion;

        this._signals = [];
        const watch = (object, signal, callback) => this._signals.push([object, object.connect(signal, callback)]);
        watch(Main.layoutManager, 'monitors-changed', () => this.orb.place());
        watch(Main.layoutManager.panelBox, 'notify::visible', () => this.orb.place());
        watch(global.display, 'in-fullscreen-changed', () => this.orb.place());
        watch(this._settings, 'changed::visible', () => this._updateVisible());
        watch(St.Settings.get(), 'notify::color-scheme', () => this._updateTheme());
        this._updateTheme();

        this._eventSub = Gio.DBus.session.signal_subscribe(BUS, IFACE, 'Event', PATH, null,
            Gio.DBusSignalFlags.NONE, (_c, _s, _p, _i, _n, params) => this._event(params));
        this._retry = 0;
        this._nameOwned = false;
        this._watch = Gio.bus_watch_name(Gio.BusType.SESSION, BUS, Gio.BusNameWatcherFlags.NONE,
            () => {
                this._nameOwned = true;
                this._appeared();
            }, () => {
                this._nameOwned = false;
                this._vanished();
            });

        this._keys = [];
        const keys = [
            ['toggle-overlay', () => {
                if (this._connected)
                    this._settings.set_boolean('visible', !this._settings.get_boolean('visible'));
                else
                    this.launch();
            }],
            ['voice-input', () => this.command('voice', '')],
            ['toggle-mic', () => this.command('mic', '')],
            ['toggle-panel', () => this._togglePanel()],
            ['stop-task', () => this.stop()],
            ['hold-to-talk', () => this._holdToTalk()],
        ];
        for (const [name, callback] of keys) {
            Main.wm.addKeybinding(name, this._settings, Meta.KeyBindingFlags.IGNORE_AUTOREPEAT,
                Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW | Shell.ActionMode.POPUP, callback);
            this._keys.push(name);
        }
    }

    disable() {
        for (const timer of ['_windowTimer', '_talkPoll', '_retry', '_raising']) {
            if (this[timer])
                GLib.source_remove(this[timer]);
            this[timer] = 0;
        }
        for (const name of this._keys || [])
            Main.wm.removeKeybinding(name);
        this._keys = [];
        this._cancellable?.cancel();
        if (this._watch)
            Gio.bus_unwatch_name(this._watch);
        if (this._eventSub)
            Gio.DBus.session.signal_unsubscribe(this._eventSub);
        if (this._connected) {
            Gio.DBus.session.call(BUS, PATH, IFACE, 'Unsubscribe', null, null,
                Gio.DBusCallFlags.NO_AUTO_START, 1000, null, null);
        }
        for (const [object, id] of this._signals || [])
            object.disconnect(id);
        this._signals = [];
        this.ink?.destroy();
        this.companion?.destroy();
        for (const actor of [this.panel, this.orb]) {
            if (!actor)
                continue;
            Main.layoutManager.removeChrome(actor);
            actor.destroy();
        }
        this.ink = this.companion = this.panel = this.orb = null;
        this._settings = this._cancellable = null;
        this._watch = this._eventSub = 0;
        this._connected = false;
    }

    // ---- connection ------------------------------------------------------------------
    _call(method, params, replyType, callback) {
        Gio.DBus.session.call(BUS, PATH, IFACE, method, params,
            replyType ? new GLib.VariantType(replyType) : null,
            Gio.DBusCallFlags.NO_AUTO_START, 4000, this._cancellable, (connection, result) => {
                let reply = null;
                try {
                    reply = connection.call_finish(result);
                } catch (error) {
                    if (!error.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        callback(null, error);
                    return;
                }
                callback(reply, null);
            });
    }

    _appeared(attempt = 0) {
        if (this._retry) {
            GLib.source_remove(this._retry);
            this._retry = 0;
        }
        this._call('Subscribe', null, '(s)', (reply, error) => {
            if (!this.orb)
                return;
            if (error) {
                // OpenSky owns its bus name a moment before the activity object exists.
                if (attempt < 20 && this._nameOwned) {
                    this._retry = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
                        this._retry = 0;
                        this._appeared(attempt + 1);
                        return GLib.SOURCE_REMOVE;
                    });
                } else {
                    console.warn(`OpenSky activity: ${error.message}`);
                }
                return;
            }
            const snapshot = JSON.parse(reply.deepUnpack()[0]);
            this._session = snapshot.session_id;
            this._sequence = snapshot.sequence;
            this._connected = true;
            // Hiding the circle with its shortcut lasts for one run of OpenSky.
            if (!this._settings.get_boolean('visible'))
                this._settings.set_boolean('visible', true);
            if (!this._windowTimer)
                this._windowTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 200, () => this._reportWindows());
            this._apply(snapshot);
            this._updateVisible();
        });
    }

    _offline() {
        return {state: 'DISCONNECTED', message: '', timeline: [], controls: {}, mic: 'off', approval: null,
            task: '', instruction: '', response: '', partial: '', controlling: false};
    }

    // OpenSky asked to come forward (tray, this circle, a second launch). Its window may still
    // be on its way to the screen, so look for it for a moment.
    _raise(pid) {
        if (this._raising)
            GLib.source_remove(this._raising);
        let tries = 0;
        const attempt = () => {
            const win = global.display.list_all_windows().filter(w => w.get_pid() === pid &&
                w.get_window_type() === Meta.WindowType.NORMAL && !w.get_transient_for())[0];
            if (win?.has_focus() && !win.minimized || ++tries > 25) {
                this._raising = 0;
                return GLib.SOURCE_REMOVE;
            }
            if (win)
                Main.activateWindow(win);
            return GLib.SOURCE_CONTINUE;
        };
        this._raising = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 60, attempt);
    }

    // Quit, a crash or a logout: everything of OpenSky leaves the screen now.
    _vanished() {
        for (const timer of ['_retry', '_windowTimer', '_raising']) {
            if (this[timer])
                GLib.source_remove(this[timer]);
            this[timer] = 0;
        }
        this._connected = false;
        this._session = '';
        this._sequence = 0;
        this._state = this._offline();
        this.panel?.close(true);
        this.orb?.vanish();
        this.ink?.clearAll();
        this.companion?.setState('DISCONNECTED', '');
    }

    _event(params) {
        if (!this.orb || !this._connected)
            return;
        let event;
        try {
            event = JSON.parse(params.deepUnpack()[0]);
        } catch {
            return;
        }
        if (event.session_id !== this._session) {
            this._appeared(); // OpenSky restarted: start again from a fresh snapshot.
            return;
        }
        if (event.sequence <= this._sequence)
            return; // duplicate or stale
        this._sequence = event.sequence;
        if (event.type === 'session.closing')
            this._vanished();
        else
            this._apply(event);
    }

    _apply(event) {
        const s = this._state;
        switch (event.type) {
        case 'companion.draw':
            if (event.ink)
                this.ink.add(event.ink);
            return;
        case 'companion.target':
            if (event.target) {
                this.panel.makeWay(event.target);
                this.orb.makeWay(event.target);
                this.companion.flyTo(event.target.x, event.target.y);
            }
            return;
        case 'window.raise':
            this._raise(event.pid);
            return;
        case 'microphone.level':
            this.orb.level(event.level || 0);
            return;
        case 'speech.level':
            this.orb.speech(event.speaking, event.level || 0);
            return;
        case 'snapshot':
            Object.assign(s, event);
            s.timeline = event.timeline || [];
            break;
        default:
            for (const key of ['state', 'controls', 'mic', 'controlling', 'task', 'instruction',
                'response', 'partial', 'approval', 'mode'])
                if (key in event)
                    s[key] = event[key];
            if (event.message)
                s.message = event.message;
            if (event.message && !['transcript.partial', 'action.completed', 'session.ready',
                'microphone.started', 'microphone.stopped'].includes(event.type))
                s.timeline = [...s.timeline, {time: event.timestamp, message: event.message}].slice(-14);
        }
        this.companion.setState(s.state, LABELS[s.state] || '');
        this.orb.apply(s, event.type);
        this.panel.apply(s, event.type);
    }

    // Private mode needs to know where windows are, which Wayland tells no client. The
    // shell reports, while OpenSky runs: the visible app windows bottom to top with their
    // process id, app name and rectangles. Never window titles or contents.
    _windowsNow() {
        const tracker = Shell.WindowTracker.get_default();
        const focus = global.display.focus_window;
        const workspace = global.workspace_manager.get_active_workspace();
        const kinds = [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG];
        const rect = r => [r.x, r.y, r.width, r.height];
        const windows = [];
        for (const actor of global.get_window_actors()) {
            const win = actor.meta_window;
            if (!win || win.minimized || !win.showing_on_its_workspace() || !kinds.includes(win.get_window_type()))
                continue;
            if (!win.is_on_all_workspaces() && win.get_workspace() !== workspace)
                continue;
            windows.push({pid: win.get_pid(), app: tracker.get_window_app(win)?.get_name() ?? '',
                focused: win === focus, buffer: rect(win.get_buffer_rect()), frame: rect(win.get_frame_rect())});
        }
        const monitor = Main.layoutManager.primaryMonitor;
        return JSON.stringify({windows: windows.slice(-30),
            monitor: monitor ? [monitor.x, monitor.y, monitor.width, monitor.height] : null});
    }

    _reportWindows() {
        if (!this._connected)
            return GLib.SOURCE_CONTINUE;
        const now = this._windowsNow();
        if (now !== this._lastWindows || GLib.get_monotonic_time() - this._windowsSent > 2e6) {
            this._lastWindows = now;
            this._windowsSent = GLib.get_monotonic_time();
            this.command('window', now);
        }
        return GLib.SOURCE_CONTINUE;
    }

    command(action, argument, done = () => {}) {
        if (!this._connected) {
            if (action === 'voice' || action === 'mic')
                this.launch();
            done(false, 'OpenSky is not running.');
            return;
        }
        this._call('Command', new GLib.Variant('(ss)', [action, argument || '']), '(bs)', (reply, error) => {
            if (error) {
                done(false, 'OpenSky did not respond.');
                return;
            }
            const [ok, message] = reply.deepUnpack();
            done(ok, message);
        });
    }

    // Hold-to-talk: Wayland gives a shortcut's press but never its release, so watch the
    // shortcut's modifiers and send "end" the moment any of them is let go.
    _holdToTalk() {
        if (this._talkPoll)
            return;
        const [combo] = this._settings.get_strv('hold-to-talk');
        const [ok, , mods] = parseAccelerator(combo || '');
        const needed = ok ? mods & (Clutter.ModifierType.SUPER_MASK | Clutter.ModifierType.MOD4_MASK |
            Clutter.ModifierType.MOD1_MASK | Clutter.ModifierType.CONTROL_MASK | Clutter.ModifierType.SHIFT_MASK) : 0;
        if (!needed) {
            this.command('voice', '');  // no modifier to watch: behave like voice input
            return;
        }
        const started = GLib.get_monotonic_time();
        this.command('talk', 'start', accepted => {
            if (!accepted && this._talkPoll) {
                GLib.source_remove(this._talkPoll);
                this._talkPoll = 0;
            }
        });
        this._talkPoll = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 40, () => {
            const [, , state] = global.get_pointer();
            const super_ = Clutter.ModifierType.SUPER_MASK | Clutter.ModifierType.MOD4_MASK;
            const held = (needed & super_ ? state & super_ : true) &&
                (needed & Clutter.ModifierType.MOD1_MASK ? state & Clutter.ModifierType.MOD1_MASK : true) &&
                (needed & Clutter.ModifierType.CONTROL_MASK ? state & Clutter.ModifierType.CONTROL_MASK : true) &&
                (needed & Clutter.ModifierType.SHIFT_MASK ? state & Clutter.ModifierType.SHIFT_MASK : true);
            const tooLong = GLib.get_monotonic_time() - started > 30e6;  // the clip limit
            if (held && !tooLong)
                return GLib.SOURCE_CONTINUE;
            this._talkPoll = 0;
            this.command('talk', 'end');
            return GLib.SOURCE_REMOVE;
        });
    }

    stop() {
        // Ask OpenSky to stop, and end desktop control on the existing emergency channel
        // (the same signal as Ctrl+Alt+X) in case the app is busy.
        this.command('stop', '');
        Gio.DBus.session.emit_signal(null, STOP_PATH, STOP_IFACE, 'Stop', null);
    }

    launch() {
        const app = Shell.AppSystem.get_default().lookup_app('opensky.desktop');
        if (app)
            app.activate();
        else
            Main.notify('OpenSky', 'Install OpenSky to use the live activity overlay.');
    }

    // ---- showing -----------------------------------------------------------------------
    _togglePanel() {
        if (!this._connected) {
            this.launch();
            return;
        }
        this._settings.set_boolean('visible', true);
        this.panel.toggle(true);
        if (this.panel.open)
            this.panel.focusEntry();   // opened from the keyboard: type straight away, Escape closes
    }

    _updateVisible() {
        if (this._connected && this._settings.get_boolean('visible')) {
            this.orb.appear();
        } else {
            this.panel.close(true);
            this.orb.vanish();
        }
    }

    _updateTheme() {
        const light = St.Settings.get().color_scheme !== St.SystemColorScheme.PREFER_DARK;
        this.orb.light = this.panel.light = light;
    }

    talkWords() {
        const [combo] = this._settings.get_strv('hold-to-talk');
        const [ok, key] = parseAccelerator(combo || '');
        if (!ok)
            return '';
        const mods = [...combo.matchAll(/<([A-Za-z]+)>/g)].map(m => m[1]);
        return [...mods, key].map(name => name[0].toUpperCase() + name.slice(1).toLowerCase()).join('+');
    }
}
