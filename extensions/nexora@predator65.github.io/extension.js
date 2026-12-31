/* SPDX-License-Identifier: GPL-3.0-or-later */
'use strict';

const { Clutter, Gio, GLib, GObject, Shell, St } = imports.gi;
const Main = imports.ui.main;
const AppFavorites = imports.ui.appFavorites;
const PanelMenu = imports.ui.panelMenu;
const PopupMenu = imports.ui.popupMenu;
const ExtensionUtils = imports.misc.extensionUtils;
const Me = ExtensionUtils.getCurrentExtension();

function launcher() {
    // A local development installation may supply its own dedicated launcher.
    const config = Gio.File.new_for_path(GLib.build_filenamev([Me.path, 'launcher.json']));
    try {
        const [ok, bytes] = config.load_contents(null);
        if (ok) {
            const value = JSON.parse(imports.byteArray.toString(bytes));
            if (Array.isArray(value.argv) && value.argv.every(item => typeof item === 'string'))
                return value.argv;
        }
    } catch (_) {
        // The Debian package uses the standard system executable.
    }
    return ['/usr/bin/nexora'];
}

class NativeDockHider {
    constructor() {
        this._hidden = new Map();
        this._sources = new Map();
        this._panelLayout = null;
        this._panelOriginal = new Map();
        this._layoutStatePath = GLib.build_filenamev([GLib.get_user_config_dir(), 'Nexora', 'native-panel-layout.json']);
        this._extensionSignal = Main.extensionManager.connect('extension-state-changed', (_, extension) => {
            if (extension.uuid === 'dash-to-panel@jderose9.github.com' && extension.state !== ExtensionUtils.ExtensionState.ENABLED)
                this._restorePanelLayout();
            if (['dash-to-panel@jderose9.github.com', 'dash-to-dock@micxgx.gmail.com'].includes(extension.uuid))
                this.refresh();
        });
        this._monitorSignal = Main.layoutManager.connect('monitors-changed', () => this.refresh());
        this.refresh();
    }

    _watchSource(source, signal) {
        if (!source || this._sources.has(source))
            return;
        this._sources.set(source, source.connect(signal, () => this.refresh()));
    }

    _hideActor(actor) {
        if (!actor || this._hidden.has(actor))
            return;
        const record = { visible: actor.visible, visibilitySignal: 0, destroySignal: 0 };
        record.visibilitySignal = actor.connect('notify::visible', () => {
            if (actor.visible)
                actor.hide();
        });
        record.destroySignal = actor.connect('destroy', () => this._hidden.delete(actor));
        this._hidden.set(actor, record);
        actor.hide();
    }

    _moveSystemPanel() {
        const extension = Main.extensionManager.lookup('dash-to-panel@jderose9.github.com');
        if (this._panelLayout || extension?.state !== ExtensionUtils.ExtensionState.ENABLED)
            return;
        try {
            const source = Gio.SettingsSchemaSource.new_from_directory(
                GLib.build_filenamev([extension.path, 'schemas']), Gio.SettingsSchemaSource.get_default(), false);
            const schema = source.lookup('org.gnome.shell.extensions.dash-to-panel', true);
            if (!schema || !schema.has_key('panel-positions'))
                return;
            this._panelLayout = new Gio.Settings({ settings_schema: schema });
            const positions = JSON.parse(this._panelLayout.get_string('panel-positions'));
            const sizes = JSON.parse(this._panelLayout.get_string('panel-sizes'));
            const elements = JSON.parse(this._panelLayout.get_string('panel-element-positions'));
            const defaultElements = extension.imports.panelPositions.defaults;
            for (const monitor of Main.layoutManager.monitors) {
                positions[monitor.index] = 'TOP';
                sizes[monitor.index] = 30;
                elements[monitor.index] = (elements[monitor.index] || defaultElements).map(element =>
                    ['taskbar', 'showAppsButton', 'desktopButton'].includes(element.element) ? { ...element, visible: false } : element);
            }
            let saved = {};
            try {
                const [ok, contents] = Gio.File.new_for_path(this._layoutStatePath).load_contents(null);
                if (ok)
                    saved = JSON.parse(imports.byteArray.toString(contents));
            } catch (_) { /* First use. */ }
            this._panelLayout.delay();
            const snapshot = {};
            for (const [key, value] of [['panel-element-positions', elements], ['panel-positions', positions], ['panel-sizes', sizes]]) {
                const applied = new GLib.Variant('s', JSON.stringify(value));
                let original = this._panelLayout.get_user_value(key);
                if (saved[key]?.applied === this._panelLayout.get_string(key))
                    original = saved[key].original === null ? null : new GLib.Variant('s', saved[key].original);
                this._panelOriginal.set(key, { original, applied });
                snapshot[key] = { original: original?.deep_unpack() ?? null, applied: applied.deep_unpack() };
            }
            GLib.mkdir_with_parents(GLib.path_get_dirname(this._layoutStatePath), 0o700);
            GLib.file_set_contents(this._layoutStatePath, JSON.stringify(snapshot));
            this._panelLayout.set_value('panel-element-positions', this._panelOriginal.get('panel-element-positions').applied);
            this._panelLayout.apply();
            for (const key of ['panel-positions', 'panel-sizes'])
                this._panelLayout.set_value(key, this._panelOriginal.get(key).applied);
            this._panelLayout.apply();
        } catch (error) {
            log(`Nexora: system bar position could not be changed: ${error.message}`);
        }
    }

    _restorePanelLayout() {
        if (!this._panelLayout)
            return;
        const settings = this._panelLayout;
        this._panelLayout = null;
        settings.delay();
        for (const key of ['panel-positions', 'panel-sizes', 'panel-element-positions']) {
            const record = this._panelOriginal.get(key);
            if (!record || !settings.get_value(key).equal(record.applied))
                continue;
            if (record.original === null)
                settings.reset(key);
            else
                settings.set_value(key, record.original);
            if (key === 'panel-sizes')
                settings.apply();
        }
        this._panelOriginal.clear();
        settings.apply();
        try { Gio.File.new_for_path(this._layoutStatePath).delete(null); } catch (_) { /* Already removed. */ }
    }

    refresh() {
        this._moveSystemPanel();
        const panel = global.dashToPanel;
        if (panel) {
            this._watchSource(panel, 'panels-created');
            for (const item of panel.panels || []) {
                if (!this._panelOriginal.has('panel-element-positions')) {
                    this._hideActor(item.taskbar?.actor);
                    this._hideActor(item.showAppsIconWrapper?.realShowAppsIcon);
                }
            }
        }
        const dockExtension = Main.extensionManager.lookup('dash-to-dock@micxgx.gmail.com');
        if (dockExtension?.state === ExtensionUtils.ExtensionState.ENABLED) {
            const manager = dockExtension.imports?.extension?.dockManager;
            if (manager) {
                this._watchSource(manager, 'docks-ready');
                for (const dock of manager._allDocks || [])
                    this._hideActor(dock);
            }
        }
    }

    destroy() {
        Main.extensionManager.disconnect(this._extensionSignal);
        Main.layoutManager.disconnect(this._monitorSignal);
        for (const [source, signal] of this._sources) {
            try { source.disconnect(signal); } catch (_) { /* Source was already destroyed. */ }
        }
        this._sources.clear();
        for (const [actor, record] of this._hidden) {
            actor.disconnect(record.visibilitySignal);
            actor.disconnect(record.destroySignal);
            actor.visible = record.visible;
        }
        this._hidden.clear();
        this._restorePanelLayout();
    }
}

class NexoraDock {
    constructor(run) {
        this._run = run;
        this._appSystem = Shell.AppSystem.get_default();
        this._favorites = AppFavorites.getAppFavorites();
        this._connections = [];
        this._idle = 0;
        this._nativeDock = new NativeDockHider();
        this.actor = new St.BoxLayout({ style_class: 'nexora-floating-dock', reactive: true });
        this.actor.set_pivot_point(0.5, 1);
        if (Shell.BlurEffect && Shell.BlurMode) {
            try {
                this.actor.add_effect_with_name('nexora-dock-glass',
                    new Shell.BlurEffect({ mode: Shell.BlurMode.BACKGROUND, sigma: 16, brightness: 0.98 }));
            } catch (_) {
                // The translucent gradient remains available without compositor blur.
            }
        }
        Main.layoutManager.addChrome(this.actor, { affectsStruts: false, trackFullscreen: true });
        this._connect(this._favorites, 'changed', () => this._queueRebuild());
        this._connect(this._appSystem, 'app-state-changed', () => this._queueRebuild());
        this._connect(this._appSystem, 'installed-changed', () => this._queueRebuild());
        this._connect(Main.layoutManager, 'monitors-changed', () => this._queueRebuild());
        this._connect(global.display, 'workareas-changed', () => this._position());
        this._connect(Main.overview, 'showing', () => this.actor.hide());
        this._connect(Main.overview, 'hidden', () => this.actor.show());
        this._rebuild();
        this._animateIn();
    }

    _connect(object, signal, callback) {
        this._connections.push([object, object.connect(signal, callback)]);
    }

    _queueRebuild() {
        if (this._idle)
            return;
        this._idle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._idle = 0;
            this._rebuild();
            return GLib.SOURCE_REMOVE;
        });
    }

    _button(icon, label, action, running = false) {
        const box = new St.BoxLayout({ vertical: true, style_class: 'nexora-dock-tile' });
        const iconHolder = new St.Bin({ child: icon, x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER });
        iconHolder.set_pivot_point(0.5, 1.0);
        box.add_child(iconHolder);
        box.add_child(new St.Widget({ style_class: running ? 'nexora-dock-dot active' : 'nexora-dock-dot', x_align: Clutter.ActorAlign.CENTER }));
        const button = new St.Button({ child: box, style_class: 'nexora-dock-button', accessible_name: label, can_focus: true, track_hover: true });
        button.connect('clicked', action);
        button.connect('notify::hover', () => {
            const active = button.hover;
            iconHolder.remove_all_transitions();
            if (St.Settings.get().enable_animations) {
                iconHolder.ease({ scale_x: active ? 1.16 : 1, scale_y: active ? 1.16 : 1,
                    translation_y: active ? -4 : 0, duration: 170, mode: Clutter.AnimationMode.EASE_OUT_QUART });
            } else {
                iconHolder.set_scale(1, 1);
                iconHolder.translation_y = 0;
            }
        });
        return button;
    }

    _rebuild() {
        this.actor.destroy_all_children();
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const iconSize = monitor.width < 800 ? 35 : 43;
        const maximum = Math.max(3, Math.min(13, Math.floor((monitor.width - 100) / (iconSize + 17)) - 2));
        const apps = [];
        const included = new Set();
        for (const app of [...this._favorites.getFavorites(), ...this._appSystem.get_running()]) {
            if (apps.length >= maximum)
                break;
            if (!included.has(app.get_id())) {
                included.add(app.get_id());
                apps.push(app);
            }
        }
        const overviewIcon = new St.Icon({ icon_name: 'view-app-grid-symbolic', icon_size: iconSize - 5, style_class: 'nexora-dock-grid' });
        this.actor.add_child(this._button(overviewIcon, 'Uygulamalar', () => Main.overview.showApps()));
        for (const app of apps) {
            const running = app.get_state() !== Shell.AppState.STOPPED;
            this.actor.add_child(this._button(app.create_icon_texture(iconSize), app.get_name(), () => app.activate(), running));
        }
        this.actor.add_child(new St.Widget({ style_class: 'nexora-dock-separator', y_expand: true }));
        const nexoraIcon = new St.Icon({ icon_name: 'utilities-terminal-symbolic', icon_size: iconSize - 5, style_class: 'nexora-dock-brand' });
        this.actor.add_child(this._button(nexoraIcon, 'Nexora konsolu', () => this._run(['console'])));
        this._position();
    }

    _position() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        const [, width] = this.actor.get_preferred_width(-1);
        const [, height] = this.actor.get_preferred_height(width);
        this.actor.set_position(Math.round(area.x + (area.width - width) / 2), Math.round(area.y + area.height - height - 12));
    }

    _animateIn() {
        if (!St.Settings.get().enable_animations)
            return;
        this.actor.opacity = 0;
        this.actor.translation_y = 12;
        this.actor.set_scale(0.96, 0.96);
        this.actor.ease({ opacity: 255, translation_y: 0, scale_x: 1, scale_y: 1,
            duration: 260, mode: Clutter.AnimationMode.EASE_OUT_QUART });
    }

    destroy() {
        if (this._idle)
            GLib.source_remove(this._idle);
        for (const [object, signal] of this._connections)
            object.disconnect(signal);
        Main.layoutManager.removeChrome(this.actor);
        this.actor.destroy();
        this._nativeDock.destroy();
    }
}

const NexoraButton = GObject.registerClass(
class NexoraButton extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Nexora');
        this._disposed = false;
        this._launcher = launcher();
        this._statusRequest = null;
        this._blur = null;
        this._panelGlass = false;
        this._dock = null;
        this._panelSettings = null;
        this._previousPanelValues = new Map();
        this._extensionStateId = Main.extensionManager.connect('extension-state-changed', (_, extension) => {
            if (extension.uuid === 'dash-to-panel@jderose9.github.com' && this._panelGlass) {
                if (extension.state === ExtensionUtils.ExtensionState.ENABLED) {
                    Main.panel.add_style_class_name('nexora-glass-panel');
                    this._applyDashPanelGlass(extension);
                } else {
                    this._restoreDashPanelGlass();
                }
            }
        });
        this._createPanelButton();
        this._createMenu();
        this._openId = this.menu.connect('open-state-changed', (_, opened) => {
            if (opened) {
                this._animateOpen();
                this._refreshStatus();
            } else {
                this._removeBlur();
            }
        });
    }

    _createPanelButton() {
        const badge = new St.BoxLayout({ style_class: 'nexora-panel-badge' });
        const mark = new St.Label({ text: '◈', style_class: 'nexora-panel-mark', y_align: Clutter.ActorAlign.CENTER });
        const label = new St.Label({ text: 'Nexora', y_align: Clutter.ActorAlign.CENTER });
        badge.add_child(mark);
        badge.add_child(label);
        this.add_child(badge);
    }

    _createMenu() {
        this.menu.actor.add_style_class_name('nexora-native-menu');
        this.menu.box.add_style_class_name('nexora-menu-box');
        const header = new PopupMenu.PopupBaseMenuItem({ reactive: false, can_focus: false });
        const titleBox = new St.BoxLayout({ vertical: true, x_expand: true });
        titleBox.add_child(new St.Label({ text: 'Nexora', style_class: 'nexora-menu-title' }));
        this._status = new St.Label({ text: 'Bağlantı kontrol ediliyor…', style_class: 'nexora-status' });
        titleBox.add_child(this._status);
        header.add_child(titleBox);
        this.menu.addMenuItem(header);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addAction('Dinamik adayı aç', 'media-playback-start-symbolic', ['open']);
        this._addAction('Konsol', 'utilities-terminal-symbolic', ['console']);
        this._addAction('25 dakika odaklan', 'alarm-symbolic', ['timer', '--minutes', '25']);
        this._addAction('Odak zamanını durdur', 'media-playback-stop-symbolic', ['stop']);
        this._glassToggle = new PopupMenu.PopupSwitchMenuItem('Cam görev çubuğu', true);
        this._glassToggle.connect('toggled', (_, enabled) => this._setPanelGlass(enabled));
        this.menu.addMenuItem(this._glassToggle);
        this._dockToggle = new PopupMenu.PopupSwitchMenuItem('Yüzen uygulama çubuğu', true);
        this._dockToggle.connect('toggled', (_, enabled) => this._setDock(enabled));
        this.menu.addMenuItem(this._dockToggle);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addAction('Adayı kapat', 'window-close-symbolic', ['quit']);
    }

    _setDock(enabled) {
        if (enabled && !this._dock)
            this._dock = new NexoraDock(args => this._run(args));
        else if (!enabled && this._dock) {
            this._dock.destroy();
            this._dock = null;
        }
    }

    _setPanelGlass(enabled) {
        if (enabled === this._panelGlass)
            return;
        this._panelGlass = enabled;
        if (!enabled) {
            Main.panel.remove_style_class_name('nexora-glass-panel');
            this._restoreDashPanelGlass();
            return;
        }
        Main.panel.add_style_class_name('nexora-glass-panel');
        const dashPanel = Main.extensionManager.lookup('dash-to-panel@jderose9.github.com');
        if (dashPanel?.state === ExtensionUtils.ExtensionState.ENABLED)
            this._applyDashPanelGlass(dashPanel);
    }

    _restoreDashPanelGlass() {
        if (this._panelSettings) {
            this._panelSettings.delay();
            for (const [key, values] of this._previousPanelValues) {
                // Keep changes the user made while the theme was active.
                if (!this._panelSettings.get_value(key).equal(values.applied))
                    continue;
                if (values.original === null)
                    this._panelSettings.reset(key);
                else
                    this._panelSettings.set_value(key, values.original);
            }
            this._panelSettings.apply();
        }
        this._previousPanelValues.clear();
        this._panelSettings = null;
    }

    _applyDashPanelGlass(dashPanel) {
        if (this._panelSettings)
            return;
        try {
            const source = Gio.SettingsSchemaSource.new_from_directory(
                GLib.build_filenamev([dashPanel.path, 'schemas']), Gio.SettingsSchemaSource.get_default(), false);
            const schema = source.lookup('org.gnome.shell.extensions.dash-to-panel', true);
            if (!schema)
                return;
            this._panelSettings = new Gio.Settings({ settings_schema: schema });
            const theme = {
                'trans-use-custom-bg': ['b', true], 'trans-bg-color': ['s', '#6584ac'],
                'trans-use-custom-opacity': ['b', true], 'trans-panel-opacity': ['d', 0.18],
                'trans-use-dynamic-opacity': ['b', true], 'trans-dynamic-anim-target': ['d', 0.62],
                'trans-dynamic-anim-time': ['i', 280], 'trans-use-custom-gradient': ['b', true],
                'trans-gradient-top-color': ['s', '#b3d2ff'], 'trans-gradient-top-opacity': ['d', 0.17],
                'trans-gradient-bottom-color': ['s', '#0c182b'], 'trans-gradient-bottom-opacity': ['d', 0.12],
            };
            this._panelSettings.delay();
            for (const [key, [type, value]] of Object.entries(theme)) {
                if (!schema.has_key(key))
                    continue;
                const applied = new GLib.Variant(type, value);
                this._previousPanelValues.set(key, { original: this._panelSettings.get_user_value(key), applied });
                this._panelSettings.set_value(key, applied);
            }
            this._panelSettings.apply();
        } catch (error) {
            log(`Nexora: panel glass preference could not be applied: ${error.message}`);
        }
    }

    _addAction(label, icon, args) {
        const item = new PopupMenu.PopupImageMenuItem(label, icon);
        item.actor.add_style_class_name('nexora-menu-action');
        item.connect('activate', () => this._run(args));
        this.menu.addMenuItem(item);
    }

    _run(args) {
        try {
            Gio.Subprocess.new([...this._launcher, ...args], Gio.SubprocessFlags.NONE);
        } catch (error) {
            Main.notify('Nexora', `Başlatılamadı: ${error.message}`);
        }
    }

    _refreshStatus() {
        if (this._statusRequest)
            this._statusRequest.cancel();
        const request = new Gio.Cancellable();
        this._statusRequest = request;
        this._status.set_text('Durum kontrol ediliyor…');
        try {
            const process = Gio.Subprocess.new([...this._launcher, 'status'],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
            process.communicate_utf8_async(null, request, (source, result) => {
                if (this._disposed || request.is_cancelled())
                    return;
                try {
                    const [, stdout] = source.communicate_utf8_finish(result);
                    if (!source.get_successful()) {
                        this._status.set_text('Ada kapalı');
                        return;
                    }
                    const status = JSON.parse(stdout);
                    let text = status.console && status.expanded ? 'Konsol açık' : 'Ada etkin';
                    if (status.timer_seconds > 0) {
                        const minutes = Math.floor(status.timer_seconds / 60);
                        const seconds = String(status.timer_seconds % 60).padStart(2, '0');
                        text += `  ·  ${minutes}:${seconds}`;
                    }
                    this._status.set_text(text);
                } catch (_) {
                    this._status.set_text('Ada kapalı');
                }
            });
        } catch (_) {
            this._status.set_text('Nexora kurulu değil');
        }
    }

    _animateOpen() {
        const box = this.menu.box;
        box.remove_all_transitions();
        if (!this._blur && Shell.BlurEffect && Shell.BlurMode) {
            try {
                this._blur = new Shell.BlurEffect({ mode: Shell.BlurMode.BACKGROUND, sigma: 19, brightness: 0.98 });
                box.add_effect_with_name('nexora-glass', this._blur);
            } catch (_) {
                this._blur = null;
            }
        }
        // GNOME's animation preference also applies to our brief content transition.
        if (!St.Settings.get().enable_animations) {
            box.opacity = 255;
            box.set_scale(1, 1);
            return;
        }
        box.set_pivot_point(0.5, 0.0);
        box.opacity = 0;
        box.set_scale(0.92, 0.94);
        box.ease({ opacity: 255, scale_x: 1, scale_y: 1, duration: 240, mode: Clutter.AnimationMode.EASE_OUT_QUART });
    }

    _removeBlur() {
        const box = this.menu.box;
        box.remove_all_transitions();
        box.opacity = 255;
        box.set_scale(1, 1);
        if (this._blur) {
            box.remove_effect(this._blur);
            this._blur = null;
        }
    }

    destroy() {
        this._disposed = true;
        if (this._statusRequest)
            this._statusRequest.cancel();
        if (this._openId)
            this.menu.disconnect(this._openId);
        this._removeBlur();
        Main.extensionManager.disconnect(this._extensionStateId);
        this._setPanelGlass(false);
        this._setDock(false);
        super.destroy();
    }
});

let indicator;

function init() {}

function enable() {
    indicator = new NexoraButton();
    Main.panel.addToStatusArea('nexora', indicator, 0, 'right');
    indicator._setPanelGlass(true);
    indicator._setDock(true);
}

function disable() {
    if (indicator) {
        indicator.destroy();
        indicator = null;
    }
}
