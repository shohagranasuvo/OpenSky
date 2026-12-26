// The floating assistant: a 56 px glass circle that grows into a capsule when it has something
// to say, and a popover with the controls. Everything outside the glass is transparent and
// lets clicks through. Nothing is repainted while nothing changes.
import Atk from 'gi://Atk';
import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import Cairo from 'cairo';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

export const SIZE = 56;
const MARGIN = 10;          // closest the circle gets to a screen edge
const PANEL_WIDTH = 344;
const TEXT_MAX = 270;
const BARS = 36;
const DRAG_START = 7;
// Each bar's direction and how many steps it is from the top, down either side.
const SPOKES = Array.from({length: BARS}, (_, i) => {
    const angle = -Math.PI / 2 + i * 2 * Math.PI / BARS;
    return [Math.cos(angle), Math.sin(angle), Math.min(i, BARS - i)];
});

const ACCENT = [129 / 255, 140 / 255, 248 / 255], SKY = [56 / 255, 189 / 255, 248 / 255];
const GREEN = [52 / 255, 211 / 255, 153 / 255], RED = [248 / 255, 113 / 255, 113 / 255];
const GRAY = [148 / 255, 163 / 255, 184 / 255];

export const LABELS = {
    IDLE: 'Ready', LISTENING: 'Listening', PROCESSING: 'Thinking', EXECUTING: 'Working',
    SPEAKING: 'Answer', WAITING_FOR_INPUT: 'Your turn', WAITING_FOR_APPROVAL: 'Needs you',
    PAUSED: 'Paused', COMPLETED: 'Done', ERROR: 'Problem', DISCONNECTED: 'Offline',
};
const BUSY = ['PROCESSING', 'EXECUTING'];

const animated = () => St.Settings.get().enable_animations;
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
const clamp = (v, low, high) => Math.max(low, Math.min(high, v));

// ---- glass -------------------------------------------------------------------------------
// Real frosted glass: a live copy of what is behind, blurred, then cut to a rounded shape.
// GNOME's own background blur can only be a rectangle.
const RoundMask = GObject.registerClass(
class OpenSkyRoundMask extends Shell.GLSLEffect {
    vfunc_build_pipeline() {
        const hook = Shell.SnippetHook?.FRAGMENT ?? Cogl.SnippetHook.FRAGMENT;
        this.add_glsl_snippet(hook, 'uniform vec2 os_size; uniform float os_radius;', `
            vec2 os_p = abs(cogl_tex_coord_in[0].xy * os_size - os_size * 0.5) - (os_size * 0.5 - vec2(os_radius));
            float os_d = length(max(os_p, vec2(0.0))) - os_radius;
            cogl_color_out *= 1.0 - smoothstep(-1.5, -0.5, os_d);`, false);
    }

    shape(width, height, radius) {
        this._size ??= this.get_uniform_location('os_size');
        this._radius ??= this.get_uniform_location('os_radius');
        this.set_uniform_float(this._size, 2, [width, height]);
        this.set_uniform_float(this._radius, 1, [radius]);
    }
});

const Glass = GObject.registerClass(
class OpenSkyGlass extends St.Widget {
    _init(radius, style) {
        super._init({reactive: false, layout_manager: new Clutter.FixedLayout()});
        this._cornerRadius = 0;
        this._maxRadius = radius;
        this._shadow = new St.Widget({style_class: 'opensky-shadow'});
        this._tint = new St.Widget({style_class: `opensky-glass ${style}`});
        this._rim = new St.DrawingArea({reactive: false});
        this._rim.connect('repaint', area => this._drawRim(area));
        this.add_child(this._shadow);
        this._clip = null;
        try {
            this._mask = new RoundMask();
            const clip = new St.Widget({clip_to_allocation: true, layout_manager: new Clutter.FixedLayout()});
            this._blurred = new St.Widget({layout_manager: new Clutter.FixedLayout()});
            this._blurred.add_effect(new Shell.BlurEffect({mode: Shell.BlurMode.ACTOR, radius: 32, brightness: 1}));
            this._behind = new Clutter.Actor();
            this._blurred.add_child(this._behind);
            clip.add_child(this._blurred);
            clip.add_effect(this._mask);
            this.add_child(clip);
            this._clip = clip;
        } catch (error) {
            console.log(`OpenSky: no blur here (${error.message}); using a solid tint.`);
        }
        this.add_child(this._tint);
        this.add_child(this._rim);
        this._watched = [[global.display, global.display.connect('restacked', () => this._copy())],
            [Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => this._copy())]];
        this.connect('notify::mapped', () => this._copy());
        this.connect('destroy', () => this._watched.forEach(([object, id]) => object.disconnect(id)));
        this.setBlur(true);
    }

    // Live copies of the wallpaper and the windows, bottom to top, that follow their originals.
    // Only while this glass is on screen: copied windows cost the compositor a little.
    _copy() {
        if (!this._clip)
            return;
        this._behind.destroy_all_children();
        if (!this.mapped || !this._clip.visible)
            return;
        for (const source of [Main.layoutManager._backgroundGroup, ...global.get_window_actors()]) {
            const copy = new Clutter.Clone({source});
            copy.add_constraint(new Clutter.BindConstraint({source, coordinate: Clutter.BindCoordinate.ALL}));
            source.bind_property('visible', copy, 'visible', GObject.BindingFlags.SYNC_CREATE);
            this._behind.add_child(copy);
        }
    }

    setBlur(on) {
        if (this._clip && this._clip.visible === on && this._blurSet)
            return;
        this._blurSet = true;
        if (this._clip)
            this._clip.visible = on;
        if (on && this._clip)
            this._tint.remove_style_class_name('solid');
        else
            this._tint.add_style_class_name('solid');
        this._copy();
    }

    // Geometry in the parent; (screenX, screenY) is the same corner on the stage.
    shape(x, y, width, height, screenX, screenY) {
        const radius = Math.min(this._maxRadius, height / 2);
        if (radius !== this._cornerRadius) {
            this._cornerRadius = radius;
            for (const part of [this._shadow, this._tint])
                part.style = `border-radius: ${radius}px;`;
        }
        this.set_position(x, y);
        for (const part of [this._shadow, this._tint, this._rim])
            part.set_size(width, height);
        if (this._clip) {
            const pad = 40;     // the blur needs what lies just outside, or its edges go dark
            this._clip.set_size(width, height);
            this._blurred.set_position(-pad, -pad);
            this._blurred.set_size(width + 2 * pad, height + 2 * pad);
            this._behind.set_position(pad - Math.round(screenX), pad - Math.round(screenY));
            this._mask.shape(width, height, this._cornerRadius);
        }
    }

    set light(on) {
        this._light = on;
        this._rim.queue_repaint();
    }

    _drawRim(area) {
        const cr = area.get_context();
        const [w, h] = area.get_surface_size();
        const s = w / Math.max(1, area.width);
        const r = this._cornerRadius * s - .6 * s, i = .6 * s;
        cr.newSubPath();
        cr.arc(w - i - r, i + r, r, -Math.PI / 2, 0);
        cr.arc(w - i - r, h - i - r, r, 0, Math.PI / 2);
        cr.arc(i + r, h - i - r, r, Math.PI / 2, Math.PI);
        cr.arc(i + r, i + r, r, Math.PI, 1.5 * Math.PI);
        cr.closePath();
        const line = new Cairo.LinearGradient(0, 0, w, h);
        const strong = this._light ? .5 : .55;
        line.addColorStopRGBA(0, 1, 1, 1, this._light ? .95 : .34);
        line.addColorStopRGBA(.45, ...ACCENT, strong * .55);
        line.addColorStopRGBA(1, ...SKY, strong);
        cr.setSource(line);
        cr.setLineWidth(1.2 * s);
        cr.stroke();
        cr.$dispose();
    }
});

// ---- the circle's face -------------------------------------------------------------------
// One small canvas for the state drawings. It ticks only while something is still moving.
const Face = GObject.registerClass(
class OpenSkyFace extends St.DrawingArea {
    _init() {
        super._init({reactive: false, width: SIZE, height: SIZE, opacity: 0});
        this.set_pivot_point(.5, .5);
        this.mode = '';
        this.light = false;
        this._bars = new Array(BARS / 2 + 1).fill(0);
        this._goal = new Array(BARS / 2 + 1).fill(0);
        this._level = this._levelGoal = 0;
        this._progress = this._progressGoal = 0;
        this._t = 1;
        this._clock = new Clutter.Timeline({actor: this, duration: 1000, repeat_count: -1});
        this._clock.connect('new-frame', () => this._frame(this._clock.get_delta()));
        this.connect('destroy', () => this._clock.stop());
    }

    show_mode(mode) {
        if (mode === this.mode)
            return;
        const swap = () => {
            this.mode = mode;
            this._t = animated() ? 0 : 1;
            this._bars.fill(0);
            this._goal.fill(0);
            this._level = this._levelGoal = 0;
            if (mode !== 'work')
                this._progress = 0;
            this.queue_repaint();
            this._run();
            this.ease({opacity: mode ? 255 : 0, duration: 180, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        };
        this.remove_all_transitions();
        if (this.mode && this.opacity && animated())
            this.ease({opacity: 0, duration: 90, mode: Clutter.AnimationMode.EASE_IN_QUAD, onComplete: swap});
        else
            swap();
    }

    push(level) {                      // microphone or voice loudness, 0..1
        this._levelGoal = Math.sqrt(clamp(level, 0, 1));
        this._goal.pop();              // the newest sound enters at the top and runs down both sides
        this._goal.unshift(this._levelGoal);
        this._run();
    }

    set progress(value) {
        this._progressGoal = value;
        this._run();
    }

    get running() {
        return this._clock.is_playing();
    }

    _run() {
        if (this.get_stage() && !this._clock.is_playing() && this._frame(0))
            this._clock.start();
    }

    _frame(ms) {
        const near = (now, goal, tau) => {
            const next = animated() ? now + (goal - now) * (1 - Math.exp(-ms / tau)) : goal;
            return Math.abs(goal - next) < .004 ? goal : next;
        };
        let moving = false;
        if (this._t < 1) {
            this._t = Math.min(1, this._t + ms / 420);
            moving = true;
        }
        if (this.mode === 'wave') {
            this._bars = this._bars.map((v, i) => near(v, this._goal[i], v < this._goal[i] ? 45 : 110));
            moving ||= this._bars.some((v, i) => v !== this._goal[i]);
        } else if (this.mode === 'speak') {
            this._level = near(this._level, this._levelGoal, this._level < this._levelGoal ? 50 : 130);
            moving ||= this._level !== this._levelGoal;
        } else if (this.mode === 'work') {
            this._progress = near(this._progress, this._progressGoal, 260);
            moving ||= this._progress !== this._progressGoal;
        }
        this.queue_repaint();
        if (!moving && this._clock.is_playing())
            this._clock.stop();
        return moving;
    }

    vfunc_repaint() {
        const cr = this.get_context();
        const [w] = this.get_surface_size();
        cr.scale(w / SIZE, w / SIZE);
        cr.setLineCap(Cairo.LineCap.ROUND);
        cr.setLineJoin(Cairo.LineJoin.ROUND);
        cr.translate(SIZE / 2, SIZE / 2);
        this[`_${this.mode}`]?.(cr, 1 - Math.pow(1 - this._t, 3));
        cr.$dispose();
    }

    _circle(cr, r, color, alpha, width = 2, from = 0, to = 2 * Math.PI) {
        cr.newSubPath();
        cr.arc(0, 0, r, from, to);
        cr.setSourceRGBA(...color, alpha);
        cr.setLineWidth(width);
        cr.stroke();
    }

    _wave(cr, t) {
        // One path and one gradient for all bars: this runs on every frame while you speak.
        const loud = Math.max(...this._bars) * t;
        const colour = new Cairo.LinearGradient(0, -25, 0, 25);
        colour.addColorStopRGBA(0, ...ACCENT, (.5 + .5 * Math.min(1, loud * 2)) * t);
        colour.addColorStopRGBA(1, ...SKY, (.5 + .5 * Math.min(1, loud * 2)) * t);
        cr.setSource(colour);
        cr.setLineWidth(2);
        for (const [cos, sin, from] of SPOKES) {
            const outer = 17.5 + 8 * this._bars[from] * t;
            cr.moveTo(cos * 16.5, sin * 16.5);
            cr.lineTo(cos * outer, sin * outer);
        }
        cr.stroke();
    }

    _speak(cr, t) {
        const level = this._level;
        this._circle(cr, 15 + 9 * level, SKY, .16 + .30 * level, 2);
        const r = (9.5 + 6.5 * level) * t;
        const fill = new Cairo.LinearGradient(-r, -r, r, r);
        fill.addColorStopRGBA(0, ...ACCENT, 1);
        fill.addColorStopRGBA(1, ...SKY, 1);
        cr.newSubPath();
        cr.arc(0, 0, r, 0, 2 * Math.PI);
        cr.setSource(fill);
        cr.fill();
    }

    _work(cr) {
        this._circle(cr, 24, GRAY, this.light ? .30 : .22, 2.5);
        const pieces = 40, end = this._progress * 2 * Math.PI;
        for (let i = 0; i < pieces && end > .02; i++) {
            const a = -Math.PI / 2 + end * i / pieces;
            this._circle(cr, 24, mix(ACCENT, SKY, i / pieces), 1, 2.5, a, a + end / pieces + .01);
        }
    }

    _done(cr, t) {
        this._circle(cr, 24, GREEN, 1, 2.5, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * Math.min(1, t * 1.25) + .001);
        const points = [[-8.5, .5], [-2.5, 6.5], [9, -6]], drawn = clamp((t - .35) / .65, 0, 1);
        cr.setSourceRGBA(...GREEN, 1);
        cr.setLineWidth(3.2);
        if (!drawn)
            return;
        const first = Math.min(1, drawn / .4), second = clamp((drawn - .4) / .6, 0, 1);
        const at = (a, b, k) => [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
        cr.moveTo(...points[0]);
        cr.lineTo(...at(points[0], points[1], first));
        if (second)
            cr.lineTo(...at(points[1], points[2], second));
        cr.stroke();
    }

    _error(cr, t) {
        this._circle(cr, 24, RED, .85 * t, 2);
        cr.setSourceRGBA(...RED, t);
        cr.setLineWidth(3.2);
        cr.moveTo(0, -8.5);
        cr.lineTo(0, 1.5);
        cr.stroke();
        cr.newSubPath();
        cr.arc(0, 7.5, 2, 0, 2 * Math.PI);
        cr.fill();
    }

    _mute(cr, t) {
        const gray = this.light ? [100 / 255, 116 / 255, 139 / 255] : GRAY;
        cr.setSourceRGBA(...gray, t);
        cr.setLineWidth(2.2);
        cr.newSubPath();               // the microphone
        cr.arc(0, -6.5, 3.9, Math.PI, 0);
        cr.arc(0, -.5, 3.9, 0, Math.PI);
        cr.closePath();
        cr.stroke();
        cr.newSubPath();
        cr.arc(0, -.5, 8, .12 * Math.PI, .88 * Math.PI);
        cr.moveTo(0, 7.5);
        cr.lineTo(0, 11);
        cr.stroke();
        cr.setOperator(Cairo.Operator.CLEAR);
        cr.setLineWidth(5);
        cr.moveTo(-9, -10);
        cr.lineTo(9, 9.5);
        cr.stroke();
        cr.setOperator(Cairo.Operator.OVER);
        cr.setLineWidth(2.2);
        cr.moveTo(-9, -10);
        cr.lineTo(9, 9.5);
        cr.stroke();
    }

    _pause(cr, t) {
        this._circle(cr, 24, GRAY, .5 * t, 2);
        cr.setSourceRGBA(...GRAY, t);
        cr.setLineWidth(4);
        for (const x of [-5, 5]) {
            cr.moveTo(x, -6.5);
            cr.lineTo(x, 6.5);
        }
        cr.stroke();
    }

    _wait(cr, t) {
        this._circle(cr, 24, ACCENT, .9 * t, 2);
        cr.setSourceRGBA(...ACCENT, t);
        for (const x of [-8, 0, 8]) {
            cr.newSubPath();
            cr.arc(x, 0, 2.4, 0, 2 * Math.PI);
            cr.fill();
        }
    }
});

// The thinking ring is drawn once and then only turned, which costs no repaints.
const Comet = GObject.registerClass(
class OpenSkyComet extends St.DrawingArea {
    _init() {
        super._init({reactive: false, width: SIZE, height: SIZE, opacity: 0});
        this.set_pivot_point(.5, .5);
        this._on = '';
    }

    turn(kind) {                       // '', 'think' or 'work'
        if (kind === this._on)
            return;
        this._on = kind;
        this.ease({opacity: kind === 'think' ? 255 : kind ? 120 : 0, duration: 220,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD, onComplete: () => {
                if (!this._on)
                    this.remove_transition('spin');
            }});
        if (!kind || this.get_transition('spin') || !animated())
            return;
        const spin = new Clutter.PropertyTransition({property_name: 'rotation-angle-z', duration: 1150,
            repeat_count: -1, progress_mode: Clutter.AnimationMode.LINEAR});
        spin.set_from(0);
        spin.set_to(360);
        this.add_transition('spin', spin);
    }

    vfunc_repaint() {
        const cr = this.get_context();
        const [w] = this.get_surface_size();
        cr.scale(w / SIZE, w / SIZE);
        cr.translate(SIZE / 2, SIZE / 2);
        const pieces = 72, sweep = 1.62 * Math.PI;
        cr.setLineWidth(2.5);
        for (let i = 0; i < pieces; i++) {
            const k = i / pieces;
            if (i === pieces - 1)
                cr.setLineCap(Cairo.LineCap.ROUND);
            cr.newSubPath();
            cr.arc(0, 0, 24, k * sweep, (k + 1 / pieces) * sweep + (i === pieces - 1 ? 0 : .012));
            cr.setSourceRGBA(...mix(ACCENT, SKY, k), k * k);
            cr.stroke();
        }
        cr.$dispose();
    }
});

// Takes the pointer only inside the rounded shape, so the corners belong to the app below.
const Hit = GObject.registerClass(
class OpenSkyHit extends St.Widget {
    _init() {
        super._init({reactive: true, track_hover: true, can_focus: true, style_class: 'opensky-hit',
            accessible_role: Atk.Role.PUSH_BUTTON ?? Atk.Role.BUTTON, accessible_name: 'OpenSky'});
    }

    vfunc_pick(context) {
        if (!this.should_pick(context))
            return;
        const [w, h] = [this.width, this.height], r = h / 2, box = new Clutter.ActorBox();
        for (let y = 0; y < h; y += 4) {
            const d = Math.abs(y + 2 - r), inset = r - Math.sqrt(Math.max(0, r * r - d * d));
            box.set_origin(inset, y);
            box.set_size(Math.max(0, w - 2 * inset), Math.min(4, h - y));
            this.pick_box(context, box);
        }
    }
});

// ---- the floating assistant --------------------------------------------------------------
export const Orb = GObject.registerClass(
class OpenSkyOrb extends St.Widget {
    _init(extension) {
        super._init({reactive: false, width: SIZE, height: SIZE, visible: false,
            layout_manager: new Clutter.FixedLayout()});
        this._extension = extension;
        this._settings = extension._settings;
        this._width = SIZE;            // of the glass right now; a spring moves it
        this._goal = SIZE;
        this._speed = 0;
        this._swell = this._swellGoal = 0;   // hover and press change the size by a few pixels
        this._left = false;            // which way the capsule grows
        this._wordsWidth = this._wordsY = 0;
        this._steps = 0;
        this._timers = {};
        this._drag = null;
        this._state = {};
        this._speaking = false;

        this._glow = new St.Widget({style_class: 'opensky-glow', opacity: 0, width: SIZE, height: SIZE});
        this._glass = new Glass(SIZE, 'opensky-orb-glass');
        this._text = new St.Widget({clip_to_allocation: true, opacity: 0, layout_manager: new Clutter.FixedLayout()});
        this._words = new St.BoxLayout({style_class: 'opensky-words', orientation: Clutter.Orientation.VERTICAL});
        this._title = new St.Label({style_class: 'opensky-words-title'});
        this._line = new St.Label({style_class: 'opensky-words-line'});
        for (const label of [this._title, this._line]) {
            label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
            this._words.add_child(label);
        }
        this._text.add_child(this._words);
        this._logo = new St.Icon({gicon: Gio.icon_new_for_string(`${extension.path}/opensky.svg`),
            icon_size: 30, width: 30, height: 30});
        this._logo.set_position((SIZE - 30) / 2, (SIZE - 30) / 2);
        this._logo.set_pivot_point(.5, .5);
        this._comet = new Comet();
        this._face = new Face();
        this._hit = new Hit();
        for (const part of [this._glow, this._glass, this._text, this._logo, this._comet, this._face,
            this._hit])
            this.add_child(part);

        this._spring = new Clutter.Timeline({actor: this, duration: 1000, repeat_count: -1});
        this._spring.connect('new-frame', () => this._springFrame(this._spring.get_delta()));
        this._hit.connect('notify::hover', () => this._hover());
        this._hit.connect('button-press-event', (_a, event) => this._press(event));
        this._hit.connect('motion-event', (_a, event) => this._move(event));
        this._hit.connect('button-release-event', (_a, event) => this._release(event));
        this._hit.connect('touch-event', (_a, event) => this._touch(event));
        this._hit.connect('key-press-event', (_a, event) => {
            if (![Clutter.KEY_Return, Clutter.KEY_space, Clutter.KEY_KP_Enter].includes(event.get_key_symbol()))
                return Clutter.EVENT_PROPAGATE;
            this._extension.panel.toggle(true);
            return Clutter.EVENT_STOP;
        });
        this.connect('destroy', () => this._cleanup());
        this._shape();
    }

    _cleanup() {
        this._gone = true;
        for (const name of Object.keys(this._timers))
            this._clear(name);
        this._spring.stop();
        this._drag?.grab?.dismiss();
        this._drag = null;
    }

    _clear(name) {
        if (this._timers[name])
            GLib.source_remove(this._timers[name]);
        delete this._timers[name];
    }

    _after(name, ms, callback) {
        this._clear(name);
        this._timers[name] = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            delete this._timers[name];
            callback();
            return GLib.SOURCE_REMOVE;
        });
    }

    // ---- coming and going ----
    appear() {
        if (this.visible)
            return;
        this.place();
        this.visible = true;
        this.remove_all_transitions();
        this.opacity = 0;
        this._swell = animated() ? -9 : 0;
        this._swellTo(0);
        this.ease({opacity: 255, duration: 220, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
    }

    vanish() {                         // at once: a closed assistant leaves nothing behind
        this.remove_all_transitions();
        this.visible = false;
        for (const name of Object.keys(this._timers))
            this._clear(name);
        this._drag?.grab?.dismiss();
        this._drag = null;
        this._comet.turn('');
        this._face.show_mode('');
        this._goal = this._width = SIZE;
        this._swell = this._swellGoal = 0;
        this._spring.stop();
        this._text.opacity = 0;
        this._hit.reactive = true;
        this._speaking = false;
        this._shape();
    }

    set light(on) {
        this._glass.light = on;
        this._face.light = on;
        if (on)
            this.add_style_class_name('opensky-light');
        else
            this.remove_style_class_name('opensky-light');
        this._face.queue_repaint();
    }

    // ---- place on screen ----
    _monitor(index) {
        const layout = Main.layoutManager;
        return layout.monitors[index] || layout.primaryMonitor;
    }

    // Saved as a share of the free space, so it survives another resolution or monitor.
    place() {
        const [index, fx, fy] = this._settings.get_value('orb-position').deepUnpack();
        const m = this._monitor(index);
        if (!m)
            return;
        const free = {x: m.width - SIZE - 2 * MARGIN, y: m.height - SIZE - 2 * MARGIN};
        this._goTo(m.x + MARGIN + clamp(fx, 0, 1) * free.x, m.y + MARGIN + clamp(fy, 0, 1) * free.y, m);
        this._glass.setBlur(!m.inFullscreen);
    }

    _goTo(x, y, monitor = null) {
        const layout = Main.layoutManager;
        const m = monitor || layout.monitors.find(o => x + SIZE / 2 >= o.x && x + SIZE / 2 < o.x + o.width &&
            y + SIZE / 2 >= o.y && y + SIZE / 2 < o.y + o.height) || this._on || layout.primaryMonitor;
        this._on = m;
        const top = m.index === layout.primaryIndex && layout.panelBox.visible ? layout.panelBox.height : 0;
        this.set_position(Math.round(clamp(x, m.x + MARGIN, m.x + m.width - SIZE - MARGIN)),
            Math.round(clamp(y, m.y + top + 4, m.y + m.height - SIZE - MARGIN)));
        this._left = this.x + SIZE / 2 > m.x + m.width / 2;
        this._shape();
        this._extension.panel?.place();
    }

    _remember() {
        const m = this._on;
        const share = (v, low, free) => free > 0 ? clamp((v - low - MARGIN) / free, 0, 1) : 0;
        this._settings.set_value('orb-position', new GLib.Variant('(idd)', [m.index,
            share(this.x, m.x, m.width - SIZE - 2 * MARGIN), share(this.y, m.y, m.height - SIZE - 2 * MARGIN)]));
    }

    get rect() {
        const x = this._left ? this.x + SIZE - this._width : this.x;
        return {x, y: this.y, width: this._width, height: SIZE};
    }

    // ---- shape: the circle and the capsule are one piece of glass with a moving width ----
    _shape() {
        const w = Math.round(this._width), x = this._left ? SIZE - w : 0;
        const more = this._swell;
        this._glass.shape(x - more, -more, w + 2 * more, SIZE + 2 * more, this.x + x - more, this.y - more);
        this._glow.set_position(x - more, -more);
        this._glow.set_size(w + 2 * more, SIZE + 2 * more);
        this._face.set_scale(1 + more / 28, 1 + more / 28);
        this._comet.set_scale(1 + more / 28, 1 + more / 28);
        this._hit.set_position(x, 0);
        this._hit.set_size(w, SIZE);
        const room = Math.max(0, w - SIZE);
        this._text.set_position(this._left ? x : SIZE, 0);
        this._text.set_size(room, SIZE);
        this._text.visible = room > 1;
        const inner = this._wordsWidth;
        this._words.set_position(this._left ? room - inner : 0, this._wordsY);
    }

    _grow(width) {
        this._goal = width;
        if (Math.abs(width - this._width) < .5)
            return;
        if (!animated()) {
            this._width = width;
            this._shape();
            return;
        }
        this._play();
    }

    _swellTo(pixels) {
        this._swellGoal = pixels;
        if (!animated()) {
            this._swell = 0;
            this._shape();
        } else {
            this._play();
        }
    }

    // While the circle is being destroyed its parts still report hover changes: move no more.
    _play() {
        if (!this._gone && this.get_stage() && !this._spring.is_playing())
            this._spring.start();
    }

    _springFrame(ms) {
        // Slightly under-damped: quick, with one soft settle and no wobble.
        let left = Math.min(64, ms) / 1000;
        while (left > 0) {
            const dt = Math.min(left, .004);
            this._speed += (340 * (this._goal - this._width) - 31 * this._speed) * dt;
            this._width = Math.max(SIZE, this._width + this._speed * dt);
            left -= dt;
        }
        this._swell += (this._swellGoal - this._swell) * (1 - Math.exp(-ms / 55));
        if (Math.abs(this._goal - this._width) < .4 && Math.abs(this._speed) < 6 &&
            Math.abs(this._swellGoal - this._swell) < .03) {
            this._width = this._goal;
            this._swell = this._swellGoal;
            this._speed = 0;
            this._spring.stop();
        }
        this._shape();
    }

    get expanded() {
        return this._goal > SIZE;
    }

    _say(title, line, ms) {            // ms 0: until something else changes it
        if (this._extension.panel?.open || this._drag?.moved || !title)
            return;
        const text = String(line || '').replace(/\s+/g, ' ');
        const fresh = !this.expanded;
        this._title.text = title;
        this._line.text = text;
        this._line.visible = Boolean(text);
        for (const part of [this._words, this._title, this._line])
            part.ensure_style();       // measured before its first paint, so load the fonts now
        const [, a] = this._title.get_preferred_width(-1);
        const [, b] = text ? this._line.get_preferred_width(-1) : [0, 0];
        const inner = Math.ceil(Math.min(TEXT_MAX, Math.max(a, b))) + 24;   // 20 beside the edge, 4 by the circle
        this._wordsWidth = inner;
        this._words.set_style(this._left ? 'padding: 0 4px 0 20px;' : 'padding: 0 20px 0 4px;');
        this._words.set_size(inner, -1);
        const [, height] = this._words.get_preferred_height(inner);
        this._wordsY = Math.round((SIZE - height) / 2);
        this._grow(SIZE + inner);
        this._shape();
        if (fresh)
            this._text.ease({opacity: 255, delay: 70, duration: 170, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        this._clear('collapse');
        if (ms)
            this._after('collapse', ms, () => this._settle());
    }

    collapse() {
        this._clear('collapse');
        if (!this.expanded)
            return;
        this._text.ease({opacity: 0, duration: 110, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        this._grow(SIZE);
    }

    _settle() {                        // the time is up: stay open only for what is still going on
        const s = this._state;
        if (s.partial && s.mic === 'listening' || this._hit.hover && s.state !== 'IDLE')
            this._after('collapse', 900, () => this._settle());
        else
            this.collapse();
    }

    _describe() {
        const s = this._state;
        if (s.approval)
            return [LABELS[s.state], s.approval.title];
        if (s.mic === 'listening' && s.partial)
            return ['Listening', s.partial];
        if (['COMPLETED', 'SPEAKING', 'WAITING_FOR_INPUT'].includes(s.state) && s.response)
            return [LABELS[s.state], s.response];
        return [LABELS[s.state] || '', s.message || ''];
    }

    // ---- hover, press, drag ----
    _hover() {
        const on = this._hit.hover;
        this._glow.ease({opacity: on ? 255 : 0, duration: 200, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        if (!this._drag)
            this._swellTo(on ? 1.5 : 0);
        this._clear('peek');
        // Idle says nothing. A running task answers a moment's hover with what it is doing.
        if (on && this._state.state !== 'IDLE')
            this._after('peek', 320, () => this._say(...this._describe(), 1200));
    }

    _begin(x, y) {
        this._drag = {x, y, ox: this.x, oy: this.y, moved: false, grab: global.stage.grab(this._hit)};
        this._swellTo(-1.5);
    }

    _drift(x, y) {
        const d = this._drag;
        if (!d.moved && Math.hypot(x - d.x, y - d.y) < DRAG_START)
            return;
        if (!d.moved) {
            d.moved = true;
            this._extension.panel.close();
            this.collapse();
            this._swellTo(1.5);
        }
        this._goTo(d.ox + x - d.x, d.oy + y - d.y);
    }

    _end() {
        const d = this._drag;
        this._drag = null;
        d.grab?.dismiss();
        this._swellTo(this._hit.hover ? 1.5 : 0);
        if (d.moved)
            this._remember();
        else
            this._extension.panel.toggle(true);
    }

    _press(event) {
        if (this._drag)
            return Clutter.EVENT_STOP;
        if (event.get_button() === 1)
            this._begin(...event.get_coords());
        else if (event.get_button() === 3)
            this._extension.panel.toggle(true);
        return Clutter.EVENT_STOP;
    }

    _move(event) {
        if (!this._drag)
            return Clutter.EVENT_PROPAGATE;
        this._drift(...event.get_coords());
        return Clutter.EVENT_STOP;
    }

    _release(event) {
        if (!this._drag || event.get_button() !== 1)
            return Clutter.EVENT_PROPAGATE;
        this._end();
        return Clutter.EVENT_STOP;
    }

    _touch(event) {
        const type = event.type();
        if (type === Clutter.EventType.TOUCH_BEGIN && !this._drag)
            this._begin(...event.get_coords());
        else if (type === Clutter.EventType.TOUCH_UPDATE && this._drag)
            this._drift(...event.get_coords());
        else if ((type === Clutter.EventType.TOUCH_END || type === Clutter.EventType.TOUCH_CANCEL) && this._drag)
            this._end();
        return Clutter.EVENT_STOP;
    }

    // OpenSky is about to click here: step aside so the click reaches the app below.
    makeWay(target) {
        const r = this.rect;
        if (target.x < r.x - 6 || target.x > r.x + r.width + 6 || target.y < r.y - 6 || target.y > r.y + r.height + 6)
            return;
        this._hit.reactive = false;
        this.ease({opacity: 60, duration: 80});
        this._after('way', 1500, () => {
            this._hit.reactive = true;
            this.ease({opacity: 255, duration: 200});
        });
    }

    // ---- state ----
    level(value) {
        if (this._state.mic === 'listening')
            this._face.push(value);
    }

    speech(speaking, value) {
        const changed = speaking !== this._speaking;
        this._speaking = speaking;
        if (changed)
            this._draw();
        if (speaking)
            this._face.push(value);
    }

    apply(s, type) {
        const before = this._state;
        this._state = {...s};
        const now = s.state, was = before.state;
        if (type === 'snapshot' || type === 'task.started') {
            this._steps = 0;
            this._working = false;
        }
        if (type === 'action.completed')
            this._steps += 1;
        if (type === 'snapshot')
            this._speaking = Boolean(s.speaking);
        // Steps alternate between acting and checking the screen. That is one "working".
        if (now === 'EXECUTING')
            this._working = true;
        else if (now !== 'PROCESSING')
            this._working = false;
        this._face.progress = 1 - Math.pow(.86, this._steps + (this._working ? .6 : 0));
        if (now !== was && now === 'COMPLETED') {
            this._celebrate = true;
            this._after('done', 2400, () => {
                this._celebrate = false;
                this._draw();
            });
        } else if (now !== 'COMPLETED') {
            this._celebrate = false;
        }
        this._draw();

        const [title, line] = this._describe();
        const reading = clamp(2200 + 45 * line.length, 3200, 8000);
        if (s.approval || ['WAITING_FOR_INPUT', 'WAITING_FOR_APPROVAL'].includes(now))
            this._say(title, line, 0);
        else if (s.mic === 'listening' && s.partial)
            this._say(title, line, 1800);
        else if (type === 'snapshot')
            this.collapse();
        else if (now !== was && ['COMPLETED', 'SPEAKING', 'ERROR', 'PAUSED'].includes(now))
            this._say(title, line, reading);
        else if (type === 'task.started')
            this._say(title, s.task || line, 2600);
        else if (now === 'EXECUTING' && was !== 'EXECUTING' && this._steps === 0)
            this._say(title, line, 2600);
        else if (this.expanded && now !== 'IDLE')
            this._say(title, line, 1600);
        else if (this.expanded)
            this.collapse();
    }

    _draw() {
        const s = this._state, busy = BUSY.includes(s.state);
        let mode = '';
        if (this._speaking)
            mode = 'speak';
        else if (s.state === 'ERROR')
            mode = 'error';
        else if (s.state === 'PAUSED')
            mode = 'pause';
        else if (s.approval || ['WAITING_FOR_INPUT', 'WAITING_FOR_APPROVAL'].includes(s.state))
            mode = 'wait';
        else if (this._celebrate)
            mode = 'done';
        else if (this._working)
            mode = 'work';
        else if (!busy && s.mic === 'listening')
            mode = 'wave';
        const muted = !mode && !busy && s.mic === 'muted';
        if (muted)
            mode = 'mute';
        this._face.show_mode(mode);
        this._comet.turn(mode === 'work' ? 'work' : !mode && busy ? 'think' : '');
        const logo = ['mute', 'speak', 'error', 'pause', 'wait', 'done'].includes(mode) ? 0
            : mode === 'wave' ? .62 : mode === 'work' || busy ? .82 : 1;
        this._logo.ease({opacity: logo ? 255 : 0, scale_x: logo || .6, scale_y: logo || .6, duration: 220,
            mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
        this._hit.accessible_name = `OpenSky: ${muted ? 'microphone muted' : LABELS[s.state] || 'Ready'}`;
    }
});

// ---- the popover -------------------------------------------------------------------------
function clock(seconds) {
    return GLib.DateTime.new_from_unix_local(Math.floor(seconds || 0))?.format('%H:%M') ?? '';
}

export const Panel = GObject.registerClass(
class OpenSkyPanel extends St.Widget {
    _init(extension) {
        super._init({reactive: true, visible: false, layout_manager: new Clutter.FixedLayout(), width: PANEL_WIDTH});
        this._extension = extension;
        this._state = {state: 'IDLE', controls: {}, timeline: []};
        this.open = false;
        this._pinned = this._auto = false;
        this._grab = null;
        this._hintText = '';
        this._glass = new Glass(20, 'opensky-panel-glass');
        this.add_child(this._glass);
        this._box = new St.BoxLayout({style_class: 'opensky-panel', orientation: Clutter.Orientation.VERTICAL,
            width: PANEL_WIDTH});
        this.add_child(this._box);
        this._build();
        this.connect('captured-event', (_a, event) => this._outside(event));
        this.connect('key-press-event', (_a, event) => {
            if (event.get_key_symbol() !== Clutter.KEY_Escape)
                return Clutter.EVENT_PROPAGATE;
            this.close();
            return Clutter.EVENT_STOP;
        });
        this.connect('destroy', () => this._releaseKeyboard());
    }

    _row(style, ...children) {
        const row = new St.BoxLayout({style_class: style});
        children.forEach(child => row.add_child(child));
        this._box.add_child(row);
        return row;
    }

    _label(style, text = '', wrap = false) {
        const label = new St.Label({style_class: style, text, y_align: Clutter.ActorAlign.CENTER});
        label.clutter_text.line_wrap = wrap;
        label.clutter_text.ellipsize = wrap ? Pango.EllipsizeMode.NONE : Pango.EllipsizeMode.END;
        return label;
    }

    _icon(icon, tip, callback, style = '') {
        const button = new St.Button({style_class: `opensky-icon-button ${style}`, can_focus: true,
            track_hover: true, accessible_name: tip, y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({icon_name: icon, icon_size: 16})});
        button.connect('clicked', callback);
        button.connect('notify::hover', () => (this._hint.text = button.hover ? tip : this._hintText));
        return button;
    }

    _button(label, style, callback) {
        const button = new St.Button({label, style_class: `opensky-button ${style}`, can_focus: true,
            track_hover: true, x_expand: true});
        button.connect('clicked', callback);
        return button;
    }

    _field(title) {
        const box = new St.BoxLayout({style_class: 'opensky-field', orientation: Clutter.Orientation.VERTICAL});
        const value = this._label('opensky-field-value', '', true);
        box.add_child(this._label('opensky-field-title', title));
        box.add_child(value);
        this._box.add_child(box);
        return {box, value};
    }

    _build() {
        this._dot = new St.Widget({style_class: 'opensky-dot', y_align: Clutter.ActorAlign.CENTER});
        this._word = this._label('opensky-status');
        const name = this._label('opensky-title', 'OpenSky');
        name.x_expand = true;
        this._hint = this._label('opensky-hint');
        this._hint.x_expand = true;
        this._row('opensky-header', name, this._dot, this._word,
            this._icon('window-close-symbolic', 'Close this panel', () => this.close()));

        // Questions from OpenSky
        this._asks = new St.BoxLayout({style_class: 'opensky-card', orientation: Clutter.Orientation.VERTICAL});
        this._askTitle = this._label('opensky-card-title', '', true);
        this._askDetail = this._label('opensky-card-detail', '', true);
        const choices = new St.BoxLayout({style_class: 'opensky-buttons'});
        this._choices = {approve: this._button('Yes', 'primary', () => this._answer('approve')),
            reject: this._button('No', '', () => this._answer('reject')),
            cancel: this._button('Cancel', '', () => this._answer('cancel'))};
        Object.values(this._choices).forEach(b => choices.add_child(b));
        [this._askTitle, this._askDetail, choices].forEach(child => this._asks.add_child(child));
        this._box.add_child(this._asks);

        this._entry = new St.Entry({style_class: 'opensky-entry', can_focus: true, x_expand: true,
            accessible_name: 'Instruction for OpenSky', y_align: Clutter.ActorAlign.CENTER});
        this._entry.clutter_text.connect('activate', () => this._send());
        this._entry.connect('button-press-event', () => {
            this.focusEntry();
            return Clutter.EVENT_PROPAGATE;
        });
        this._mic = this._icon('audio-input-microphone-symbolic', 'Talk', () => this._command('voice'), 'mic');
        this._row('opensky-ask', this._mic, this._entry,
            this._icon('go-up-symbolic', 'Send', () => this._send(), 'send'));
        this._talk = this._label('opensky-hint');
        this._box.add_child(this._talk);

        this._modes = {};
        for (const [mode, label, tip] of [['drive', 'Drive', 'OpenSky does the task'],
            ['guide', 'Guide', 'OpenSky shows you where, never clicks']]) {
            this._modes[mode] = new St.Button({label, style_class: 'opensky-segment', can_focus: true,
                track_hover: true, x_expand: true, accessible_name: `${label}: ${tip}`});
            this._modes[mode].connect('clicked', () => this._command('mode', mode));
        }
        this._modeRow = this._row('opensky-segments', ...Object.values(this._modes));

        this._task = this._field('Task');
        this._said = this._field('You said');
        this._now = this._field('Now');
        this._reply = this._field('Answer');
        this._recentTitle = this._label('opensky-field-title', 'Recent');
        this._recent = new St.BoxLayout({style_class: 'opensky-recent', orientation: Clutter.Orientation.VERTICAL});
        this._box.add_child(this._recentTitle);
        this._box.add_child(this._recent);

        this._pause = this._icon('media-playback-pause-symbolic', 'Pause task', () => this._command('pause'));
        this._resume = this._icon('media-playback-start-symbolic', 'Resume task', () => this._command('resume'));
        this._stop = this._icon('media-playback-stop-symbolic', 'Stop now', () => this._extension.stop(), 'stop');
        this._row('opensky-controls', this._pause, this._resume, this._stop, this._hint,
            this._icon('view-restore-symbolic', 'Open OpenSky', () => {
                this._command('show');
                this.close();
            }),
            this._icon('system-shutdown-symbolic', 'Quit OpenSky', () => this._command('quit')));
    }

    set light(on) {
        this._glass.light = on;
        if (on)
            this.add_style_class_name('opensky-light');
        else
            this.remove_style_class_name('opensky-light');
    }

    // ---- open, close, place ----
    toggle(byUser, value = null) {
        const next = value === null ? !this.open : value;
        if (byUser)
            this._pinned = next;
        this._auto = !byUser && next;
        if (next)
            this._openUp();
        else
            this.close();
    }

    _openUp() {
        if (this.open)
            return;
        this.open = true;
        this._extension.orb.collapse();
        this._render();
        this.visible = true;
        this.place();
        this.remove_all_transitions();
        this.opacity = 0;
        this.translation_x = this._right ? 10 : -10;
        this.ease({opacity: 255, translation_x: 0, duration: 200, mode: Clutter.AnimationMode.EASE_OUT_CUBIC});
    }

    close(now = false) {
        this._releaseKeyboard();
        this._pinned = this._auto = false;
        if (!this.open && !this.visible)
            return;
        this.open = false;
        this.remove_all_transitions();
        if (now || !animated()) {
            this.visible = false;
            return;
        }
        this.ease({opacity: 0, translation_x: this._right ? 6 : -6, duration: 130, mode: Clutter.AnimationMode.EASE_IN_QUAD,
            onComplete: () => (this.visible = false)});
    }

    place() {
        if (!this.open)
            return;
        const orb = this._extension.orb, m = orb._on || Main.layoutManager.primaryMonitor;
        this._box.set_size(PANEL_WIDTH, -1);   // measure the content, not the last size
        const [, height] = this._box.get_preferred_height(PANEL_WIDTH);
        this._box.set_size(PANEL_WIDTH, height);
        this.set_size(PANEL_WIDTH, height);
        const area = Main.layoutManager.getWorkAreaForMonitor(m.index);
        const right = orb.x + SIZE / 2 > m.x + m.width / 2, gap = 12;
        const x = clamp(right ? orb.x - gap - PANEL_WIDTH : orb.x + SIZE + gap, m.x + 8, m.x + m.width - PANEL_WIDTH - 8);
        const y = clamp(orb.y + SIZE / 2 - height / 2, area.y + 8, Math.max(area.y + 8, area.y + area.height - height - 8));
        this.set_position(Math.round(x), Math.round(y));
        this._right = right;
        this._glass.shape(0, 0, PANEL_WIDTH, height, Math.round(x), Math.round(y));
    }

    // ---- keyboard: held only while the user types here ----
    focusEntry() {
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
        if (this._entry?.clutter_text.has_key_focus())
            global.stage.set_key_focus(null);
    }

    _outside(event) {
        const type = event.type();
        if (!this._grab || type !== Clutter.EventType.BUTTON_PRESS && type !== Clutter.EventType.TOUCH_BEGIN)
            return Clutter.EVENT_PROPAGATE;
        const source = global.stage.get_event_actor(event);
        if (!source || !this.contains(source))
            this.close();
        return Clutter.EVENT_PROPAGATE;
    }

    // ---- actions ----
    _send() {
        const text = this._entry.get_text().trim();
        if (!text)
            return;
        this._command('instruct', text, ok => {
            if (!ok)
                return;
            this._entry.set_text('');
            this.close();              // the circle takes over from here
        });
    }

    _answer(choice) {
        const approval = this._state.approval;
        if (!approval)
            return;
        const buttons = Object.values(this._choices);
        buttons.forEach(b => (b.reactive = false));
        this._command(choice, approval.id, () => buttons.forEach(b => (b.reactive = true)));
    }

    _command(action, argument = '', done = null) {
        this._extension.command(action, argument, (ok, message) => {
            if (message || !ok)
                this._hint.text = this._hintText = message || 'Not available right now.';
            done?.(ok);
        });
    }

    // ---- state ----
    apply(s, type) {
        this._state = s;
        if (type === 'snapshot')
            this._hint.text = this._hintText = '';
        const needsUser = Boolean(s.approval);
        if (needsUser && !this.open)
            this.toggle(false, true);
        else if (!needsUser && this._auto && !this._pinned)
            this.close();
        if (this.open)
            this._render();
    }

    makeWay(target) {
        if (this.open && target.x >= this.x && target.x <= this.x + this.width &&
            target.y >= this.y && target.y <= this.y + this.height)
            this.close(true);
    }

    _render() {
        const s = this._state, controls = s.controls || {}, listening = s.mic === 'listening';
        const busy = BUSY.includes(s.state), mode = s.mode || 'drive';
        this._word.text = listening && s.state === 'IDLE' ? 'Listening' : LABELS[s.state] || '';
        this._dot.style_class = `opensky-dot ${busy || listening ? 'live' : s.state === 'ERROR' ? 'bad'
            : ['PAUSED', 'WAITING_FOR_INPUT', 'WAITING_FOR_APPROVAL'].includes(s.state) ? 'wait' : 'ready'}`;
        this._asks.visible = Boolean(s.approval);
        if (s.approval) {
            this._askTitle.text = s.approval.title;
            this._askDetail.text = s.approval.detail || '';
            this._askDetail.visible = Boolean(s.approval.detail);
            for (const [name, button] of Object.entries(this._choices))
                button.visible = (s.approval.options || []).includes(name);
        }
        const field = (which, text, when = true) => {
            which.value.text = String(text || '').slice(0, 420);
            which.box.visible = Boolean(text) && when;
        };
        field(this._task, s.task);
        field(this._said, s.partial || s.instruction, Boolean(s.partial) || s.instruction !== s.task);
        field(this._now, s.message, busy || s.state === 'PAUSED' || s.state === 'ERROR');
        field(this._reply, s.response);
        this._recent.destroy_all_children();
        const recent = (s.timeline || []).slice(-3).reverse();
        for (const item of recent)
            this._recent.add_child(this._label('opensky-recent-item', `${clock(item.time)}   ${item.message}`));
        this._recentTitle.visible = this._recent.visible = recent.length > 0;
        this._pause.visible = Boolean(controls.pause);
        this._resume.visible = Boolean(controls.resume);
        this._stop.visible = busy || listening || Boolean(controls.stop || controls.resume);
        for (const [name, button] of Object.entries(this._modes)) {
            if (name === mode)
                button.add_style_class_name('checked');
            else
                button.remove_style_class_name('checked');
        }
        const talk = this._extension.talkWords();
        this._talk.text = talk ? `Hold ${talk} to talk from any app` : '';
        this._talk.visible = Boolean(talk);
        if (listening)
            this._mic.add_style_class_name('live');
        else
            this._mic.remove_style_class_name('live');
        this._entry.hint_text = s.task && busy ? 'New instruction (replaces the task)…'
            : mode === 'guide' ? 'Ask OpenSky to show you…' : 'Ask OpenSky to do something…';
        this.place();
    }
});
