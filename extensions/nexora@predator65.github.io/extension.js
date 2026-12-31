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
        this._restorePreviousLayout();
        this._extensionSignal = Main.extensionManager.connect('extension-state-changed', (_, extension) => {
            if (extension.uuid === 'dash-to-panel@jderose9.github.com' && extension.state === ExtensionUtils.ExtensionState.ENABLED)
                this._restorePreviousLayout();
            if (['dash-to-panel@jderose9.github.com', 'dash-to-dock@micxgx.gmail.com'].includes(extension.uuid))
                this.refresh();
        });
        this._monitorSignal = Main.layoutManager.connect('monitors-changed', () => this.refresh());
        this.refresh();
    }

    _restorePreviousLayout() {
        // Migrate the reversible settings saved by Nexora 0.4.2. The native
        // panel will now stay in its original position and simply be hidden.
        const state = Gio.File.new_for_path(GLib.build_filenamev([
            GLib.get_user_config_dir(), 'Nexora', 'native-panel-layout.json']));
        if (!state.query_exists(null))
            return;
        const extension = Main.extensionManager.lookup('dash-to-panel@jderose9.github.com');
        if (!extension)
            return;
        try {
            const [ok, raw] = state.load_contents(null);
            if (!ok)
                return;
            const snapshot = JSON.parse(imports.byteArray.toString(raw));
            const source = Gio.SettingsSchemaSource.new_from_directory(
                GLib.build_filenamev([extension.path, 'schemas']), Gio.SettingsSchemaSource.get_default(), false);
            const settings = new Gio.Settings({ settings_schema: source.lookup('org.gnome.shell.extensions.dash-to-panel', true) });
            settings.delay();
            for (const key of ['panel-positions', 'panel-sizes', 'panel-element-positions']) {
                const record = snapshot[key];
                if (!record || settings.get_string(key) !== record.applied)
                    continue;
                if (record.original === null)
                    settings.reset(key);
                else
                    settings.set_string(key, record.original);
                if (key === 'panel-sizes')
                    settings.apply();
            }
            settings.apply();
            state.delete(null);
        } catch (error) {
            log(`Nexora: previous native panel layout could not be restored: ${error.message}`);
        }
    }

    _watchSource(source, signal) {
        if (!source || this._sources.has(source))
            return;
        this._sources.set(source, source.connect(signal, () => this.refresh()));
    }

    _hideActor(actor) {
        if (!actor)
            return;
        let record = this._hidden.get(actor);
        if (!record) {
            record = { visible: actor.visible, tracking: null };
            record.visibilitySignal = actor.connect('notify::visible', () => {
                if (actor.visible)
                    actor.hide();
            });
            record.destroySignal = actor.connect('destroy', () => this._hidden.delete(actor));
            this._hidden.set(actor, record);
        }
        // GNOME reserves struts even for hidden chrome. Remove that reservation
        // while keeping the actor registered so the native panel can restore.
        const layout = Main.layoutManager;
        const index = layout._findActor(actor);
        if (index >= 0) {
            const tracked = layout._trackedActors[index];
            if (record.tracking !== tracked) {
                record.tracking = tracked;
                record.affectsStruts = tracked.affectsStruts;
                record.affectsInputRegion = tracked.affectsInputRegion;
            }
            tracked.affectsStruts = false;
            tracked.affectsInputRegion = false;
        }
        actor.hide();
    }

    refresh() {
        // Hide the complete GNOME panel, including its background and tray.
        this._hideActor(Main.layoutManager.panelBox);
        const panel = global.dashToPanel;
        if (panel) {
            this._watchSource(panel, 'panels-created');
            for (const item of panel.panels || [])
                this._hideActor(item.panelBox);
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
        Main.layoutManager._queueUpdateRegions();
    }

    destroy() {
        Main.extensionManager.disconnect(this._extensionSignal);
        Main.layoutManager.disconnect(this._monitorSignal);
        for (const [source, signal] of this._sources) {
            try { source.disconnect(signal); } catch (_) { /* Source was already destroyed. */ }
        }
        this._sources.clear();
        const layout = Main.layoutManager;
        for (const [actor, record] of this._hidden) {
            actor.disconnect(record.visibilitySignal);
            actor.disconnect(record.destroySignal);
            const index = layout._findActor(actor);
            if (index >= 0 && layout._trackedActors[index] === record.tracking) {
                record.tracking.affectsStruts = record.affectsStruts;
                record.tracking.affectsInputRegion = record.affectsInputRegion;
            }
            actor.visible = record.visible;
            if (index >= 0)
                layout._updateActorVisibility(layout._trackedActors[index]);
        }
        this._hidden.clear();
        layout._queueUpdateRegions();
    }
}

class NexoraDock {
    constructor(run, restorePanel) {
        this._run = run;
        this._restorePanel = restorePanel;
        this._appSystem = Shell.AppSystem.get_default();
        this._favorites = AppFavorites.getAppFavorites();
        this._connections = [];
        this._idle = 0;
        this._nativeDock = new NativeDockHider();
        this._tiles = [];
        this.actor = new St.Widget({ layout_manager: new Clutter.BinLayout(), reactive: true });
        this._glass = new St.Widget({ style_class: 'nexora-floating-dock', x_expand: true, y_expand: true });
        this._row = new St.BoxLayout({ style_class: 'nexora-dock-row', reactive: true });
        this.actor.add_child(this._glass);
        this.actor.add_child(this._row);
        this.actor.set_pivot_point(0.5, 1);
        if (Shell.BlurEffect && Shell.BlurMode) {
            try {
                this._glass.add_effect_with_name('nexora-dock-glass',
                    new Shell.BlurEffect({ mode: Shell.BlurMode.BACKGROUND, sigma: 7, brightness: 1.0 }));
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
        this._connect(Main.overview, 'showing', () => this._animateOut());
        this._connect(Main.overview, 'hidden', () => this._animateIn());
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
        const tile = { button, iconHolder };
        this._tiles.push(tile);
        button.connect('clicked', () => {
            if (St.Settings.get().enable_animations) {
                iconHolder.remove_all_transitions();
                iconHolder.ease({ translation_y: -15, scale_x: 1.24, scale_y: 1.24,
                    duration: 115, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                    onComplete: () => {
                        if (this._tiles.includes(tile))
                            this._magnify(button.hover ? tile : null);
                    } });
            }
            action();
        });
        button.connect('notify::hover', () => this._magnify(button.hover ? tile : null));
        return button;
    }

    _magnify(activeTile) {
        const activeIndex = this._tiles.indexOf(activeTile);
        this._tiles.forEach((tile, index) => {
            const distance = activeIndex < 0 ? Infinity : Math.abs(index - activeIndex);
            const scale = distance === 0 ? 1.30 : distance === 1 ? 1.12 : 1;
            const y = distance === 0 ? -9 : distance === 1 ? -3 : 0;
            const x = distance === 1 ? Math.sign(index - activeIndex) * 3 : 0;
            const holder = tile.iconHolder;
            holder.remove_all_transitions();
            if (St.Settings.get().enable_animations) {
                holder.ease({ scale_x: scale, scale_y: scale, translation_x: x, translation_y: y,
                    duration: 230, mode: Clutter.AnimationMode.EASE_OUT_CUBIC });
            } else {
                holder.set_scale(1, 1);
                holder.translation_x = 0;
                holder.translation_y = 0;
            }
        });
    }

    _rebuild() {
        this._tiles = [];
        this._row.destroy_all_children();
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const iconSize = monitor.width < 800 ? 35 : 43;
        const maximum = Math.max(3, Math.min(13, Math.floor((monitor.width - 100) / (iconSize + 17)) - 4));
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
        this._row.add_child(this._button(overviewIcon, 'Uygulamalar', () => Main.overview.showApps()));
        for (const app of apps) {
            const running = app.get_state() !== Shell.AppState.STOPPED;
            this._row.add_child(this._button(app.create_icon_texture(iconSize), app.get_name(), () => app.activate(), running));
        }
        this._row.add_child(new St.Widget({ style_class: 'nexora-dock-separator', y_expand: true }));
        const nexoraIcon = new St.Icon({ icon_name: 'utilities-terminal-symbolic', icon_size: iconSize - 5, style_class: 'nexora-dock-brand' });
        this._row.add_child(this._button(nexoraIcon, 'Nexora konsolu', () => this._run(['console'])));
        const quickIcon = new St.Icon({ icon_name: 'preferences-system-symbolic', icon_size: iconSize - 7, style_class: 'nexora-dock-brand' });
        this._row.add_child(this._button(quickIcon, 'Hızlı kontroller', () => this._run(['quick'])));
        const settingsIcon = new St.Icon({ icon_name: 'view-restore-symbolic', icon_size: iconSize - 9, style_class: 'nexora-dock-brand' });
        this._row.add_child(this._button(settingsIcon, 'Sistem çubuğunu geri getir', () => this._restorePanel()));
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
        this.actor.remove_all_transitions();
        this.actor.show();
        if (!St.Settings.get().enable_animations) {
            this.actor.opacity = 255;
            this.actor.translation_y = 0;
            this.actor.set_scale(1, 1);
            return;
        }
        this.actor.opacity = 0;
        this.actor.translation_y = 24;
        this.actor.set_scale(0.88, 0.92);
        this.actor.ease({ opacity: 255, translation_y: 0, scale_x: 1, scale_y: 1,
            duration: 340, mode: Clutter.AnimationMode.EASE_OUT_CUBIC });
    }

    _animateOut() {
        this.actor.remove_all_transitions();
        if (!St.Settings.get().enable_animations) {
            this.actor.hide();
            return;
        }
        this.actor.ease({ opacity: 0, translation_y: 22, scale_x: 0.91, scale_y: 0.94,
            duration: 230, mode: Clutter.AnimationMode.EASE_IN_CUBIC,
            onComplete: () => this.actor.hide() });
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
            this._dock = new NexoraDock(args => this._run(args), () => {
                this._dockToggle.setToggleState(false);
                this._setDock(false);
            });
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
