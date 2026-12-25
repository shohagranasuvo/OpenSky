// OpenSky Live Activity: a floating capsule at the top centre of the screen.
// It shows only what the OpenSky app reports over its private D-Bus channel.
// Nothing here simulates progress: every state, message and waveform bar comes from an event.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Mtk from 'gi://Mtk';
import Pango from 'gi://Pango';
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
        this._reply = this._field('OpenSky');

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

        this._timelineTitle = new St.Label({style_class: 'opensky-field-title', text: 'Recent activity'});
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
        for (const b of [this._micButton, this._pauseButton, this._resumeButton, this._stopButton, this._hint,
            this._openButton, this._collapseButton])
            controls.add_child(b);
        this._panel.add_child(controls);

        this.connect('captured-event', (_actor, event) => this._outside(event));
        this._render();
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
                'response', 'partial', 'approval'])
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
        // Expand for questions and approvals; collapse again afterwards unless pinned.
        const needsUser = Boolean(s.approval) || s.state === 'WAITING_FOR_INPUT';
        if (needsUser && !this._expanded)
            this.toggleExpanded(false, true);
        else if (!needsUser && this._autoExpanded && !this._pinned)
            this.toggleExpanded(false, false);
        this._render();
    }

    disconnected() {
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
        this._entry.reactive = online;
        this._entry.hint_text = !online ? 'Open OpenSky to give instructions'
            : s.task && BUSY.has(s.state) ? 'New instruction (replaces the current task)…'
                : 'Tell OpenSky what to do…';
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
        this._overlay = new Overlay(this);
        Main.layoutManager.addTopChrome(this._overlay, {trackFullscreen: true});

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
        ];
        for (const [name, callback] of keys) {
            Main.wm.addKeybinding(name, this._settings, Meta.KeyBindingFlags.IGNORE_AUTOREPEAT,
                Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW | Shell.ActionMode.POPUP, callback);
            this._keys.push(name);
        }
        this._updateVisible();
    }

    disable() {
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
        this._overlay.disconnected();
        if (was) {
            // Show "offline" briefly so a crash or exit is visible, then get out of the way.
            this._recentlyLost = true;
            if (this._hideTimer)
                GLib.source_remove(this._hideTimer);
            this._hideTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 6, () => {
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
