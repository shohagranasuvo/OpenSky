// OpenSky Live Activity: a floating capsule at the top centre of the screen.
// It shows only what the OpenSky app reports over its private D-Bus channel.
// Nothing here simulates progress: every state, message and waveform bar comes from an event.
import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Mtk from 'gi://Mtk';
import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const BUS = 'org.opensky.Voice';
const PATH = '/org/opensky/Activity';
const IFACE = 'org.opensky.Activity';
const STOP_IFACE = 'org.local.UbuntuDesktopControl';
const STOP_PATH = '/org/local/UbuntuDesktopControl';
const WAVE_BARS = 18;

const LABELS = {
    IDLE: 'Ready', LISTENING: 'Listening', PROCESSING: 'Thinking', EXECUTING: 'Working',
    SPEAKING: 'Reply', WAITING_FOR_INPUT: 'Your turn', WAITING_FOR_APPROVAL: 'Approval needed',
    PAUSED: 'Paused', COMPLETED: 'Done', ERROR: 'Problem', DISCONNECTED: 'Offline',
};
const BUSY = new Set(['PROCESSING', 'EXECUTING', 'LISTENING']);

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

function clock(seconds) {
    const date = GLib.DateTime.new_from_unix_local(Math.floor(seconds || 0));
    return date ? date.format('%H:%M:%S') : '';
}

const Wave = GObject.registerClass(
class OpenSkyWave extends St.DrawingArea {
    _init() {
        super._init({style_class: 'opensky-wave', y_align: Clutter.ActorAlign.CENTER});
        this.levels = new Array(WAVE_BARS).fill(0);
        this.live = false;
    }

    push(level) {
        this.levels.push(Math.max(0, Math.min(1, level)));
        this.levels.shift();
        this.queue_repaint();
    }

    setLive(live) {
        if (this.live === live)
            return;
        this.live = live;
        this.levels.fill(0);
        this.queue_repaint();
    }

    vfunc_repaint() {
        const cr = this.get_context();
        const [width, height] = this.get_surface_size();
        const color = this.get_theme_node().get_foreground_color();
        cr.setSourceRGBA(color.red / 255, color.green / 255, color.blue / 255, 0.95);
        const step = width / WAVE_BARS;
        const bar = Math.max(2, step * 0.55);
        this.levels.forEach((level, i) => {
            const h = Math.max(2, level * (height - 2));
            cr.rectangle(i * step + (step - bar) / 2, (height - h) / 2, bar, h);
        });
        cr.fill();
        cr.$dispose();
    }
});

// ---- companion: Freefall's "Drop", ported ------------------------------------------
// A pointer that glides on an arc to where the next action lands, with a trail and a state
// pill. Design tokens, shape and flight math follow Freefall's Theme.swift, BuddyViews.swift
// and Flight.swift (MIT). It never takes input, and it fades soon after landing because the
// shared screen includes GNOME Shell: the planner must see the app, not the companion.
const DROP = {size: 28, pad: 6, tip: 3, pillGap: 37, trail: 12, trailStep: 0.022, maxTilt: 40,
    speed: 1.6, hold: 0.7, fade: 0.4};
const STATE_COLORS = {  // [hi, base, deep] in 0..1
    canopy: [[1.0, 0.561, 0.380], [1.0, 0.384, 0.200], [0.890, 0.290, 0.110]],
    hold: [[0.949, 0.651, 0.0], [0.949, 0.651, 0.0], [0.831, 0.541, 0.0]],
    cutaway: [[0.890, 0.212, 0.353], [0.890, 0.212, 0.353], [0.890, 0.212, 0.353]],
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
        this._holding = false;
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
        this._pillDot.style = `background-color: ${{canopy: '#FF6233', hold: '#F2A600', cutaway: '#E3365A'}[kind]};`;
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

    setConfirm(request, pill) {
        if (request && request.kind === 'confirm' && request.at) {
            this._holding = true;
            const at = request.at;
            if (!this._tip || Math.hypot(this._tip.x - at.x, this._tip.y - at.y) > 2 || !this.visible)
                this.flyTo(at.x, at.y);
            pill.show_for(request, at);
        } else {
            pill.dismiss();
            if (this._holding) {
                this._holding = false;
                this._landed = GLib.get_monotonic_time() / 1e6;
                if (!this._tick && this.visible)
                    this._tick = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 16, () => this._step());
            }
        }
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
        if (this._holding && !this._flight) {
            this.opacity = 255;
            return false;  // stays at the step until the question is answered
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
            dot.style = `background-color: rgba(255, 98, 51, ${(0.45 * (1 - k)).toFixed(2)}); ` +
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
        hex = '#FF6233';  // canopy, Freefall's default ink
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

// Freefall's confirmation pill: the question at the step it is about, under the Drop, with a
// countdown. Running out of time means no (OpenSky's job enforces the same deadline).
export const ConfirmPill = GObject.registerClass(
class OpenSkyConfirmPill extends St.BoxLayout {
    _init(extension) {
        super._init({style_class: 'opensky-confirm-pill', reactive: true, visible: false});
        this._extension = extension;
        this._request = null;
        this._timer = 0;
        const dot = new St.Widget({style_class: 'opensky-confirm-dot', y_align: Clutter.ActorAlign.CENTER});
        this._summary = new St.Label({style_class: 'opensky-confirm-summary', y_align: Clutter.ActorAlign.CENTER});
        this._summary.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        this._count = new St.Label({style_class: 'opensky-confirm-count', y_align: Clutter.ActorAlign.CENTER});
        this._skip = new St.Button({style_class: 'opensky-confirm-skip', label: 'Skip', can_focus: true,
            accessible_name: 'Skip this step'});
        this._now = new St.Button({style_class: 'opensky-confirm-now', label: 'Now', can_focus: true,
            accessible_name: 'Allow this step now'});
        this._skip.connect('clicked', () => this._answer('reject'));
        this._now.connect('clicked', () => this._answer('approve'));
        for (const child of [dot, this._summary, this._count, this._skip, this._now])
            this.add_child(child);
        this.connect('destroy', () => this._stopTimer());
    }

    show_for(request, tip) {
        const changed = this._request?.id !== request.id;
        this._request = request;
        this._summary.text = request.title.replace(/^Allow OpenSky to /, '').replace(/\?$/, '');
        this.visible = true;
        this._place(tip);
        this._tickCount();
        if (changed || !this._timer)
            this._startTimer();
    }

    dismiss() {
        this._request = null;
        this.visible = false;
        this._stopTimer();
    }

    _answer(action) {
        const request = this._request;
        if (!request)
            return;
        this._skip.reactive = this._now.reactive = false;
        this._extension.command(action, request.id, () => {
            this._skip.reactive = this._now.reactive = true;
        });
    }

    _place(tip) {
        const monitor = Main.layoutManager.primaryMonitor;
        const [, width] = this.get_preferred_width(-1);
        const [, height] = this.get_preferred_height(width);
        const body = {x: tip.x + 13, y: tip.y + 13};
        let x = body.x - width / 2, y = body.y + DROP.pillGap - height / 2;
        if (monitor) {
            const margin = 8;
            x = width >= monitor.width - 2 * margin ? monitor.x + monitor.width - margin - width
                : Math.max(monitor.x + margin, Math.min(x, monitor.x + monitor.width - margin - width));
            if (y + height > monitor.y + monitor.height - margin)
                y = body.y - DROP.pillGap - height / 2;
            y = Math.max(monitor.y + margin, Math.min(y, monitor.y + monitor.height - margin - height));
        }
        this.set_position(Math.round(x), Math.round(y));
    }

    _tickCount() {
        const deadline = this._request?.deadline;
        this._count.visible = Boolean(deadline);
        if (deadline)
            this._count.text = `${Math.max(0, Math.ceil(deadline - Date.now() / 1000))}s`;
    }

    _startTimer() {
        this._stopTimer();
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 250, () => {
            this._tickCount();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _stopTimer() {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
    }
});

const Overlay = GObject.registerClass(
class OpenSkyOverlay extends St.BoxLayout {
    _init(extension) {
        super._init({
            style_class: 'opensky-overlay', orientation: Clutter.Orientation.VERTICAL,
            reactive: true, x_align: Clutter.ActorAlign.CENTER,
        });
        this._extension = extension;
        this._state = {state: 'DISCONNECTED', message: 'OpenSky is not running. Click to open.',
            timeline: [], controls: {}, mic: 'off', approval: null, task: '', instruction: '',
            response: '', partial: '', controlling: false};
        this._expanded = false;
        this._pinned = false;
        this._autoExpanded = false;
        this._grab = null;
        this._pulse = false;
        this._hintText = '';

        // Compact capsule
        this._capsule = new St.Button({style_class: 'opensky-capsule', reactive: true, can_focus: false,
            track_hover: true, x_align: Clutter.ActorAlign.CENTER, accessible_name: 'OpenSky activity'});
        const row = new St.BoxLayout({style_class: 'opensky-capsule-row'});
        this._capsule.set_child(row);
        this._ring = new St.Bin({style_class: 'opensky-ring', y_align: Clutter.ActorAlign.CENTER});
        this._ring.set_child(new St.Icon({
            gicon: Gio.icon_new_for_string(`${extension.path}/opensky.svg`), icon_size: 20,
        }));
        this._dot = new St.Widget({style_class: 'opensky-dot', y_align: Clutter.ActorAlign.CENTER});
        this._badge = new St.Label({style_class: 'opensky-badge', y_align: Clutter.ActorAlign.CENTER});
        this._message = new St.Label({style_class: 'opensky-message', y_align: Clutter.ActorAlign.CENTER,
            x_expand: true});
        this._message.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        this._wave = new Wave();
        this._controlIcon = new St.Icon({style_class: 'opensky-status-icon opensky-control-icon',
            icon_name: 'input-mouse-symbolic', icon_size: 14, y_align: Clutter.ActorAlign.CENTER,
            visible: false});
        this._micIcon = new St.Icon({style_class: 'opensky-status-icon', icon_name: 'microphone-disabled-symbolic',
            icon_size: 14, y_align: Clutter.ActorAlign.CENTER});
        for (const child of [this._ring, this._dot, this._badge, this._message, this._wave,
            this._controlIcon, this._micIcon])
            row.add_child(child);
        this._capsule.connect('clicked', () => this.toggleExpanded(true));
        this.add_child(this._capsule);

        // Expanded panel
        this._panel = new St.BoxLayout({style_class: 'opensky-panel', orientation: Clutter.Orientation.VERTICAL,
            visible: false, reactive: true});
        this.add_child(this._panel);
        this._task = this._field('Task');
        this._said = this._field('You said');
        this._live = this._field('Now');
        this._reply = this._field('Answer');

        this._approvalBox = new St.BoxLayout({style_class: 'opensky-approval',
            orientation: Clutter.Orientation.VERTICAL, visible: false});
        this._approvalTitle = new St.Label({style_class: 'opensky-approval-title'});
        this._approvalTitle.clutter_text.line_wrap = true;
        this._approvalDetail = new St.Label({style_class: 'opensky-approval-detail'});
        this._approvalDetail.clutter_text.line_wrap = true;
        const choices = new St.BoxLayout({style_class: 'opensky-buttons'});
        this._approve = this._button('Approve', 'opensky-approve', () => this._answer('approve'));
        this._reject = this._button('Reject', 'opensky-reject', () => this._answer('reject'));
        this._cancelApproval = this._button('Cancel', 'opensky-plain', () => this._answer('cancel'));
        for (const b of [this._approve, this._reject, this._cancelApproval])
            choices.add_child(b);
        this._approvalBox.add_child(this._approvalTitle);
        this._approvalBox.add_child(this._approvalDetail);
        this._approvalBox.add_child(choices);
        this._panel.insert_child_at_index(this._approvalBox, 0);

        this._timelineTitle = new St.Label({style_class: 'opensky-field-title', text: 'Recent'});
        this._timeline = new St.BoxLayout({style_class: 'opensky-timeline',
            orientation: Clutter.Orientation.VERTICAL});
        this._panel.add_child(this._timelineTitle);
        this._panel.add_child(this._timeline);

        const inputRow = new St.BoxLayout({style_class: 'opensky-input-row'});
        this._entry = new St.Entry({style_class: 'opensky-entry', hint_text: 'Tell OpenSky what to do…',
            accessible_name: 'Instruction for OpenSky',
            can_focus: true, x_expand: true});
        this._entry.clutter_text.connect('activate', () => this._send());
        this._entry.clutter_text.connect('key-press-event', (_actor, event) => {
            if (event.get_key_symbol() === Clutter.KEY_Escape) {
                this._releaseKeyboard();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });
        this._entry.connect('button-press-event', () => {
            this._takeKeyboard();
            return Clutter.EVENT_PROPAGATE;
        });
        this._askMic = this._iconButton('audio-input-microphone-symbolic', 'Talk', () => this._command('voice'),
            'opensky-ask-mic');
        inputRow.add_child(this._askMic);
        inputRow.add_child(this._entry);
        inputRow.add_child(this._iconButton('mail-send-symbolic', 'Send', () => this._send()));
        this._panel.add_child(inputRow);

        const controls = new St.BoxLayout({style_class: 'opensky-buttons opensky-controls'});
        this._micButton = this._iconButton('audio-input-microphone-symbolic', 'Microphone on/off',
            () => this._command('mic'));
        this._pauseButton = this._iconButton('media-playback-pause-symbolic', 'Pause task', () => this._command('pause'));
        this._resumeButton = this._iconButton('media-playback-start-symbolic', 'Resume task', () => this._command('resume'));
        this._stopButton = this._iconButton('media-playback-stop-symbolic', 'Stop now', () => this.stop(),
            'opensky-stop');
        this._openButton = this._iconButton('view-restore-symbolic', 'Open OpenSky', () => this._openApp());
        this._collapseButton = this._iconButton('go-up-symbolic', 'Collapse', () => this.toggleExpanded(true, false));
        this._hint = new St.Label({style_class: 'opensky-hint', x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        this._hint.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        for (const b of [this._pauseButton, this._resumeButton, this._stopButton, this._hint,
            this._openButton, this._collapseButton])
            controls.add_child(b);
        this._panel.add_child(controls);

        // Freefall's popover order: header, ask field, talk hint, mode, then what is
        // happening now, recent activity and the controls.
        this._header = new St.BoxLayout({style_class: 'opensky-pop-header'});
        this._header.add_child(new St.Icon({gicon: Gio.icon_new_for_string(`${extension.path}/opensky.svg`),
            icon_size: 16, y_align: Clutter.ActorAlign.CENTER}));
        this._header.add_child(new St.Label({style_class: 'opensky-pop-title', text: 'OpenSky',
            y_align: Clutter.ActorAlign.CENTER, x_expand: true}));
        this._statusDot = new St.Widget({style_class: 'opensky-pop-dot', y_align: Clutter.ActorAlign.CENTER});
        this._statusWord = new St.Label({style_class: 'opensky-pop-status', y_align: Clutter.ActorAlign.CENTER});
        this._header.add_child(this._statusDot);
        this._header.add_child(this._statusWord);

        this._talkHint = new St.Label({style_class: 'opensky-talk-hint'});
        this._talkHint.clutter_text.ellipsize = Pango.EllipsizeMode.END;

        this._modeRow = new St.BoxLayout({style_class: 'opensky-mode-row'});
        this._modeButtons = {};
        for (const [mode, label, tip] of [['drive', 'Drive', 'OpenSky does the task'],
            ['guide', 'Guide', 'OpenSky shows you where, never clicks']]) {
            const button = new St.Button({label, style_class: 'opensky-mode-button', can_focus: true,
                reactive: true, x_expand: true, toggle_mode: false, accessible_name: `${label}: ${tip}`});
            button.connect('clicked', () => this._command('mode', mode));
            this._modeRow.add_child(button);
            this._modeButtons[mode] = button;
        }

        const order = [this._header, this._approvalBox, inputRow, this._talkHint, this._modeRow,
            this._task.box, this._said.box, this._live.box, this._reply.box,
            this._timelineTitle, this._timeline, controls];
        for (const child of order) {
            if (child.get_parent())
                this._panel.remove_child(child);
            this._panel.add_child(child);
        }

        this.connect('captured-event', (_actor, event) => this._outside(event));
        this._render();
    }

    _talkWords() {
        const [combo] = this._extension._settings?.get_strv('hold-to-talk') ?? [];
        if (!combo)
            return '';
        return combo.replace(/<([A-Za-z]+)>/g, (_m, name) => `${name[0].toUpperCase()}${name.slice(1).toLowerCase()}+`)
            .replace(/\+([a-z])/, (_m, c) => `+${c.toUpperCase()}`).replace(/^([a-z])/, c => c.toUpperCase());
    }

    _field(title) {
        const box = new St.BoxLayout({style_class: 'opensky-field', orientation: Clutter.Orientation.VERTICAL});
        box.add_child(new St.Label({style_class: 'opensky-field-title', text: title}));
        const value = new St.Label({style_class: 'opensky-field-value'});
        value.clutter_text.line_wrap = true;
        value.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        box.add_child(value);
        this._panel.add_child(box);
        return {box, value};
    }

    _button(label, style, callback) {
        const button = new St.Button({label, style_class: `opensky-button ${style}`, can_focus: true,
            reactive: true, x_expand: true});
        button.connect('clicked', callback);
        return button;
    }

    _iconButton(icon, tip, callback, style = '') {
        const button = new St.Button({style_class: `opensky-icon-button ${style}`, can_focus: true,
            reactive: true, track_hover: true, accessible_name: tip, y_align: Clutter.ActorAlign.CENTER});
        button.set_child(new St.Icon({icon_name: icon, icon_size: 16}));
        button.connect('clicked', callback);
        button.connect('notify::hover', () => {
            this._hint.text = button.hover ? tip : this._hintText;
        });
        return button;
    }

    // ---- keyboard: grab only while the user types in the entry ------------------------
    _takeKeyboard() {
        if (!this._grab) {
            this._grab = Main.pushModal(this, {actionMode: Shell.ActionMode.POPUP});
            if ((this._grab.get_seat_state() & Clutter.GrabState.KEYBOARD) === 0) {
                Main.popModal(this._grab);
                this._grab = null;
                return;
            }
        }
        this._entry.grab_key_focus();
    }

    _releaseKeyboard() {
        if (this._grab) {
            Main.popModal(this._grab);
            this._grab = null;
        }
        if (this._entry.clutter_text.has_key_focus())
            global.stage.set_key_focus(null);
    }

    _outside(event) {
        if (!this._grab)
            return Clutter.EVENT_PROPAGATE;
        const type = event.type();
        if (type !== Clutter.EventType.BUTTON_PRESS && type !== Clutter.EventType.TOUCH_BEGIN)
            return Clutter.EVENT_PROPAGATE;
        const source = global.stage.get_event_actor(event);
        if (source && this.contains(source))
            return Clutter.EVENT_PROPAGATE;
        this._releaseKeyboard();
        return Clutter.EVENT_PROPAGATE;
    }

    // ---- actions ---------------------------------------------------------------------
    _send() {
        const text = this._entry.get_text().trim();
        if (!text)
            return;
        this._command('instruct', text, ok => {
            if (ok) {
                this._entry.set_text('');
                this._releaseKeyboard();
            }
        });
    }

    _answer(choice) {
        const approval = this._state.approval;
        if (!approval)
            return;
        const buttons = [this._approve, this._reject, this._cancelApproval];
        buttons.forEach(b => (b.reactive = false));
        this._command(choice, approval.id, () => buttons.forEach(b => (b.reactive = true)));
    }

    _command(action, argument = '', done = null) {
        this._extension.command(action, argument, (ok, message) => {
            if (message || !ok)
                this._setHint(message || 'Not available right now.');
            if (done)
                done(ok);
        });
    }

    stop() {
        this._extension.stop();
    }

    _openApp() {
        if (this._state.state === 'DISCONNECTED')
            this._extension.launch();
        else
            this._command('show');
    }

    _setHint(text) {
        this._hintText = text;
        this._hint.text = text;
    }

    get busy() {
        return ['PROCESSING', 'EXECUTING'].includes(this._state.state);
    }

    get expanded() {
        return this._expanded;
    }

    toggleExpanded(fromUser, value = null) {
        if (this._state.state === 'DISCONNECTED' && fromUser && value === null) {
            this._extension.launch();
            return;
        }
        const next = value === null ? !this._expanded : value;
        if (fromUser)
            this._pinned = next;
        this._autoExpanded = !fromUser && next;
        if (next === this._expanded)
            return;
        this._expanded = next;
        if (!next)
            this._releaseKeyboard();
        this._panel.visible = next;
        if (next) {
            this._panel.opacity = 0;
            this._panel.ease({opacity: 255, duration: 160, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        }
        this._extension.place();
    }

    // ---- events ----------------------------------------------------------------------
    apply(event) {
        const s = this._state;
        if (event.type === 'companion.draw') {
            if (event.ink && this._extension.ink)
                this._extension.ink.add(event.ink);
            return;
        }
        if (event.type === 'companion.target') {
            if (event.target && this._extension.companion)
                this._extension.companion.flyTo(event.target.x, event.target.y);
            return;
        }
        if (event.type === 'snapshot') {
            Object.assign(s, event);
            s.timeline = event.timeline || [];
            this._setHint('');
        } else if (event.type === 'microphone.level') {
            if (s.mic === 'listening')
                this._wave.push(event.level || 0);
            return;
        } else {
            for (const key of ['state', 'controls', 'mic', 'controlling', 'task', 'instruction',
                'response', 'partial', 'approval', 'mode'])
                if (key in event)
                    s[key] = event[key];
            if (event.message)
                s.message = event.message;
            if (event.message && !['transcript.partial', 'action.completed', 'session.ready',
                'microphone.started', 'microphone.stopped'].includes(event.type)) {
                s.timeline.push({time: event.timestamp, type: event.type, message: event.message});
                s.timeline = s.timeline.slice(-14);
            }
        }
        this._extension.companion?.setState(s.state, LABELS[s.state] || '');
        if (this._extension.companion && this._extension.confirmPill)
            this._extension.companion.setConfirm(s.approval, this._extension.confirmPill);
        // Expand for questions and approvals; collapse again afterwards unless pinned.
        // A step question with a place on screen is asked by the pill there, not the panel.
        const atStep = Boolean(s.approval && s.approval.kind === 'confirm' && s.approval.at);
        const needsUser = (Boolean(s.approval) && !atStep) || s.state === 'WAITING_FOR_INPUT';
        if (needsUser && !this._expanded)
            this.toggleExpanded(false, true);
        else if (!needsUser && this._autoExpanded && !this._pinned)
            this.toggleExpanded(false, false);
        this._render();
    }

    disconnected() {
        this._extension.confirmPill?.dismiss();
        this._extension.ink?.clearAll();
        Object.assign(this._state, {state: 'DISCONNECTED', message: 'OpenSky is not running. Click to open.',
            approval: null, controls: {}, mic: 'off', controlling: false, partial: ''});
        if (this._autoExpanded)
            this.toggleExpanded(false, false);
        this._render();
    }

    _render() {
        const s = this._state;
        for (const name of Object.keys(LABELS)) {
            this._capsule.remove_style_class_name(`state-${name.toLowerCase()}`);
            this._panel.remove_style_class_name(`state-${name.toLowerCase()}`);
        }
        this._capsule.add_style_class_name(`state-${s.state.toLowerCase()}`);
        this._panel.add_style_class_name(`state-${s.state.toLowerCase()}`);

        let text = s.message || '';
        if (s.approval)
            text = s.approval.title;
        else if (s.mic === 'listening' && s.partial)
            text = `“${s.partial}”`;
        else if (['COMPLETED', 'SPEAKING', 'WAITING_FOR_INPUT'].includes(s.state) && s.response)
            text = s.response; // show the result itself, not just "Task completed"
        this._badge.text = LABELS[s.state] || s.state;
        this._message.text = text;
        const listening = s.mic === 'listening';
        this._wave.setLive(listening);
        this._wave.visible = listening;
        this._micIcon.icon_name = listening ? 'audio-input-microphone-symbolic'
            : s.mic === 'muted' ? 'microphone-sensitivity-muted-symbolic' : 'microphone-disabled-symbolic';
        this._micIcon.remove_style_class_name('mic-live');
        this._micIcon.remove_style_class_name('mic-muted');
        if (listening)
            this._micIcon.add_style_class_name('mic-live');
        else if (s.mic === 'muted')
            this._micIcon.add_style_class_name('mic-muted');
        this._micIcon.visible = s.state !== 'DISCONNECTED';
        this._controlIcon.visible = Boolean(s.controlling) && ['PROCESSING', 'EXECUTING'].includes(s.state);
        this._setPulse(BUSY.has(s.state));

        // Panel
        this._task.value.text = s.task || '';
        this._task.box.visible = Boolean(s.task);
        this._said.value.text = s.partial ? `“${s.partial}”` : s.instruction || '';
        this._said.box.visible = Boolean(s.partial || s.instruction) && s.instruction !== s.task;
        this._live.value.text = s.message || '';
        this._reply.value.text = s.response || '';
        this._reply.box.visible = Boolean(s.response);
        this._approvalBox.visible = Boolean(s.approval);
        if (s.approval) {
            this._approvalTitle.text = s.approval.title;
            this._approvalDetail.text = s.approval.detail || '';
            this._approvalDetail.visible = Boolean(s.approval.detail);
            const options = s.approval.options || [];
            this._approve.visible = options.includes('approve');
            this._reject.visible = options.includes('reject');
            this._cancelApproval.visible = options.includes('cancel');
        }
        this._timeline.destroy_all_children();
        for (const item of (s.timeline || []).slice(-6).reverse()) {
            const line = new St.Label({style_class: 'opensky-timeline-item',
                text: `${clock(item.time)}   ${item.message}`});
            line.clutter_text.ellipsize = Pango.EllipsizeMode.END;
            this._timeline.add_child(line);
        }
        this._timelineTitle.visible = (s.timeline || []).length > 0;
        const controls = s.controls || {};
        const online = s.state !== 'DISCONNECTED';
        this._pauseButton.visible = Boolean(controls.pause);
        this._resumeButton.visible = Boolean(controls.resume);
        this._stopButton.visible = online;
        this._micButton.visible = online;
        this._micButton.child.icon_name = listening ? 'audio-input-microphone-symbolic'
            : 'microphone-disabled-symbolic';
        this._statusWord.text = !online ? 'Not running' : s.state === 'IDLE' ? 'Ready' : LABELS[s.state] || s.state;
        for (const name of Object.keys(LABELS))
            this._statusDot.remove_style_class_name(`state-${name.toLowerCase()}`);
        this._statusDot.add_style_class_name(`state-${s.state.toLowerCase()}`);
        const mode = s.mode || 'drive';
        this._modeRow.visible = online;
        for (const [name, button] of Object.entries(this._modeButtons)) {
            if (name === mode)
                button.add_style_class_name('checked');
            else
                button.remove_style_class_name('checked');
        }
        const talk = this._talkWords();
        this._talkHint.text = talk ? `Hold ${talk} to talk from any app   ·   Instant: “scroll down”` : '';
        this._talkHint.visible = online && Boolean(talk);
        this._askMic.visible = online;
        if (listening)
            this._askMic.add_style_class_name('live');
        else
            this._askMic.remove_style_class_name('live');
        this._live.box.visible = Boolean(s.task) || BUSY.has(s.state);
        this._entry.reactive = online;
        this._entry.hint_text = !online ? 'Open OpenSky to give instructions'
            : s.task && BUSY.has(s.state) ? 'New instruction (replaces the current task)…'
                : mode === 'guide' ? 'Ask OpenSky to show you something…' : 'Ask OpenSky to do something…';
        this._extension.place();
    }

    _setPulse(on) {
        if (on === this._pulse)
            return;
        this._pulse = on;
        this._dot.remove_all_transitions();
        this._dot.opacity = 255;
        if (on) {
            this._dot.ease({opacity: 80, duration: 700, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
                repeatCount: -1, autoReverse: true});
        }
    }

    destroy() {
        this._releaseKeyboard();
        this._dot.remove_all_transitions();
        super.destroy();
    }
});

export default class OpenSkyActivity extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._session = '';
        this._sequence = 0;
        this._connected = false;
        this._everConnected = false;
        this._recentlyLost = false;
        this._userShown = false;
        this._hideTimer = 0;
        this._cancellable = new Gio.Cancellable();
        this._lastWindows = '';
        this._windowsSent = 0;
        this._windowTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 200, () => this._reportWindows());
        this._overlay = new Overlay(this);
        Main.layoutManager.addTopChrome(this._overlay, {trackFullscreen: true});
        // Not chrome: it adds no input region, so it can never take a click.
        this.ink = new InkLayer(null);
        Main.layoutManager.uiGroup.add_child(this.ink);
        this.companion = new Companion();
        Main.layoutManager.uiGroup.add_child(this.companion);
        this.ink._companion = this.companion;
        // The pill takes clicks, so it is chrome; hidden chrome adds no input region.
        this.confirmPill = new ConfirmPill(this);
        Main.layoutManager.addTopChrome(this.confirmPill);

        this._signals = [];
        const watch = (object, signal, callback) => this._signals.push([object, object.connect(signal, callback)]);
        watch(Main.layoutManager, 'monitors-changed', () => this.place());
        watch(Main.layoutManager.panelBox, 'notify::height', () => this.place());
        watch(Main.layoutManager.panelBox, 'notify::visible', () => this.place());
        watch(global.display, 'notify::focus-window', () => {
            if (this._settings.get_string('monitor') !== 'primary')
                this.place();
        });
        watch(this._overlay, 'notify::width', () => this.place());
        watch(this._settings, 'changed::visible', () => this._updateVisible());
        watch(this._settings, 'changed::monitor', () => this.place());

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
                if (this._overlay.visible)
                    this._settings.set_boolean('visible', false);
                else
                    this._show();
            }],
            ['voice-input', () => this.command('voice', '')],
            ['toggle-mic', () => this.command('mic', '')],
            ['toggle-panel', () => {
                this._show();
                this._overlay.toggleExpanded(true, !this._overlay.expanded);
            }],
            ['stop-task', () => this.stop()],
            ['hold-to-talk', () => this._holdToTalk()],
        ];
        for (const [name, callback] of keys) {
            Main.wm.addKeybinding(name, this._settings, Meta.KeyBindingFlags.IGNORE_AUTOREPEAT,
                Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW | Shell.ActionMode.POPUP, callback);
            this._keys.push(name);
        }
        this._updateVisible();
    }

    disable() {
        if (this._windowTimer)
            GLib.source_remove(this._windowTimer);
        this._windowTimer = 0;
        if (this._talkPoll)
            GLib.source_remove(this._talkPoll);
        this._talkPoll = 0;
        for (const name of this._keys || [])
            Main.wm.removeKeybinding(name);
        this._keys = [];
        this._cancellable?.cancel();
        if (this._watch)
            Gio.bus_unwatch_name(this._watch);
        if (this._eventSub)
            Gio.DBus.session.signal_unsubscribe(this._eventSub);
        if (this._hideTimer)
            GLib.source_remove(this._hideTimer);
        if (this._retry)
            GLib.source_remove(this._retry);
        if (this._connected) {
            Gio.DBus.session.call(BUS, PATH, IFACE, 'Unsubscribe', null, null,
                Gio.DBusCallFlags.NO_AUTO_START, 1000, null, null);
        }
        for (const [object, id] of this._signals || [])
            object.disconnect(id);
        this._signals = [];
        this.ink?.destroy();
        this.ink = null;
        this.companion?.destroy();
        this.companion = null;
        if (this.confirmPill) {
            Main.layoutManager.removeChrome(this.confirmPill);
            this.confirmPill.destroy();
        }
        this.confirmPill = null;
        if (this._overlay) {
            Main.layoutManager.removeChrome(this._overlay);
            this._overlay.destroy();
        }
        this._overlay = null;
        this._settings = null;
        this._cancellable = null;
        this._watch = this._eventSub = this._hideTimer = this._retry = 0;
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
            if (!this._overlay)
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
            this._connected = this._everConnected = true;
            this._recentlyLost = false;
            if (this._hideTimer) {
                GLib.source_remove(this._hideTimer);
                this._hideTimer = 0;
            }
            this._overlay.apply(snapshot);
            this._updateVisible();
        });
    }

    _vanished() {
        if (this._retry) {
            GLib.source_remove(this._retry);
            this._retry = 0;
        }
        const was = this._connected;
        this._connected = false;
        this._session = '';
        this._sequence = 0;
        if (!this._overlay)
            return;
        const working = this._overlay.busy;
        this._overlay.disconnected();
        if (was)
            this._userShown = false;   // opening the capsule was for this run of OpenSky only
        // Closed while idle: leave with the app. Gone in the middle of a task: say so first.
        if (was && working) {
            this._recentlyLost = true;
            if (this._hideTimer)
                GLib.source_remove(this._hideTimer);
            this._hideTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 4, () => {
                this._hideTimer = 0;
                this._recentlyLost = false;
                this._updateVisible();
                return GLib.SOURCE_REMOVE;
            });
        }
        this._updateVisible();
    }

    _event(params) {
        if (!this._overlay || !this._connected)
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
        this._overlay.apply(event);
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

    // ---- layout ----------------------------------------------------------------------
    _show() {
        // An explicit request shows the overlay even while OpenSky is not running.
        this._userShown = true;
        if (!this._settings.get_boolean('visible'))
            this._settings.set_boolean('visible', true);
        else
            this._updateVisible();
    }

    _updateVisible() {
        if (!this._overlay)
            return;
        const wanted = this._settings.get_boolean('visible');
        if (!wanted)
            this._userShown = false;
        // While OpenSky is not running, stay hidden unless the user asked to see it.
        const hideOffline = !this._connected && !this._recentlyLost && !this._userShown &&
            this._settings.get_boolean('hide-when-closed');
        this._overlay.visible = wanted && !hideOffline;
        this.place();
    }

    _monitor() {
        const layout = Main.layoutManager;
        const mode = this._settings.get_string('monitor');
        let index = layout.primaryIndex;
        if (mode === 'pointer') {
            const [x, y] = global.get_pointer();
            index = global.display.get_monitor_index_for_rect(new Mtk.Rectangle({x, y, width: 1, height: 1}));
        } else if (mode === 'focused' && global.display.focus_window) {
            index = global.display.focus_window.get_monitor();
        }
        return layout.monitors[index] || layout.primaryMonitor;
    }

    place() {
        const overlay = this._overlay;
        if (!overlay || !overlay.visible)
            return;
        const monitor = this._monitor();
        if (!monitor)
            return;
        const panel = Main.layoutManager.panelBox;
        let top = monitor.y;
        // Sit just below the top bar when it is shown on this monitor.
        if (panel.visible && panel.height > 0 && panel.y <= monitor.y + 1 &&
            panel.x < monitor.x + monitor.width && panel.x + panel.width > monitor.x)
            top += panel.height;
        const [, natural] = overlay.get_preferred_width(-1);
        const width = Math.min(natural, monitor.width - 16);
        overlay.set_position(Math.round(monitor.x + (monitor.width - width) / 2), top + 6);
    }
}
