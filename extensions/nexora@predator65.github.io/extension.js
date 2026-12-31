/* SPDX-License-Identifier: GPL-3.0-or-later */
'use strict';

const { Clutter, Gio, GLib, GObject, GnomeDesktop, Meta, NM, Shell, St } = imports.gi;
const Volume = imports.ui.status.volume;
const Main = imports.ui.main;
const AppFavorites = imports.ui.appFavorites;
const DND = imports.ui.dnd;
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

class NexoraStatus {
    constructor(run, restorePanel, animationsEnabled) {
        this._run = run;
        this._restorePanel = restorePanel;
        this._animationsEnabled = animationsEnabled;
        this._controls = [];
        this._signals = [];
        this._disposed = false;
        this._sink = null;
        this._sinkSignals = [];
        this._networkSignals = [];
        const row = new St.BoxLayout({ style_class: 'nexora-status-row', x_align: Clutter.ActorAlign.CENTER });
        this.network = new St.Icon({ icon_name: 'network-offline-symbolic', style_class: 'nexora-status-icon' });
        this.volume = new St.Icon({ icon_name: 'audio-volume-muted-symbolic', style_class: 'nexora-status-icon' });
        this.clockLabel = new St.Label({ style_class: 'nexora-status-clock', y_align: Clutter.ActorAlign.CENTER });
        this.networkButton = this._animatedControl(this.network, 'Wi-Fi ağları', () => this._run(['wifi']));
        this.volumeButton = this._animatedControl(this.volume, 'Ses ve hızlı kontroller', () => this._run(['quick']));
        this.clockButton = this._animatedControl(this.clockLabel, 'Takvim ve saat', () => this._run(['calendar']));
        row.add_child(this.networkButton);
        row.add_child(this.volumeButton);
        row.add_child(new St.Widget({ style_class: 'nexora-status-divider', y_expand: true }));
        row.add_child(this.clockButton);
        this.actor = row;
        this.actor.add_style_class_name('nexora-status-surface');
        this.menu = new PopupMenu.PopupMenu(this.clockButton, 0.5, St.Side.BOTTOM);
        this.menu.actor.add_style_class_name('nexora-native-menu');
        Main.uiGroup.add_child(this.menu.actor);
        this.menu.actor.hide();
        this._menuManager = Main.panel.menuManager;
        this._menuManager.addMenu(this.menu);
        this.menu.addAction('Hızlı kontroller', () => this._run(['quick']));
        this.menu.addAction('Wi-Fi ağları', () => this._run(['wifi']));
        this.menu.addAction('Hızlı arama', () => this._run(['search']));
        this.menu.addAction('Tüm uygulamalar', () => Main.overview.showApps());
        this.menu.addAction('Takvim', () => this._run(['calendar']));
        this.menu.addAction('Nexora ayarları', () => this._run(['settings']));
        this.menu.addAction('Pencereleri göster', () => Main.overview.show());
        this.menu.addAction('Ekran görüntüsü', () => Main.screenshotUI?.open());
        this.menu.addAction('Dinamik ada', () => this._run(['open']));
        this.menu.addAction('Konsol', () => this._run(['console']));
        this.menu.addAction('25 dakika odaklan', () => this._run(['timer', '--minutes', '25']));
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this.menu.addAction('Sistem çubuğunu geri getir', () => GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            if (!this._disposed)
                this._restorePanel();
            return GLib.SOURCE_REMOVE;
        }));
        this.clock = new GnomeDesktop.WallClock();
        this._connect(this.clock, 'notify::clock', () => this._clockChanged());
        this._clockChanged();
        this._mixer = Volume.getMixerControl();
        this._connect(this._mixer, 'default-sink-changed', () => this._readSink());
        this._connect(this._mixer, 'state-changed', () => this._readSink());
        this._readSink();
        this._loadNetwork();

    }

    _animatedControl(content, label, action) {
        const holder = new St.Bin({ child: content, x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER });
        holder.set_pivot_point(0.5, 1.0);
        const button = new St.Button({ child: holder, style_class: 'nexora-status-control', accessible_name: label,
            button_mask: St.ButtonMask.ONE | St.ButtonMask.THREE, can_focus: true, track_hover: true });
        this._controls.push(button);
        const settle = () => {
            holder.remove_all_transitions();
            const active = button.hover && this._animationsEnabled();
            const scale = active ? (content === this.clockLabel ? 1.10 : 1.24) : 1.0;
            holder.ease({ scale_x: scale, scale_y: scale, translation_y: active ? -4 : 0,
                duration: this._animationsEnabled() ? 230 : 0, mode: Clutter.AnimationMode.EASE_OUT_CUBIC });
        };
        button.connect('notify::hover', settle);
        button.connect('clicked', (_, mouseButton) => {
            if (mouseButton === 3) {
                this.menu.toggle();
                return;
            }
            if (this._animationsEnabled()) {
                holder.remove_all_transitions();
                holder.ease({ scale_x: 1.16, scale_y: 1.16, translation_y: -8, duration: 115,
                    mode: Clutter.AnimationMode.EASE_OUT_QUAD, onComplete: settle });
            }
            action();
        });
        return button;
    }

    setInputEnabled(enabled) {
        this.actor.reactive = enabled;
        for (const control of this._controls)
            control.reactive = enabled;
    }

    _connect(object, event, callback) {
        this._signals.push([object, object.connect(event, callback)]);
    }

    _clockChanged() {
        this.clockLabel.set_text(GLib.DateTime.new_now_local().format('%d %b  %H:%M'));
    }

    async _loadNetwork() {
        try {
            const client = await NM.Client.new_async(null);
            if (this._disposed)
                return;
            this._network = client;
            for (const signal of ['notify::primary-connection', 'notify::connectivity', 'notify::wireless-enabled'])
                this._connect(client, signal, () => this._networkChanged());
            this._networkChanged();
        } catch (_) { /* NetworkManager may be unavailable. */ }
    }

    _networkChanged() {
        for (const [object, signal] of this._networkSignals)
            GObject.signal_handler_disconnect(object, signal);
        this._networkSignals = [];
        const connection = this._network.get_primary_connection();
        const type = connection?.get_connection_type();
        if (type === '802-11-wireless') {
            const device = connection.get_devices().find(item => typeof item.get_active_access_point === 'function');
            const access = device?.get_active_access_point();
            if (device)
                this._networkSignals.push([device, device.connect('notify::active-access-point', () => this._networkChanged())]);
            if (access) {
                const signalChanged = () => {
                    const strength = access.strength;
                    const level = strength < 30 ? 'weak' : strength < 60 ? 'ok' : strength < 80 ? 'good' : 'excellent';
                    this.network.icon_name = `network-wireless-signal-${level}-symbolic`;
                };
                this._networkSignals.push([access, access.connect('notify::strength', signalChanged)]);
                signalChanged();
            } else {
                this.network.icon_name = 'network-wireless-connected-symbolic';
            }
        } else {
            this.network.icon_name = connection ? 'network-wired-symbolic' : 'network-offline-symbolic';
        }
    }

    _readSink() {
        for (const [stream, signal] of this._sinkSignals)
            stream.disconnect(signal);
        this._sinkSignals = [];
        this._sink = this._mixer.get_default_sink();
        if (this._sink) {
            for (const signal of ['notify::volume', 'notify::is-muted'])
                this._sinkSignals.push([this._sink, this._sink.connect(signal, () => this._volumeChanged())]);
        }
        this._volumeChanged();
    }

    _volumeChanged() {
        const fraction = this._sink ? this._sink.volume / this._mixer.get_vol_max_norm() : 0;
        this.volume.icon_name = !this._sink || this._sink.is_muted || !fraction ? 'audio-volume-muted-symbolic' :
            fraction < 0.34 ? 'audio-volume-low-symbolic' : fraction < 0.67 ? 'audio-volume-medium-symbolic' : 'audio-volume-high-symbolic';
    }

    destroy() {
        this._disposed = true;
        this.menu.close(0);
        this.menu.actor.hide();
        const menu = this.menu;
        this._menuManager.removeMenu(menu);
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
            menu.destroy();
            return GLib.SOURCE_REMOVE;
        });
        for (const [object, signal] of [...this._signals, ...this._sinkSignals, ...this._networkSignals])
            GObject.signal_handler_disconnect(object, signal);
        this.actor.destroy();
    }
}

// The source is Mutter's window group, not a desktop screenshot. A local
// GPU texture is sampled only inside the small glass surface. No frame timer,
// screen capture API, disk image or network transfer is needed.
const GlassLensEffect = GObject.registerClass(class GlassLensEffect extends Shell.GLSLEffect {
    vfunc_build_pipeline() {
        this.add_glsl_snippet(Shell.SnippetHook.FRAGMENT, `
            uniform vec2 nexora_size;
            uniform float nexora_radius;
        `, `
            vec2 size = max(nexora_size, vec2(1.0));
            vec2 uv = cogl_tex_coord0_in.st;
            vec2 p = uv * size - size * 0.5;
            float radius = min(nexora_radius, min(size.x, size.y) * 0.5);
            vec2 q = abs(p) - (size * 0.5 - vec2(radius));
            float sdf = length(max(q, vec2(0.0))) + min(max(q.x,q.y),0.0) - radius;
            vec2 n = q.x > 0.0 || q.y > 0.0
                ? normalize(max(q,vec2(0.0001))) * sign(p)
                : (q.x > q.y ? vec2(sign(p.x),0.0) : vec2(0.0,sign(p.y)));
            float edge = 1.0 - smoothstep(0.0, 17.0, -sdf);
            float bend = edge * edge * 13.0;
            vec2 bent = clamp(uv - n * bend / size, vec2(0.002), vec2(0.998));
            vec3 color = texture2D(cogl_sampler0, bent).rgb;
            color.r = texture2D(cogl_sampler0, clamp(bent + n * edge * 1.3 / size, vec2(0.002), vec2(0.998))).r;
            color.b = texture2D(cogl_sampler0, clamp(bent - n * edge * 1.3 / size, vec2(0.002), vec2(0.998))).b;
            float coverage = 1.0 - smoothstep(-1.0, 0.5, sdf);
            float highlight = edge * max(0.0, dot(n, normalize(vec2(-0.45,-1.0))));
            color = mix(color, vec3(0.87,0.94,1.0), highlight * 0.27);
            cogl_color_out = vec4(color * coverage, coverage) * cogl_color_in;
        `, false);
        this._sizeLocation = this.get_uniform_location('nexora_size');
        this._radiusLocation = this.get_uniform_location('nexora_radius');
        this._lastSize = null;
    }

    vfunc_paint_target(node, context) {
        const actor = this.get_actor();
        const size = actor ? `${actor.width}x${actor.height}` : null;
        if (actor && this._lastSize !== size) {
            this._lastSize = size;
            this.set_uniform_float(this._sizeLocation, 2, [actor.width, actor.height]);
            this.set_uniform_float(this._radiusLocation, 1, [22]);
        }
        super.vfunc_paint_target(node, context);
    }
});

class RefractionSurface {
    constructor() {
        this.actor = new St.Widget({ layout_manager: new Clutter.FixedLayout(), clip_to_allocation: true,
            x_expand: true, y_expand: true, reactive: false });
        this.actor.add_effect_with_name('nexora-optical-lens', new GlassLensEffect());
        this._clones = new Map();
        this._signals = [];
        this._x = 0;
        this._y = 0;
        this._connect(global.window_group, 'actor-added', () => this._rebuild());
        this._connect(global.window_group, 'actor-removed', () => this._rebuild());
        this._connect(global.display, 'restacked', () => this._rebuild());
        const backgrounds = Main.layoutManager._backgroundGroup;
        this._connect(backgrounds, 'actor-added', () => this._rebuild());
        this._connect(backgrounds, 'actor-removed', () => this._rebuild());
        this._rebuild();
    }

    _connect(object, signal, callback) {
        this._signals.push([object, object.connect(signal, callback)]);
    }

    _rebuild() {
        if (!global.window_group || !Main.layoutManager?._backgroundGroup)
            return;
        const backgroundGroup = Main.layoutManager._backgroundGroup;
        const sources = [...backgroundGroup.get_children(), ...global.window_group.get_children().filter(child => child instanceof Meta.WindowActor)];
        const wanted = new Set(sources);
        for (const [source, record] of this._clones) {
            if (!wanted.has(source)) {
                this._remove(source, record);
            }
        }
        for (const source of sources) {
            let record = this._clones.get(source);
            if (!record) {
                const clone = new Clutter.Clone({ source, reactive: false });
                this.actor.add_child(clone);
                record = { clone, signals: [] };
                for (const signal of ['notify::allocation', 'notify::visible', 'notify::mapped', 'notify::translation-x', 'notify::translation-y'])
                    record.signals.push(source.connect(signal, () => this._alignSource(source, record)));
                record.signals.push(source.connect('destroy', () => {
                    this._clones.delete(source);
                    clone.destroy();
                }));
                this._clones.set(source, record);
            }
            this.actor.set_child_above_sibling(record.clone, null);
            this._alignSource(source, record);
        }
    }

    _remove(source, record) {
        this._clones.delete(source);
        for (const signal of record.signals)
            source.disconnect(signal);
        record.clone.destroy();
    }

    _alignSource(source, record) {
        const [x, y] = source.get_transformed_position();
        const [width, height] = source.get_transformed_size();
        record.clone.set_size(width, height);
        record.clone.set_position(x - this._x, y - this._y);
        record.clone.visible = source.visible && source.mapped &&
            x + width > this._x && x < this._x + this.actor.width &&
            y + height > this._y && y < this._y + this.actor.height;
    }

    align(x, y) {
        this._x = x;
        this._y = y;
        for (const [source, record] of this._clones)
            this._alignSource(source, record);
    }

    destroy() {
        for (const [source, signal] of this._signals)
            source.disconnect(signal);
        for (const [source, record] of this._clones)
            this._remove(source, record);
        this._signals = [];
        this.actor.destroy();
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
        this._appDots = new Map();
        this._signature = null;
        this._disposed = false;
        this._dragging = false;
        this._dragDropIdle = 0;
        this._tooltipTimer = 0;
        this._appMenu = null;
        this._focusedWindow = null;
        this._windowSignals = [];
        this._revealTimer = 0;
        this._hideTimer = 0;
        this._revealedForWindow = false;
        this._overview = false;
        this._visibilityTarget = true;
        this._menuManager = Main.panel.menuManager;
        this._appearance = this._loadAppearance();
        this._status = new NexoraStatus(run, restorePanel, () => this._animationsEnabled());
        this.actor = new St.Widget({ layout_manager: new Clutter.BinLayout(), reactive: true, track_hover: true });
        this._lens = null;
        if (this._appearance.refraction) {
            this._lens = new RefractionSurface();
            this.actor.add_child(this._lens.actor);
        }
        this._glass = new St.Widget({ style_class: 'nexora-floating-dock', x_expand: true, y_expand: true });
        this._row = new St.BoxLayout({ style_class: 'nexora-dock-row', reactive: true });
        this.actor.add_child(this._glass);
        this.actor.add_child(this._row);
        this.actor.connect('button-press-event', (_, event) => {
            if (event.get_button() === 3) {
                this._status.menu.toggle();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });
        this.actor.connect('captured-event', (_, event) => {
            if (event.type() === Clutter.EventType.SCROLL)
                return Clutter.EVENT_STOP;
            return Clutter.EVENT_PROPAGATE;
        });
        this.actor.set_pivot_point(0.5, 1);
        this._tooltip = new St.Label({ style_class: 'nexora-dock-tooltip', reactive: false });
        Main.uiGroup.add_child(this._tooltip);
        this._tooltip.hide();
        this._watchAppearance();
        Main.layoutManager.addTopChrome(this.actor, { affectsStruts: false, trackFullscreen: false });
        this._revealEdge = new St.Widget({ reactive: true, track_hover: true, visible: false });
        Main.layoutManager.addChrome(this._revealEdge, { affectsStruts: false, trackFullscreen: false });
        this._connect(this._revealEdge, 'notify::hover', () => {
            if (this._revealEdge.hover)
                this._scheduleReveal();
            else {
                this._cancelReveal();
                this._scheduleHide();
            }
        });
        this._connect(this.actor, 'notify::hover', () => {
            if (this.actor.hover)
                this._cancelHide();
            else
                this._scheduleHide();
        });
        this._connect(global.display, 'notify::focus-window', () => this._watchFocusedWindow());
        this._connect(global.display, 'in-fullscreen-changed', () => this._syncVisibility());
        this._connect(this._status.menu, 'open-state-changed', (_, open) => { if (!open) this._scheduleHide(); });
        this._connect(this._favorites, 'changed', () => this._queueRebuild());
        this._connect(this._appSystem, 'app-state-changed', () => this._queueRebuild());
        this._connect(this._appSystem, 'installed-changed', () => this._queueRebuild());
        this._connect(Main.layoutManager, 'monitors-changed', () => this._queueRebuild());
        this._connect(global.display, 'workareas-changed', () => this._position());
        this._connect(Main.overview, 'showing', () => { this._overview = true; this._syncVisibility(); });
        this._connect(Main.overview, 'hidden', () => { this._overview = false; this._syncVisibility(); });
        this._rebuild();
        this._watchFocusedWindow();
    }

    _connect(object, signal, callback) {
        this._connections.push([object, object.connect(signal, callback)]);
    }

    _watchFocusedWindow() {
        for (const [window, signal] of this._windowSignals)
            window.disconnect(signal);
        this._windowSignals = [];
        const wasRevealed = this._revealedForWindow;
        this._focusedWindow = global.display.focus_window;
        this._revealedForWindow = wasRevealed && this._pointerInDockZone();
        const window = this._focusedWindow;
        if (window) {
            for (const event of ['position-changed', 'size-changed', 'notify::minimized', 'notify::fullscreen'])
                this._windowSignals.push([window, window.connect(event, () => this._syncVisibility())]);
            this._windowSignals.push([window, window.connect('unmanaged', () => {
                for (const [watched, signal] of this._windowSignals)
                    watched.disconnect(signal);
                this._windowSignals = [];
                this._focusedWindow = null;
                this._syncVisibility();
            })]);
        }
        this._syncVisibility();
    }

    _overlapsFocusedWindow() {
        const window = this._focusedWindow;
        if (!window || window.minimized || !this._dockRect)
            return false;
        if ([Meta.WindowType.DESKTOP, Meta.WindowType.DOCK].includes(window.get_window_type()))
            return false;
        const frame = window.get_frame_rect();
        const dock = this._dockRect;
        return frame.x < dock.x + dock.width && frame.x + frame.width > dock.x &&
            frame.y < dock.y + dock.height && frame.y + frame.height > dock.y;
    }

    _pointerInDockZone() {
        if (!this._dockRect)
            return false;
        const [x, y] = global.get_pointer();
        const dock = this._dockRect;
        const monitor = Main.layoutManager.primaryMonitor;
        return x >= dock.x - 10 && x <= dock.x + dock.width + 10 &&
            y >= dock.y - 12 && y <= (monitor?.y + monitor?.height || dock.y + dock.height + 12);
    }

    _cancelReveal() {
        if (this._revealTimer) {
            GLib.source_remove(this._revealTimer);
            this._revealTimer = 0;
        }
    }

    _cancelHide() {
        if (this._hideTimer) {
            GLib.source_remove(this._hideTimer);
            this._hideTimer = 0;
        }
    }

    _scheduleReveal() {
        this._cancelHide();
        if (this._revealTimer || this._revealedForWindow || !this._revealEdge.visible)
            return;
        this._revealTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 180, () => {
            this._revealTimer = 0;
            if (!this._disposed && this._pointerInDockZone() && this._revealEdge.visible) {
                this._revealedForWindow = true;
                this._syncVisibility();
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    _scheduleHide() {
        if (this._hideTimer || !this._revealedForWindow)
            return;
        this._hideTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 550, () => {
            this._hideTimer = 0;
            if (!this._disposed && !this.actor.hover && !this._revealEdge.hover &&
                !this._dragging && !this._appMenu?.isOpen && !this._status.menu.isOpen) {
                if (this._pointerInDockZone()) {
                    this._scheduleHide();
                } else {
                    this._revealedForWindow = false;
                    this._syncVisibility();
                }
            }
            return GLib.SOURCE_REMOVE;
        });
    }

    _syncVisibility() {
        if (this._disposed || !this._revealEdge || !this._dockRect)
            return;
        const monitor = Main.layoutManager.primaryMonitor;
        const suppressed = this._overview || monitor?.inFullscreen;
        const overlap = this._overlapsFocusedWindow();
        const keepOpen = this._revealedForWindow || this._dragging || this._appMenu?.isOpen || this._status.menu.isOpen;
        if (suppressed || (overlap && !keepOpen)) {
            this._cancelHide();
            this._hideTooltip();
            if (suppressed) {
                this._cancelReveal();
                this._revealedForWindow = false;
                this._closeAppMenu();
                this._status.menu.close(0);
            }
            // Input is disabled before the visual departure starts.
            if (this._visibilityTarget)
                this._animateOut();
        } else if (!this._visibilityTarget || !this.actor.visible) {
            this._animateIn();
        }
        this._revealEdge.visible = !suppressed && overlap;
        if (!overlap) {
            this._cancelReveal();
            this._cancelHide();
            this._revealedForWindow = false;
        }
    }

    _loadAppearance() {
        try {
            const file = Gio.File.new_for_path(GLib.build_filenamev([GLib.get_user_config_dir(), 'Nexora', 'appearance.json']));
            const [ok, raw] = file.load_contents(null);
            if (ok) {
                const config = JSON.parse(imports.byteArray.toString(raw));
                return {
                    iconSize: typeof config.iconSize === 'number' && Number.isFinite(config.iconSize) ? Math.round(Math.max(32, Math.min(56, config.iconSize))) : null,
                    magnification: typeof config.magnification === 'number' && Number.isFinite(config.magnification) ? Math.max(1, Math.min(1.45, config.magnification)) : 1.30,
                    refraction: config.refraction !== false,
                    animations: config.animations !== false,
                };
            }
        } catch (_) { /* Defaults also cover the first run. */ }
        return { iconSize: null, magnification: 1.30, refraction: true, animations: true };
    }

    _watchAppearance() {
        const path = GLib.build_filenamev([GLib.get_user_config_dir(), 'Nexora']);
        GLib.mkdir_with_parents(path, 0o700);
        try {
            const directory = Gio.File.new_for_path(path);
            this._appearanceMonitor = directory.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, null);
            this._appearanceMonitor.connect('changed', (_, file, otherFile) => {
                if (file?.get_basename() !== 'appearance.json' && otherFile?.get_basename() !== 'appearance.json')
                    return;
                this._applyAppearance();
            });
        } catch (error) {
            log(`Nexora: appearance monitor unavailable: ${error.message}`);
        }
    }

    _applyAppearance() {
        const previous = this._appearance;
        this._appearance = this._loadAppearance();
        if (previous.refraction !== this._appearance.refraction) {
            if (this._appearance.refraction) {
                this._lens = new RefractionSurface();
                this.actor.insert_child_below(this._lens.actor, this._glass);
            } else {
                this._lens?.destroy();
                this._lens = null;
            }
            this._position();
        }
        if (previous.animations !== this._appearance.animations || previous.magnification !== this._appearance.magnification) {
            for (const tile of this._tiles)
                tile.target = null;
            this._magnify(null);
        }
        if (previous.iconSize !== this._appearance.iconSize)
            this._queueRebuild();
    }

    _animationsEnabled() {
        return this._appearance.animations && St.Settings.get().enable_animations;
    }

    _queueRebuild() {
        if (this._dragging || this._idle)
            return;
        this._idle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._idle = 0;
            this._rebuild();
            return GLib.SOURCE_REMOVE;
        });
    }

    _button(icon, label, action, running = false, app = null) {
        const box = new St.BoxLayout({ vertical: true, style_class: 'nexora-dock-tile' });
        const iconHolder = new St.Bin({ child: icon, x_align: Clutter.ActorAlign.CENTER, y_align: Clutter.ActorAlign.CENTER });
        iconHolder.set_pivot_point(0.5, 1.0);
        box.add_child(iconHolder);
        const dot = new St.Widget({ style_class: running ? 'nexora-dock-dot active' : 'nexora-dock-dot', x_align: Clutter.ActorAlign.CENTER });
        box.add_child(dot);
        const button = new St.Button({ child: box, style_class: 'nexora-dock-button', accessible_name: label, can_focus: true, track_hover: true });
        const tile = { button, iconHolder, dot, app, target: null };
        this._tiles.push(tile);
        button.connect('clicked', () => {
            if (this._dragging)
                return;
            this._hideTooltip();
            if (this._animationsEnabled()) {
                tile.target = null;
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
        button.connect('notify::hover', () => {
            if (this._dragging)
                return;
            this._magnify(button.hover ? tile : null);
            if (button.hover)
                this._showTooltip(button, label);
            else
                this._hideTooltip();
        });
        if (app) {
            button.connect('button-press-event', (_, event) => {
                if (event.get_button() !== 3)
                    return Clutter.EVENT_PROPAGATE;
                this._showAppMenu(button, app);
                return Clutter.EVENT_STOP;
            });
            this._makeDraggable(tile, icon);
        }
        return button;
    }

    _showTooltip(button, label) {
        this._hideTooltip();
        if (this._appMenu?.isOpen || this._status.menu.isOpen)
            return;
        this._tooltipTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 400, () => {
            this._tooltipTimer = 0;
            if (this._disposed || !button.hover || this._dragging || !button.mapped)
                return GLib.SOURCE_REMOVE;
            this._tooltip.set_text(label);
            const [x, y] = button.get_transformed_position();
            const [width] = button.get_transformed_size();
            const [, tipWidth] = this._tooltip.get_preferred_width(-1);
            const [, tipHeight] = this._tooltip.get_preferred_height(tipWidth);
            const monitor = Main.layoutManager.primaryMonitor;
            if (!monitor)
                return GLib.SOURCE_REMOVE;
            this._tooltip.set_position(Math.round(Math.max(monitor.x + 5, Math.min(x + (width - tipWidth) / 2, monitor.x + monitor.width - tipWidth - 5))), Math.round(y - tipHeight - 15));
            this._tooltip.show();
            return GLib.SOURCE_REMOVE;
        });
    }

    _hideTooltip() {
        if (this._tooltipTimer) {
            GLib.source_remove(this._tooltipTimer);
            this._tooltipTimer = 0;
        }
        this._tooltip?.hide();
    }

    _closeAppMenu() {
        if (!this._appMenu)
            return;
        const menu = this._appMenu;
        this._appMenu = null;
        menu.close(0);
        menu.actor.hide();
        this._menuManager.removeMenu(menu);
        // Allow a queued compositor allocation to finish before disposing the pointer.
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
            menu.destroy();
            return GLib.SOURCE_REMOVE;
        });
    }

    _showAppMenu(button, app) {
        this._hideTooltip();
        this._closeAppMenu();
        const menu = new PopupMenu.PopupMenu(button, 0.5, St.Side.BOTTOM);
        menu.actor.add_style_class_name('nexora-native-menu');
        Main.uiGroup.add_child(menu.actor);
        menu.actor.hide();
        this._menuManager.addMenu(menu);
        this._appMenu = menu;
        menu.connect('open-state-changed', (_, open) => { if (!open) this._scheduleHide(); });
        const title = new PopupMenu.PopupBaseMenuItem({ reactive: false, can_focus: false });
        title.add_child(new St.Label({ text: app.get_name(), style_class: 'nexora-app-menu-title' }));
        menu.addMenuItem(title);
        const windows = app.get_windows().filter(window => !window.skip_taskbar);
        if (windows.length) {
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Açık pencereler'));
            for (const window of windows) {
                const name = window.get_title() || app.get_name();
                menu.addAction(name.length > 56 ? `${name.slice(0, 53)}…` : name,
                    () => Main.activateWindow(window));
            }
        }
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        if (app.can_open_new_window())
            menu.addAction('Yeni pencere', () => app.open_new_window(-1));
        else if (!windows.length)
            menu.addAction('Aç', () => app.activate());
        const appId = app.get_id();
        if (app.app_info && global.settings.is_writable('favorite-apps')) {
            const favorite = this._favorites.isFavorite(appId);
            menu.addAction(favorite ? 'Favorilerden kaldır' : 'Favorilere ekle', () => {
                if (this._favorites.isFavorite(appId))
                    this._favorites.removeFavorite(appId);
                else
                    this._favorites.addFavorite(appId);
            });
        }
        menu.open();
    }

    _makeDraggable(tile, icon) {
        const appId = tile.app.get_id();
        // Only reorder applications already pinned to the user's favorites.
        // We use a drag clone, so cancel/drop never reparent the real icon.
        if (!this._favorites.isFavorite(appId) || !global.settings.is_writable('favorite-apps'))
            return;
        tile.button._delegate = {
            dock: this,
            appId,
            getDragActor: () => tile.app.create_icon_texture(Math.max(32, icon.width || 43)),
            getDragActorSource: () => icon,
            handleDragOver: source => source?.dock === this && source.appId !== appId && this._favorites.isFavorite(source.appId)
                ? DND.DragMotionResult.MOVE_DROP : DND.DragMotionResult.CONTINUE,
            acceptDrop: (source, _, x) => {
                if (source?.dock !== this || source.appId === appId || !global.settings.is_writable('favorite-apps'))
                    return false;
                const ids = global.settings.get_strv('favorite-apps');
                if (!ids.includes(source.appId) || !ids.includes(appId))
                    return false;
                const after = x > tile.button.width / 2;
                const reordered = ids.filter(id => id !== source.appId);
                reordered.splice(reordered.indexOf(appId) + (after ? 1 : 0), 0, source.appId);
                if (reordered.every((id, index) => id === ids[index]))
                    return true;
                this._dragDropIdle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                    this._dragDropIdle = 0;
                    if (!this._disposed && global.settings.is_writable('favorite-apps') &&
                        global.settings.get_strv('favorite-apps').join('\n') === ids.join('\n'))
                        global.settings.set_strv('favorite-apps', reordered);
                    this._queueRebuild();
                    return GLib.SOURCE_REMOVE;
                });
                return true;
            },
        };
        const draggable = DND.makeDraggable(tile.button, { dragActorOpacity: 210, dragActorMaxSize: 60 });
        draggable.connect('drag-begin', () => {
            this._dragging = true;
            this._hideTooltip();
            this._closeAppMenu();
            this._magnify(null);
            tile.button.add_style_pseudo_class('dragging');
        });
        draggable.connect('drag-end', () => {
            this._dragging = false;
            if (!this._disposed && this._tiles.includes(tile))
                tile.button.remove_style_pseudo_class('dragging');
            this._queueRebuild();
        });
    }

    _magnify(activeTile) {
        const activeIndex = this._tiles.indexOf(activeTile);
        this._tiles.forEach((tile, index) => {
            const distance = activeIndex < 0 ? Infinity : Math.abs(index - activeIndex);
            const scale = distance === 0 ? this._appearance.magnification : distance === 1 ? 1 + (this._appearance.magnification - 1) * 0.4 : 1;
            const y = distance === 0 ? -9 : distance === 1 ? -3 : 0;
            const x = distance === 1 ? Math.sign(index - activeIndex) * 3 : 0;
            const holder = tile.iconHolder;
            const target = `${scale}/${x}/${y}`;
            if (tile.target === target)
                return;
            tile.target = target;
            holder.remove_all_transitions();
            if (this._animationsEnabled()) {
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
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const iconSize = this._appearance.iconSize ?? (monitor.width < 800 ? 35 : 43);
        const maximum = Math.max(3, Math.min(13, Math.floor((monitor.width - 285) / (iconSize + 17)) - 1));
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
        const signature = `${iconSize}:${apps.map(app => app.get_id()).join(',')}`;
        if (signature === this._signature) {
            for (const app of apps) {
                const dot = this._appDots.get(app.get_id());
                dot?.set_style_class_name(app.get_state() === Shell.AppState.STOPPED ? 'nexora-dock-dot' : 'nexora-dock-dot active');
            }
            return;
        }
        this._signature = signature;
        this._hideTooltip();
        this._closeAppMenu();
        this._tiles = [];
        this._appDots.clear();
        if (this._status.actor.get_parent() === this._row)
            this._row.remove_child(this._status.actor);
        this._row.destroy_all_children();
        const overviewIcon = new St.Icon({ icon_name: 'system-search-symbolic', icon_size: iconSize - 5, style_class: 'nexora-dock-grid' });
        this._row.add_child(this._button(overviewIcon, 'Hızlı arama', () => this._run(['search'])));
        for (const app of apps) {
            const running = app.get_state() !== Shell.AppState.STOPPED;
            this._row.add_child(this._button(app.create_icon_texture(iconSize), app.get_name(), () => app.activate(), running, app));
            this._appDots.set(app.get_id(), this._tiles[this._tiles.length - 1].dot);
        }
        this._row.add_child(new St.Widget({ style_class: 'nexora-dock-separator', y_expand: true }));
        this._row.add_child(this._status.actor);
        this._setDockInput(this._visibilityTarget);
        this._position();
    }

    _position() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        const [, width] = this._row.get_preferred_width(-1);
        const [, height] = this._row.get_preferred_height(width);
        this.actor.set_size(width, height);
        this._lens?.actor.set_size(width, height);
        const x = Math.round(area.x + (area.width - width) / 2);
        const y = Math.round(area.y + area.height - height - 12);
        this.actor.set_position(x, y);
        this._lens?.align(x, y);
        this._dockRect = { x, y, width, height };
        if (this._revealEdge) {
            this._revealEdge.set_position(x, monitor.y + monitor.height - 2);
            this._revealEdge.set_size(width, 2);
            this._syncVisibility();
        }
    }

    _setDockInput(enabled) {
        this.actor.reactive = enabled;
        this._row.reactive = enabled;
        this._glass.reactive = enabled;
        for (const tile of this._tiles)
            tile.button.reactive = enabled;
        this._status.setInputEnabled(enabled);
        const manager = Main.layoutManager;
        const index = manager._findActor(this.actor);
        if (index >= 0) {
            manager._trackedActors[index].affectsInputRegion = enabled;
            manager._queueUpdateRegions();
        }
    }

    _animateIn() {
        this._visibilityTarget = true;
        this._setDockInput(true);
        this.actor.remove_all_transitions();
        this.actor.show();
        if (!this._animationsEnabled()) {
            this._lens?.actor.show();
            this.actor.opacity = 255;
            this.actor.translation_y = 0;
            this.actor.set_scale(1, 1);
            return;
        }
        this._lens?.actor.hide();
        this.actor.opacity = 0;
        this.actor.translation_y = 37;
        this.actor.set_scale(0.90, 0.87);
        this.actor.ease({ opacity: 255, translation_y: 0, scale_x: 1, scale_y: 1,
            duration: 370, mode: Clutter.AnimationMode.EASE_OUT_QUART, onComplete: () => {
                if (this._visibilityTarget && this._lens) {
                    this._lens.actor.opacity = 0;
                    this._lens.actor.show();
                    this._lens.actor.ease({opacity: 255, duration: 100, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
                }
            } });
    }

    _animateOut() {
        this._visibilityTarget = false;
        this._setDockInput(false);
        this._lens?.actor.hide();
        this.actor.remove_all_transitions();
        if (!this._animationsEnabled()) {
            this.actor.hide();
            return;
        }
        this.actor.ease({ opacity: 0, translation_y: 44, scale_x: 0.94, scale_y: 0.81,
            duration: 210, mode: Clutter.AnimationMode.EASE_IN_QUAD,
            onComplete: () => { if (!this._visibilityTarget) this.actor.hide(); } });
    }

    destroy() {
        this._disposed = true;
        this._cancelReveal();
        this._cancelHide();
        for (const [window, signal] of this._windowSignals)
            window.disconnect(signal);
        this._windowSignals = [];
        this._hideTooltip();
        this._tooltip.destroy();
        this._closeAppMenu();
        this._appearanceMonitor?.cancel();
        if (this._dragDropIdle)
            GLib.source_remove(this._dragDropIdle);
        if (this._idle)
            GLib.source_remove(this._idle);
        for (const [object, signal] of this._connections)
            object.disconnect(signal);
        Main.layoutManager.removeChrome(this._revealEdge);
        this._revealEdge.destroy();
        Main.layoutManager.removeChrome(this.actor);
        this._status.destroy();
        this._lens?.destroy();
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
    indicator._run(['show']);
}

function disable() {
    if (indicator) {
        indicator.destroy();
        indicator = null;
    }
}
