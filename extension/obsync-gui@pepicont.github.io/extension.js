// Obsync-GUI GNOME Shell extension.
//
// Shows the sync state written by the `obsync` service in
// ~/.local/state/obsync-gui/state.json and triggers its actions through
// `systemctl --user`. It never runs rclone itself and never polls: the state
// file is watched with a Gio.FileMonitor and every command runs asynchronously.

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Graphene from 'gi://Graphene';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import * as ModalDialog from 'resource:///org/gnome/shell/ui/modalDialog.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension, gettext as shellGettext, ngettext as shellNgettext}
    from 'resource:///org/gnome/shell/extensions/extension.js';

const APP_ID = 'io.github.pepicont.ObsyncGUI';
const APP_DIR = 'obsync-gui';
const CARD_WIDTH = 316;
const RUNNING_UNITS = ['obsync@sync.service', 'obsync@confirm-deletes.service', 'obsync@check.service'];

const REMOTE_TYPE_NAMES = {
    drive: 'Google Drive',
    onedrive: 'OneDrive',
    dropbox: 'Dropbox',
    box: 'Box',
    pcloud: 'pCloud',
    mega: 'MEGA',
    s3: 'S3',
    b2: 'Backblaze B2',
    sftp: 'SFTP',
    webdav: 'WebDAV',
    protondrive: 'Proton Drive',
    nextcloud: 'Nextcloud',
};

// ------------------------------------------------------------------ helpers

function fmt(template, ...args) {
    let i = 0;
    return template.replace(/%[sd]/g, () => String(args[i++]));
}

function decode(bytes) {
    return new TextDecoder('utf-8').decode(bytes);
}

function runCommand(argv, cancellable = null) {
    return new Promise(resolve => {
        let proc;
        try {
            proc = Gio.Subprocess.new(argv,
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        } catch (e) {
            resolve({ok: false, stdout: '', stderr: String(e)});
            return;
        }
        proc.communicate_utf8_async(null, cancellable, (p, res) => {
            try {
                const [, stdout, stderr] = p.communicate_utf8_finish(res);
                resolve({ok: p.get_successful(), stdout: stdout ?? '', stderr: stderr ?? ''});
            } catch (e) {
                resolve({ok: false, stdout: '', stderr: String(e)});
            }
        });
    });
}

// ---------------------------------------------------------------- language
// The app lets the user pick a language in Preferences (config.json "language":
// auto | es | en). GNOME's gettext always follows the system, so for es/en the
// extension reads the compiled .mo itself. 'auto' keeps GNOME's gettext.
const Lang = {mode: 'auto', map: null};

function _(msgid) {
    if (Lang.mode === 'en')
        return msgid;
    if (Lang.mode === 'mo')
        return Lang.map.get(msgid)?.[0] || msgid;
    return shellGettext(msgid);
}

function ngettext(msgid, plural, n) {
    if (Lang.mode === 'en')
        return n === 1 ? msgid : plural;
    if (Lang.mode === 'mo') {
        // Spanish and English share the rule "n != 1" (Plural-Forms in po/es.po)
        const forms = Lang.map.get(msgid);
        const text = forms?.[n === 1 ? 0 : 1];
        return text || (n === 1 ? msgid : plural);
    }
    return shellNgettext(msgid, plural, n);
}

/** Parses a GNU .mo file into Map(msgid -> [msgstr, msgstr_plural...]). */
function parseMo(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const magic = view.getUint32(0, true);
    const le = magic === 0x950412de;
    if (!le && view.getUint32(0, false) !== 0x950412de)
        throw new Error('not a .mo file');
    const u32 = off => view.getUint32(off, le);
    const count = u32(8), origTable = u32(12), transTable = u32(16);
    const dec = new TextDecoder('utf-8');
    const str = (table, i) => {
        const len = u32(table + i * 8), off = u32(table + i * 8 + 4);
        return dec.decode(bytes.subarray(off, off + len));
    };
    const map = new Map();
    for (let i = 0; i < count; i++) {
        const id = str(origTable, i).split('\0')[0];
        if (id)
            map.set(id, str(transTable, i).split('\0'));
    }
    return map;
}

function loadBytes(path, cancellable) {
    return new Promise(resolve => {
        Gio.File.new_for_path(path).load_contents_async(cancellable, (f, res) => {
            try {
                resolve(f.load_contents_finish(res)[1]);
            } catch {
                resolve(null);
            }
        });
    });
}

function wantedLanguage(config) {
    const lang = config?.language;
    return lang === 'es' || lang === 'en' ? lang : 'auto';
}

async function applyLanguage(lang, extPath, cancellable) {
    if (lang === 'auto' || lang === 'en') {
        Lang.mode = lang;
        Lang.map = null;
        return;
    }
    const rel = ['locale', lang, 'LC_MESSAGES', 'obsync-gui.mo'];
    for (const base of [extPath, GLib.get_user_data_dir()]) {
        const bytes = await loadBytes(GLib.build_filenamev([base, ...rel]), cancellable);
        if (!bytes)
            continue;
        try {
            Lang.map = parseMo(bytes);
            Lang.mode = 'mo';
            return;
        } catch (e) {
            console.warn(`Obsync-GUI: cannot read ${lang} translation: ${e.message}`);
        }
    }
    Lang.mode = 'auto';  // no translation file: follow the system
    Lang.map = null;
}

function readJson(path, cancellable) {
    return new Promise(resolve => {
        const file = Gio.File.new_for_path(path);
        file.load_contents_async(cancellable, (f, res) => {
            try {
                const [, contents] = f.load_contents_finish(res);
                resolve(JSON.parse(decode(contents)));
            } catch {
                resolve(null);
            }
        });
    });
}

function findProgram(name) {
    return GLib.find_program_in_path(name) ??
        GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', name]);
}

function parseIso(value) {
    if (!value)
        return null;
    try {
        return GLib.DateTime.new_from_iso8601(value, null)?.to_local() ?? null;
    } catch {
        return null;
    }
}

function relativeTime(dt) {
    const minutes = Math.floor(GLib.DateTime.new_now_local().difference(dt) / 60e6);
    if (minutes < 1)
        return _('just now');
    if (minutes < 60)
        return fmt(ngettext('%d min ago', '%d min ago', minutes), minutes);
    const hours = Math.floor(minutes / 60);
    if (hours < 24)
        return fmt(ngettext('%d hour ago', '%d hours ago', hours), hours);
    const days = Math.floor(hours / 24);
    return fmt(ngettext('%d day ago', '%d days ago', days), days);
}

function dayAndTime(dt) {
    const now = GLib.DateTime.new_now_local();
    const time = dt.format('%H:%M');
    if (dt.get_ymd().join() === now.get_ymd().join())
        return fmt(_('today %s'), time);
    if (dt.get_ymd().join() === now.add_days(-1).get_ymd().join())
        return fmt(_('yesterday %s'), time);
    return dt.format('%d/%m %H:%M');
}

function originalName(conflictPath) {
    const base = GLib.path_get_basename(conflictPath);
    return base.replace(/\.conflict\d+(?=\.[^.]+$|$)/, '');
}

function label(text, styleClass, params = {}) {
    const l = new St.Label({text, style_class: styleClass, ...params});
    l.clutter_text.ellipsize = Pango.EllipsizeMode.END;
    return l;
}

function wrappedLabel(text, styleClass, params = {}) {
    const l = new St.Label({text, style_class: styleClass, ...params});
    l.clutter_text.line_wrap = true;
    l.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
    l.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
    return l;
}

function vbox(styleClass, params = {}) {
    return new St.BoxLayout({style_class: styleClass, orientation: Clutter.Orientation.VERTICAL, ...params});
}

function hbox(styleClass, params = {}) {
    return new St.BoxLayout({style_class: styleClass, orientation: Clutter.Orientation.HORIZONTAL, ...params});
}

function row(leftText, rightText, leftClass = 'obsync-row-label', rightClass = 'obsync-row-value') {
    const box = hbox('obsync-row');
    const left = label(leftText, leftClass, {x_expand: true, y_align: Clutter.ActorAlign.CENTER});
    const right = label(rightText, rightClass, {y_align: Clutter.ActorAlign.CENTER});
    box.add_child(left);
    box.add_child(right);
    return {box, left, right};
}

function button(text, kind, onClick, params = {}) {
    const b = new St.Button({
        style_class: `obsync-button obsync-button-${kind}`,
        label: text,
        can_focus: true,
        ...params,
    });
    if (onClick)
        b.connect('clicked', onClick);
    return b;
}

// ------------------------------------------------------------- widgets

/**
 * Run `start` whenever `actor` is shown. Clutter skips animations of actors
 * that are not on screen, so looping animations are (re)started from here,
 * one main-loop iteration after mapping.
 */
function whenMapped(actor, start) {
    let idleId = 0;
    const kick = () => {
        if (idleId)
            return;
        idleId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            idleId = 0;
            if (actor.mapped)
                start();
            return GLib.SOURCE_REMOVE;
        });
    };
    actor.connect('notify::mapped', () => {
        if (actor.mapped)
            kick();
    });
    actor.connect('destroy', () => {
        if (idleId)
            GLib.source_remove(idleId);
        idleId = 0;
    });
    kick();
}

/** Purple crystal with a status mark in the bottom right corner. */
const StatusIcon = GObject.registerClass(
class StatusIcon extends St.Widget {
    _init(gicon, size, markScale = 1) {
        super._init({layout_manager: new Clutter.BinLayout(), width: size + 6, height: size + 4});
        this._scale = markScale;
        this.add_child(new St.Icon({
            gicon, icon_size: size,
            x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER,
        }));
        this._mark = new St.Bin({
            x_align: Clutter.ActorAlign.END, y_align: Clutter.ActorAlign.END,
            x_expand: true, y_expand: true,
        });
        this.add_child(this._mark);
        this._kind = null;
    }

    setKind(kind) {
        if (kind === this._kind)
            return;
        this._kind = kind;
        this._mark.child?.destroy();
        let mark = null;
        if (kind === 'ok' || kind === 'warn') {
            mark = new St.Widget({style_class: `obsync-dot obsync-dot-${kind}`});
        } else if (kind === 'error') {
            mark = new St.Bin({
                style_class: 'obsync-dot-error',
                child: new St.Label({
                    text: '!', style_class: 'obsync-dot-error-label',
                    x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER,
                }),
            });
        } else if (kind === 'busy') {
            mark = new St.DrawingArea({width: 12, height: 12, pivot_point: new Graphene.Point({x: 0.5, y: 0.5})});
            mark.connect('repaint', area => {
                const cr = area.get_context();
                const [w, h] = area.get_surface_size();
                cr.setOperator(Cairo.Operator.CLEAR);
                cr.paint();
                cr.setOperator(Cairo.Operator.OVER);
                cr.setSourceRGBA(0xa7 / 255, 0x8b / 255, 0xfa / 255, 1);
                cr.setLineWidth(2);
                cr.arc(w / 2, h / 2, Math.min(w, h) / 2 - 1.5, 0, 1.5 * Math.PI);
                cr.stroke();
                cr.$dispose();
            });
        }
        if (mark)
            this._mark.child = mark;
        if (kind === 'busy') {
            whenMapped(mark, () => {
                mark.remove_all_transitions();
                mark.rotation_angle_z = 0;
                mark.ease({
                    rotation_angle_z: 360,
                    duration: 1000,
                    mode: Clutter.AnimationMode.LINEAR,
                    repeatCount: -1,
                });
            });
        }
    }
});

/** Progress bar: determinate (0–100) or indeterminate (null). */
const ProgressBar = GObject.registerClass(
class ProgressBar extends St.Widget {
    _init() {
        super._init({
            style_class: 'obsync-trough',
            width: CARD_WIDTH,
            clip_to_allocation: true,
            layout_manager: new Clutter.FixedLayout(),
        });
        this._bar = new St.Widget({style_class: 'obsync-bar', width: CARD_WIDTH});
        this.add_child(this._bar);
        this._indeterminate = false;
        whenMapped(this, () => {
            if (this._indeterminate)
                this._animate();
        });
    }

    _animate() {
        this._bar.remove_all_transitions();
        if (!St.Settings.get().enable_animations) {
            // Animations turned off (accessibility): show a still segment instead
            this._bar.translation_x = (CARD_WIDTH - 90) / 2;
            return;
        }
        this._bar.translation_x = -90;
        this._bar.ease({
            translation_x: CARD_WIDTH,
            duration: 1400,
            mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD,
            repeatCount: -1,
        });
    }

    setValue(percent) {
        if (percent === null || percent === undefined) {
            if (this._indeterminate)
                return;
            this._indeterminate = true;
            this._bar.width = 90;
            this._bar.translation_x = -90;
            if (this.mapped)
                this._animate();
            return;
        }
        if (this._indeterminate) {
            this._indeterminate = false;
            this._bar.remove_all_transitions();
            this._bar.translation_x = 0;
        }
        this._bar.width = Math.max(0, Math.min(CARD_WIDTH, Math.round(CARD_WIDTH * percent / 100)));
    }
});

/** On/off switch with the design's look. */
const Switch = GObject.registerClass({
    Signals: {'toggled': {param_types: [GObject.TYPE_BOOLEAN]}},
}, class ObsyncSwitch extends St.Button {
    _init() {
        super._init({
            style_class: 'obsync-switch',
            can_focus: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._knob = new St.Widget({style_class: 'obsync-switch-knob', y_align: Clutter.ActorAlign.CENTER});
        this.child = new St.Bin({child: this._knob, x_expand: true});
        this.state = false;
        this.connect('clicked', () => {
            this.setState(!this.state);
            this.emit('toggled', this.state);
        });
    }

    setState(on) {
        this.state = Boolean(on);
        if (this.state)
            this.add_style_class_name('obsync-switch-on');
        else
            this.remove_style_class_name('obsync-switch-on');
        this.child.x_align = this.state ? Clutter.ActorAlign.END : Clutter.ActorAlign.START;
        this.child.style = 'padding: 0 3px;';
    }
});

/** The "What Repair does" dialog (design/Estados-modal-reparar.png). */
const RepairInfoDialog = GObject.registerClass(
class RepairInfoDialog extends ModalDialog.ModalDialog {
    _init(gicon) {
        super._init({styleClass: 'obsync-dialog', destroyOnClose: true});
        const content = vbox('obsync-dialog-content');
        const header = hbox('obsync-header');
        header.add_child(new St.Bin({
            style_class: 'obsync-header-icon',
            child: new St.Label({text: 'i', style: 'font-weight: 700; font-size: 18px; color: #ece9f2;'}),
        }));
        header.add_child(label(_('What Repair does'), 'obsync-dialog-title', {y_align: Clutter.ActorAlign.CENTER}));
        content.add_child(header);
        const steps = [
            _('Makes a backup copy of your vault.'),
            _('Simulates and shows you what would change, without touching anything.'),
            _('If you confirm, it merges your computer and the cloud: whatever is only on one side is copied to the other and, if a note differs, the newest one wins.'),
        ];
        steps.forEach((text, i) => {
            const step = hbox('obsync-step');
            step.add_child(new St.Label({text: String(i + 1), style_class: 'obsync-step-number'}));
            step.add_child(wrappedLabel(text, 'obsync-step-text', {x_expand: true}));
            content.add_child(step);
        });
        content.add_child(wrappedLabel(_('Warning: notes you had deleted may reappear.'),
            'obsync-alert obsync-alert-warn'));
        this.contentLayout.add_child(content);
        this.addButton({label: _('Got it'), action: () => this.close(), default: true, key: Clutter.KEY_Escape});
        this._gicon = gicon;
    }
});

// ----------------------------------------------------------- indicator

const ObsyncIndicator = GObject.registerClass(
class ObsyncIndicator extends PanelMenu.Button {
    _init(extension) {
        super._init(0.5, 'Obsync-GUI');
        this._ext = extension;
        this._cancellable = new Gio.Cancellable();
        this._state = null;
        this._config = null;
        this._remoteTypes = null;
        this._autoOn = null;
        this._onChange = false;
        this._nextRunUs = null;
        this._bodyKey = null;
        this._timeouts = new Set();
        this._notified = {estado: null, errorDate: null, conflicts: new Set(), first: true};

        this._statePath = GLib.build_filenamev([GLib.get_user_state_dir(), APP_DIR, 'state.json']);
        this._configPath = GLib.build_filenamev([GLib.get_user_config_dir(), APP_DIR, 'config.json']);
        this._gicon = Gio.FileIcon.new(extension.dir.resolve_relative_path('icons/obsync-icon.svg'));

        this.add_style_class_name('obsync-panel-button');
        this._panelIcon = new StatusIcon(this._gicon, 18);
        this._panelIcon.y_align = Clutter.ActorAlign.CENTER;
        this.add_child(this._panelIcon);

        this.menu.actor.add_style_class_name('obsync-menu');
        this._buildMenu();
        this.menu.connect('open-state-changed', (_m, open) => this._onMenuOpen(open));

        this._watchState();
        this._reload();
        this._loadRemoteTypes();
    }

    // ------------------------------------------------------------ setup

    _buildMenu() {
        const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        item.add_style_class_name('obsync-container');
        this.menu.addMenuItem(item);

        this._card = vbox('obsync-card', {x_expand: true});
        item.add_child(this._card);

        // header
        const header = hbox('obsync-header');
        header.add_child(new St.Bin({
            style_class: 'obsync-header-icon',
            child: new St.Icon({gicon: this._gicon, icon_size: 24}),
        }));
        const titles = vbox(null, {x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        this._title = label(_('Obsidian vault'), 'obsync-title');
        this._subtitle = label('', 'obsync-subtitle');
        titles.add_child(this._title);
        titles.add_child(this._subtitle);
        header.add_child(titles);
        this._badge = label('', 'obsync-badge', {y_align: Clutter.ActorAlign.CENTER});
        header.add_child(this._badge);
        this._card.add_child(header);

        // variable part
        this._body = vbox('obsync-card');
        this._card.add_child(this._body);

        // automatic switch
        const auto = hbox('obsync-auto');
        const autoText = vbox(null, {x_expand: true});
        autoText.add_child(label(_('Automatic'), 'obsync-auto-title'));
        this._autoSubtitle = label('', 'obsync-small');
        autoText.add_child(this._autoSubtitle);
        auto.add_child(autoText);
        this._switch = new Switch();
        this._switch.accessible_name = _('Automatic sync');
        this._switch.connect('toggled', (_s, on) => this._setAuto(on));
        auto.add_child(this._switch);
        this._card.add_child(auto);

        // "sync on change": the alternative to the timer, never both
        const onChange = hbox('obsync-auto');
        const onChangeText = vbox(null, {x_expand: true});
        onChangeText.add_child(label(_('Only when something changes'), 'obsync-auto-title'));
        onChangeText.add_child(label(_('Shortly after you stop editing'), 'obsync-small'));
        onChange.add_child(onChangeText);
        this._changeSwitch = new Switch();
        this._changeSwitch.accessible_name = _('Only when something changes');
        this._changeSwitch.connect('toggled', (_s, on) => this._setOnChange(on));
        onChange.add_child(this._changeSwitch);
        this._card.add_child(onChange);

        this._card.add_child(new St.Widget({style_class: 'obsync-separator', x_expand: true}));

        const links = vbox('obsync-links');
        const link = (text, cb) => {
            const b = new St.Button({
                style_class: 'obsync-link', can_focus: true,
                x_expand: true, x_align: Clutter.ActorAlign.FILL,
                child: new St.Label({text, x_align: Clutter.ActorAlign.START, x_expand: true}),
            });
            b.connect('clicked', () => {
                this.menu.close();
                cb();
            });
            links.add_child(b);
            return b;
        };
        link(_('Open Obsync-GUI'), () => this._openApp());
        link(_('Open vault in Obsidian'), () => this._openInObsidian());
        link(_('View log'), () => this._openApp('log'));
        // shown once there is a configuration to save the choice in (see _update)
        this._hideLink = link(_('Hide this icon'), () => this._hideIcon());
        this._card.add_child(links);
    }

    _watchState() {
        // state.json (written by obsync) and config.json (written by the app:
        // language, interval, vaults...). Both folders are created if missing,
        // so a first-time setup made after login is noticed too.
        this._monitors = [];
        for (const [path, name] of [[this._statePath, 'state.json'], [this._configPath, 'config.json']]) {
            const dir = Gio.File.new_for_path(GLib.path_get_dirname(path));
            try {
                dir.make_directory_with_parents(null);
            } catch {
                // already exists
            }
            const monitor = dir.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, null);
            monitor.connect('changed', (_m, file, other) => {
                const names = [file?.get_basename(), other?.get_basename()];
                if (names.includes(name))
                    this._scheduleReload();
            });
            this._monitors.push(monitor);
        }
    }

    _scheduleReload() {
        if (this._reloadId)
            return;
        this._reloadId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 120, () => {
            this._timeouts.delete(this._reloadId);
            this._reloadId = 0;
            this._reload();
            return GLib.SOURCE_REMOVE;
        });
        this._timeouts.add(this._reloadId);
    }

    async _reload() {
        const [state, config] = await Promise.all([
            readJson(this._statePath, this._cancellable),
            readJson(this._configPath, this._cancellable),
        ]);
        if (this._cancellable.is_cancelled())
            return;
        if (wantedLanguage(config) !== this._ext.language) {
            // texts are set when the menu is built: rebuild it in the new language
            this._ext.restartIndicator();
            return;
        }
        this._state = state;
        this._config = config;
        if (state?.auto_sync !== null && state?.auto_sync !== undefined)
            this._autoOn = state.auto_sync;
        if (typeof state.sync_on_change === 'boolean')
            this._onChange = state.sync_on_change;
        this._update();
        this._maybeNotify();
    }

    async _loadRemoteTypes() {
        const res = await runCommand(['rclone', 'listremotes', '--long'], this._cancellable);
        if (this._cancellable.is_cancelled() || !res.ok)
            return;
        this._remoteTypes = {};
        for (const line of res.stdout.split('\n')) {
            const [name, type] = line.trim().split(/\s+/);
            if (name && type)
                this._remoteTypes[name.replace(/:$/, '')] = type;
        }
        this._update();
    }

    async _refreshTimer() {
        const [enabled, watch, timers] = await Promise.all([
            runCommand(['systemctl', '--user', 'is-enabled', 'obsync.timer'], this._cancellable),
            runCommand(['systemctl', '--user', 'is-enabled', 'obsync-watch.service'], this._cancellable),
            runCommand(['systemctl', '--user', 'list-timers', 'obsync.timer', '--all', '--output=json'],
                this._cancellable),
        ]);
        if (this._cancellable.is_cancelled())
            return;
        // "enabled", "disabled", ... ; empty when systemd could not be reached: keep what we had
        const answer = enabled.stdout.trim();
        if (answer)
            this._autoOn = answer === 'enabled';
        if (watch.stdout.trim())
            this._onChange = watch.stdout.trim() === 'enabled';
        try {
            const next = JSON.parse(timers.stdout)?.[0]?.next;
            this._nextRunUs = next ? Number(next) : null;
        } catch {
            this._nextRunUs = null;
        }
        this._update();
    }

    _onMenuOpen(open) {
        if (open) {
            this._reload();
            this._refreshTimer();
            this._tickId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                this._update();
                return GLib.SOURCE_CONTINUE;
            });
            this._timeouts.add(this._tickId);
        } else if (this._tickId) {
            GLib.source_remove(this._tickId);
            this._timeouts.delete(this._tickId);
            this._tickId = 0;
        }
    }

    // ------------------------------------------------------------ view

    _vault() {
        const cfg = this._config;
        if (!cfg?.vaults?.length)
            return null;
        return cfg.vaults.find(v => v.id === (this._state?.vault ?? cfg.active_vault)) ?? cfg.vaults[0];
    }

    _remoteLabel(vault) {
        if (!vault)
            return _('Not configured');
        const remote = vault.remote ?? '';
        if (remote.startsWith('/'))
            return _('Local folder');
        const name = remote.split(':')[0];
        const type = this._remoteTypes?.[name];
        return REMOTE_TYPE_NAMES[type] ?? remote;
    }

    _visualKind() {
        if (!this._config)
            return 'warn';
        switch (this._state?.estado ?? 'ok') {
        case 'ok': return 'ok';
        case 'sincronizando': return 'busy';
        case 'conflicto':
        case 'sin_conexion':
        case 'confirmar_borrado': return 'warn';
        case 'error':
        case 'necesita_reparar': return 'error';
        default: return 'warn';
        }
    }

    _update() {
        const state = this._state ?? {};
        const vault = this._vault();
        // Hidden, not disabled: notifications keep working.
        this.visible = this._config?.show_icon !== false;
        this._hideLink.visible = Boolean(this._config);
        this._panelIcon.setKind(this._visualKind());
        this._title.text = vault?.name ?? _('Obsidian vault');
        this._subtitle.text = this._remoteLabel(vault);
        this._updateBadge(state);
        this._updateAuto();
        this._updateBody(state, vault);
    }

    _updateBadge(state) {
        const set = (text, kind) => {
            this._badge.text = text;
            this._badge.style_class = `obsync-badge obsync-badge-${kind}`;
        };
        if (!this._config) {
            set(_('Setup'), 'warn');
            return;
        }
        switch (state.estado) {
        case 'sincronizando':
            if (state.accion === 'check')
                set(_('Checking'), 'progress');
            else if (state.fase === 'transfiriendo' && state.porcentaje !== null)
                set(`${state.porcentaje} %`, 'progress');
            else
                set(_('Comparing'), 'progress');
            break;
        case 'conflicto': set(_('Conflict'), 'warn'); break;
        case 'sin_conexion': set(_('Offline'), 'warn'); break;
        case 'confirmar_borrado': set(_('Paused'), 'warn'); break;
        case 'error': set(_('Error'), 'error'); break;
        case 'necesita_reparar': set(_('Stopped'), 'error'); break;
        default: set(_('Synced'), 'ok');
        }
    }

    _updateAuto() {
        this._changeSwitch.setState(this._onChange);
        const minutes = this._config?.interval_min ?? 5;
        if (this._autoOn === null) {
            this._autoSubtitle.text = fmt(ngettext('Every %d minute', 'Every %d minutes', minutes), minutes);
        } else {
            this._switch.setState(this._autoOn);
            this._autoSubtitle.text = this._autoOn
                ? fmt(ngettext('Every %d minute', 'Every %d minutes', minutes), minutes)
                : this._onChange ? _('Off: syncing when you make changes')
                    : _('Off: only when you press Sync now');
        }
    }

    _bodyMode(state) {
        if (!this._config)
            return 'setup';
        if (state.estado === 'sincronizando')
            return `busy:${state.accion}`;
        return state.estado ?? 'ok';
    }

    _updateBody(state, vault) {
        const mode = this._bodyMode(state);
        if (mode !== this._bodyKey) {
            this._bodyKey = mode;
            this._body.destroy_all_children();
            this._refs = {};
            if (mode === 'setup')
                this._buildSetup();
            else if (mode.startsWith('busy:'))
                this._buildBusy(state);
            else if (mode === 'necesita_reparar')
                this._buildRepair();
            else if (mode === 'confirmar_borrado')
                this._buildConfirmDelete();
            else
                this._buildIdle();
        }
        if (mode.startsWith('busy:'))
            this._fillBusy(state);
        else if (mode === 'necesita_reparar')
            this._fillRepair(state);
        else if (mode === 'confirmar_borrado')
            this._fillConfirmDelete(state);
        else if (mode !== 'setup')
            this._fillIdle(state, vault);
    }

    // ---- not configured yet
    _buildSetup() {
        this._body.add_child(wrappedLabel(
            _('Obsync-GUI is not set up yet. Open the app to choose your vault and remote.'),
            'obsync-alert obsync-alert-warn'));
        const buttons = hbox('obsync-buttons');
        buttons.add_child(button(_('Open Obsync-GUI'), 'primary', () => {
            this.menu.close();
            this._openApp();
        }, {x_expand: true}));
        this._body.add_child(buttons);
    }

    // ---- ok / conflict / offline / error
    _buildIdle() {
        const r = this._refs;
        const section = vbox('obsync-section');
        r.last = row(_('Last sync'), '');
        section.add_child(r.last.box);
        r.bar = new ProgressBar();
        r.bar.setValue(100);
        section.add_child(r.bar);
        r.summary = label('', 'obsync-small');
        section.add_child(r.summary);
        this._body.add_child(section);

        r.alert = wrappedLabel('', 'obsync-alert');
        this._body.add_child(r.alert);

        const buttons = hbox('obsync-buttons');
        buttons.add_child(button(_('Sync now'), 'primary', () => this._start('sync'), {x_expand: true}));
        r.second = button(_('Check'), 'secondary', null);
        r.second.connect('clicked', () => {
            if (r.secondAction === 'conflicts') {
                this.menu.close();
                this._openApp('conflicts');
            } else {
                this._start('check');
            }
        });
        buttons.add_child(r.second);
        this._body.add_child(buttons);
    }

    _fillIdle(state, vault) {
        const r = this._refs;
        const last = parseIso(state.ultimo_exito);
        r.last.right.text = last ? `${relativeTime(last)} · ${last.format('%H:%M')}` : _('never');

        let summary = _('No pending changes');
        const check = state.chequeo;
        const checkDate = parseIso(check?.fecha);
        if (check && checkDate && GLib.DateTime.new_now_local().difference(checkDate) < 15 * 60e6) {
            summary = check.iguales
                ? _('Check: computer and cloud are identical')
                : fmt(ngettext('Check: %d difference', 'Check: %d differences', check.diferencias),
                    check.diferencias);
        }
        if (this._autoOn && this._nextRunUs) {
            const mins = Math.max(0, Math.ceil((this._nextRunUs - GLib.get_real_time()) / 60e6));
            summary += ' · ' + (mins <= 0 ? _('next one now')
                : fmt(ngettext('next in %d min', 'next in %d min', mins), mins));
        } else if (this._autoOn === false) {
            summary += ' · ' + (this._onChange ? _('syncs on changes') : _('automatic sync off'));
        }
        r.summary.text = summary;

        r.alert.visible = true;
        r.secondAction = 'check';
        r.second.label = _('Check');
        const conflicts = state.conflictos ?? [];
        const error = state.ultimo_error;
        switch (state.estado) {
        case 'conflicto':
            r.alert.style_class = 'obsync-alert obsync-alert-warn';
            r.alert.text = conflicts.length === 1
                ? fmt(_('“%s” was edited in both places. The other version was kept as %s.'),
                    originalName(conflicts[0]), GLib.path_get_basename(conflicts[0]))
                : fmt(ngettext('There is %d note in conflict.', 'There are %d notes in conflict.',
                    conflicts.length), conflicts.length);
            r.secondAction = 'conflicts';
            r.second.label = _('View');
            break;
        case 'sin_conexion':
            r.alert.style_class = 'obsync-alert obsync-alert-warn';
            r.alert.text = _('No connection to the cloud. It will retry on the next sync; nothing was touched.');
            break;
        case 'error':
            r.alert.style_class = 'obsync-alert obsync-alert-error';
            r.alert.text = error?.codigo === 'borrado_cancelado'
                ? _('You cancelled the mass delete, so sync is paused. Restore the notes, or sync again to be asked once more.')
                : fmt(_('The last sync failed: %s'), error?.mensaje ?? _('unknown error'));
            break;
        default:
            r.alert.visible = false;
        }
    }

    // ---- syncing / checking
    _buildBusy(state) {
        const r = this._refs;
        const section = vbox('obsync-section');
        r.bar = new ProgressBar();
        section.add_child(r.bar);
        r.progress = row('', '', 'obsync-row-label-strong', 'obsync-row-value-muted');
        section.add_child(r.progress.box);
        r.file = label('', 'obsync-small');
        section.add_child(r.file);
        this._body.add_child(section);

        const buttons = hbox('obsync-buttons');
        const busyText = state.accion === 'check' ? _('Checking…')
            : state.accion?.startsWith('repair') ? _('Repairing…') : _('Syncing…');
        buttons.add_child(button(busyText, 'busy', null, {x_expand: true, reactive: false, can_focus: false}));
        if (!state.accion?.startsWith('repair'))
            buttons.add_child(button(_('Cancel'), 'secondary', () => this._cancelRun()));
        this._body.add_child(buttons);
        r.hint = wrappedLabel('', 'obsync-small');
        this._body.add_child(r.hint);
    }

    _fillBusy(state) {
        const r = this._refs;
        const transferring = state.fase === 'transfiriendo' && state.porcentaje !== null &&
            state.accion !== 'check';
        r.bar.setValue(transferring ? state.porcentaje : null);
        const started = parseIso(state.inicio);
        const elapsed = started
            ? Math.max(0, Math.round(GLib.DateTime.new_now_local().difference(started) / 1e6)) : 0;
        const elapsedText = elapsed < 60 ? fmt(_('%d s'), elapsed)
            : fmt(_('%d min %d s'), Math.floor(elapsed / 60), elapsed % 60);
        if (transferring) {
            r.progress.left.text = state.archivos_total
                ? fmt(_('Transferring %d of %d'), Math.min(state.archivos_hechos + 1, state.archivos_total),
                    state.archivos_total)
                : _('Transferring');
            const speed = state.velocidad ? `${GLib.format_size(state.velocidad)}/s · ` : '';
            r.progress.right.text = speed + elapsedText;
            r.file.text = state.archivo_actual ?? '';
            r.file.visible = Boolean(state.archivo_actual);
            r.hint.visible = false;
        } else {
            r.progress.left.text = state.accion === 'check' ? _('Comparing contents')
                : state.fase === 'respaldando' ? _('Backing up the vault') : _('Comparing folders');
            r.progress.right.text = elapsedText;
            r.file.visible = false;
            r.hint.visible = true;
            r.hint.text = _('While comparing folders, the bar moves without a percentage.');
        }
    }

    // ---- needs repair
    _buildRepair() {
        const r = this._refs;
        this._body.add_child(wrappedLabel(
            _('The record of the last sync was lost, so it cannot know what you deleted. Nothing was touched.'),
            'obsync-alert obsync-alert-error'));
        r.last = row(_('Last good sync'), '');
        this._body.add_child(r.last.box);

        const buttons = hbox('obsync-buttons');
        const repairWrap = new St.Widget({layout_manager: new Clutter.BinLayout(), x_expand: true});
        repairWrap.add_child(button(_('Repair…'), 'danger', () => {
            this.menu.close();
            this._openApp('repair');
        }, {x_expand: true}));
        const info = new St.Button({
            style_class: 'obsync-info-badge', label: 'i', can_focus: true,
            accessible_name: _('What Repair does'),
            x_expand: true, y_expand: true,
            x_align: Clutter.ActorAlign.END, y_align: Clutter.ActorAlign.START,
            translation_x: 9, translation_y: -9,
        });
        info.connect('clicked', () => {
            this.menu.close();
            new RepairInfoDialog(this._gicon).open();
        });
        repairWrap.add_child(info);
        buttons.add_child(repairWrap);
        buttons.add_child(button(_('View log'), 'secondary', () => {
            this.menu.close();
            this._openApp('log');
        }));
        this._body.add_child(buttons);
        this._body.add_child(wrappedLabel(_('First it backs up the vault and shows you what would change.'),
            'obsync-small'));
    }

    _fillRepair(state) {
        const last = parseIso(state.ultimo_exito);
        this._refs.last.right.text = last ? dayAndTime(last) : _('never');
    }

    // ---- mass delete confirmation
    _buildConfirmDelete() {
        const r = this._refs;
        const box = vbox('obsync-confirm');
        box.add_child(new St.Icon({
            icon_name: 'dialog-warning-symbolic', style_class: 'obsync-confirm-icon',
            x_align: Clutter.ActorAlign.CENTER,
        }));
        r.title = label('', 'obsync-confirm-title', {x_align: Clutter.ActorAlign.CENTER});
        box.add_child(r.title);
        r.text = wrappedLabel('', 'obsync-row-label', {x_align: Clutter.ActorAlign.CENTER});
        r.text.clutter_text.line_alignment = Pango.Alignment.CENTER;
        box.add_child(r.text);
        const buttons = hbox('obsync-buttons');
        buttons.add_child(button(_('Cancel'), 'secondary', () => this._run(['cancel-deletes']), {x_expand: true}));
        buttons.add_child(button(_('Yes, delete'), 'primary', () => this._start('confirm-deletes'), {x_expand: true}));
        box.add_child(buttons);
        this._body.add_child(box);
    }

    _fillConfirmDelete(state) {
        const p = state.borrado_pendiente ?? {};
        const pct = this._config?.max_delete ?? 25;
        this._refs.title.text = fmt(_('Delete %d of %d notes?'), p.cantidad ?? 0, p.total ?? 0);
        this._refs.text.text = fmt(
            _("It's more than %d %% of the vault. If you didn't do it, cancel: nothing will be touched.")
                .replace('%%', '%'), pct);
    }

    // ------------------------------------------------------------ actions

    _start(action) {
        runCommand(['systemctl', '--user', 'start', '--no-block', `obsync@${action}.service`],
            this._cancellable).then(res => {
            if (!res.ok)
                console.warn(`Obsync-GUI: could not start ${action}: ${res.stderr.trim()}`);
        });
    }

    _cancelRun() {
        runCommand(['systemctl', '--user', 'stop', ...RUNNING_UNITS], this._cancellable);
    }

    _run(args) {
        runCommand([findProgram('obsync'), ...args], this._cancellable).then(() => this._reload());
    }

    async _setOnChange(on) {
        await runCommand([findProgram('obsync'), 'on-change', on ? 'on' : 'off'], this._cancellable);
        if (!this._cancellable.is_cancelled())
            this._refreshTimer();
    }

    async _setAuto(on) {
        await runCommand([findProgram('obsync'), 'auto', on ? 'on' : 'off'], this._cancellable);
        if (!this._cancellable.is_cancelled())
            this._refreshTimer();
    }

    async _hideIcon() {
        const res = await runCommand([findProgram('obsync'), 'icon', 'off'], this._cancellable);
        if (this._cancellable.is_cancelled())
            return;
        if (res.ok) {
            this._notify(_('Top bar icon hidden'),
                _('Turn it back on in Obsync-GUI, under Preferences. Syncing and notifications go on.'),
                'preferences');
        } else {
            this._notify(_('Sync error'), res.stderr.trim(), 'log');
        }
        this._reload();
    }

    _openApp(page = null) {
        const app = findProgram('obsync-gui');
        if (GLib.file_test(app, GLib.FileTest.IS_EXECUTABLE)) {
            runCommand(page ? [app, '--page', page] : [app], this._cancellable);
            return;
        }
        const info = Gio.DesktopAppInfo.new(`${APP_ID}.desktop`);
        if (info) {
            info.launch([], global.create_app_launch_context(0, -1));
            return;
        }
        // App not installed: fall back to something useful
        const dir = page === 'log'
            ? GLib.build_filenamev([GLib.get_user_state_dir(), APP_DIR, 'logs'])
            : this._vault()?.local;
        if (dir)
            this._openUri(Gio.File.new_for_path(dir).get_uri());
    }

    _openInObsidian() {
        const local = this._vault()?.local;
        if (!local)
            return;
        if (Gio.AppInfo.get_default_for_uri_scheme('obsidian'))
            this._openUri(`obsidian://open?path=${encodeURIComponent(local)}`);
        else
            this._openUri(Gio.File.new_for_path(local).get_uri());
    }

    _openUri(uri) {
        try {
            Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1));
        } catch (e) {
            console.warn(`Obsync-GUI: cannot open ${uri}: ${e.message}`);
        }
    }

    // ------------------------------------------------------- notifications

    _maybeNotify() {
        const state = this._state;
        if (!state)
            return;
        const n = this._notified;
        const conflicts = new Set(state.conflictos ?? []);
        const errDate = state.ultimo_error?.fecha ?? null;
        if (n.first) {
            // Do not replay old problems at every login, just remember them
            n.first = false;
            n.estado = state.estado;
            n.errorDate = errDate;
            n.conflicts = conflicts;
            return;
        }

        const fresh = [...conflicts].filter(c => !n.conflicts.has(c));
        if (fresh.length === 1) {
            this._notify(fmt(_('Conflict in %s'), originalName(fresh[0])),
                fmt(_('The other version was saved as %s'), GLib.path_get_basename(fresh[0])), 'conflicts');
        } else if (fresh.length > 1) {
            this._notify(fmt(ngettext('%d note in conflict', '%d notes in conflict', fresh.length), fresh.length),
                _('The other versions were saved with “conflict” in their name.'), 'conflicts');
        }
        n.conflicts = conflicts;

        if (state.estado !== n.estado || errDate !== n.errorDate) {
            if (state.estado === 'necesita_reparar' && n.estado !== 'necesita_reparar') {
                this._notify(_('Sync stopped: it needs a repair'),
                    _('Nothing was touched. Open Obsync-GUI and use Repair.'), 'repair');
            } else if (state.estado === 'confirmar_borrado' && n.estado !== 'confirmar_borrado') {
                const p = state.borrado_pendiente ?? {};
                this._notify(fmt(_('Delete %d of %d notes?'), p.cantidad ?? 0, p.total ?? 0),
                    _('Sync is paused until you confirm or cancel.'), null);
            } else if (state.estado === 'error' && errDate !== n.errorDate &&
                       state.ultimo_error?.codigo !== 'borrado_cancelado') {
                this._notify(_('Sync error'), state.ultimo_error?.mensaje ?? '', 'log');
            }
        }
        if (state.estado !== 'sincronizando') {
            n.estado = state.estado;
            n.errorDate = errDate;
        }
    }

    _notify(title, body, page) {
        if (!this._source) {
            this._source = new MessageTray.Source({title: 'Obsync-GUI', icon: this._gicon});
            this._source.connect('destroy', () => {
                this._source = null;
            });
            Main.messageTray.add(this._source);
        }
        const notification = new MessageTray.Notification({source: this._source, title, body});
        notification.connect('activated', () => {
            if (page || !this.visible)
                this._openApp(page);
            else
                this.menu.open();
        });
        this._source.addNotification(notification);
    }

    // ------------------------------------------------------------ cleanup

    destroy() {
        this._cancellable.cancel();
        for (const id of this._timeouts)
            GLib.source_remove(id);
        this._timeouts.clear();
        for (const monitor of this._monitors ?? [])
            monitor.cancel();
        this._monitors = [];
        this._source?.destroy();
        this._source = null;
        super.destroy();
    }
});

export default class ObsyncExtension extends Extension {
    enable() {
        this.language = 'auto';
        this._cancellable = new Gio.Cancellable();
        this._restartId = 0;
        this._start();
    }

    async _start() {
        const cancellable = this._cancellable;
        const configPath = GLib.build_filenamev([GLib.get_user_config_dir(), APP_DIR, 'config.json']);
        const lang = wantedLanguage(await readJson(configPath, cancellable));
        await applyLanguage(lang, this.path, cancellable);
        if (cancellable.is_cancelled() || this._indicator)
            return;
        this.language = lang;
        this._indicator = new ObsyncIndicator(this);
        Main.panel.addToStatusArea(this.uuid, this._indicator);
    }

    restartIndicator() {
        if (this._restartId)
            return;
        this._restartId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._restartId = 0;
            this._indicator?.destroy();
            this._indicator = null;
            this._start();
            return GLib.SOURCE_REMOVE;
        });
    }

    disable() {
        this._cancellable?.cancel();
        this._cancellable = null;
        if (this._restartId)
            GLib.source_remove(this._restartId);
        this._restartId = 0;
        this._indicator?.destroy();
        this._indicator = null;
        Lang.mode = 'auto';
        Lang.map = null;
    }
}
