#!/usr/bin/env python3
"""Nexora: a native Linux desktop activity capsule."""
import argparse
import ast
import operator
import codecs
import ctypes
import ctypes.util
import json
import math
import os
import sys
import shutil
import shlex
import re
import threading
from collections import deque
import time
from pathlib import Path

from PyQt6 import QtCore, QtDBus, QtGui, QtNetwork, QtWidgets

VERSION = '0.9.2'
SERVER = f'nexora-{os.getuid()}'
MPRIS = 'org.mpris.MediaPlayer2.'
PLAYER_PATH = '/org/mpris/MediaPlayer2'
PLAYER = 'org.mpris.MediaPlayer2.Player'
PROPERTIES = 'org.freedesktop.DBus.Properties'


class Media(QtCore.QObject):
    changed = QtCore.pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bus = QtDBus.QDBusConnection.sessionBus()
        self.service = None
        self.properties = {}
        self.position_time = time.monotonic()
        self.debounce = QtCore.QTimer(self, singleShot=True, interval=120)
        self.debounce.timeout.connect(self.refresh)
        if self.bus.isConnected():
            self.bus.connect('org.freedesktop.DBus', '/org/freedesktop/DBus',
                             'org.freedesktop.DBus', 'NameOwnerChanged', self.owner_changed)
            self.bus.connect('', PLAYER_PATH, PROPERTIES, 'PropertiesChanged', self.schedule_refresh)
        self.refresh()

    @QtCore.pyqtSlot(str, str, str)
    def owner_changed(self, name, old_owner, new_owner):
        if name.startswith(MPRIS):
            self.schedule_refresh()

    @QtCore.pyqtSlot()
    def schedule_refresh(self):
        self.debounce.start()

    def refresh(self):
        if not self.bus.isConnected():
            return
        names = self.bus.interface().registeredServiceNames().value() or []
        services = sorted(name for name in names if name.startswith(MPRIS))
        if self.service in services:
            services.remove(self.service)
            services.insert(0, self.service)
        selected = None
        properties = {}
        for service in services:
            message = QtDBus.QDBusMessage.createMethodCall(service, PLAYER_PATH, PROPERTIES, 'GetAll')
            message.setArguments([PLAYER])
            reply = self.bus.call(message, QtDBus.QDBus.CallMode.Block, 150)
            args = reply.arguments()
            if reply.type() != QtDBus.QDBusMessage.MessageType.ReplyMessage or not args:
                continue
            values = args[0]
            if not isinstance(values, dict):
                continue
            if selected is None or values.get('PlaybackStatus') == 'Playing':
                selected, properties = service, values
            if values.get('PlaybackStatus') == 'Playing':
                break
        self.position_time = time.monotonic()
        if selected != self.service or properties != self.properties:
            self.service, self.properties = selected, properties
            self.changed.emit()

    @property
    def title(self):
        return str(self.properties.get('Metadata', {}).get('xesam:title', ''))

    @property
    def artist(self):
        artists = self.properties.get('Metadata', {}).get('xesam:artist', [])
        return ', '.join(str(artist) for artist in artists) if isinstance(artists, list) else str(artists)

    @property
    def playing(self):
        return self.properties.get('PlaybackStatus') == 'Playing'

    def timeline(self):
        try:
            length = int(self.properties.get('Metadata', {}).get('mpris:length', 0)) / 1000000
            position = int(self.properties.get('Position', 0)) / 1000000
            if self.playing and 'Position' in self.properties:
                position += max(0.0, time.monotonic() - self.position_time) * float(self.properties.get('Rate', 1.0))
            return max(0.0, min(length, position)), max(0.0, length)
        except (ValueError, TypeError, OverflowError):
            return 0.0, 0.0

    def control(self, action):
        if not self.service:
            return
        message = QtDBus.QDBusMessage.createMethodCall(self.service, PLAYER_PATH, PLAYER, action)
        self.bus.asyncCall(message)
        self.schedule_refresh()


def battery():
    for device in Path('/sys/class/power_supply').glob('*'):
        try:
            if (device / 'type').read_text().strip() == 'Battery':
                value = int((device / 'capacity').read_text().strip())
                return max(0, min(100, value))
        except (OSError, ValueError):
            continue
    return None


def charging():
    for device in Path('/sys/class/power_supply').glob('*'):
        try:
            if (device / 'type').read_text().strip() == 'Battery':
                return (device / 'status').read_text().strip() == 'Charging'
        except OSError:
            continue
    return False


def notify(summary, body):
    if shutil.which('notify-send'):
        QtCore.QProcess.startDetached('notify-send', ['-a', 'Nexora', '-i', 'nexora', summary, body])


class Text(QtWidgets.QLabel):
    """Single-line label that clips long track names within the capsule."""
    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setPen(self.palette().color(QtGui.QPalette.ColorRole.WindowText))
        text = self.fontMetrics().elidedText(self.text(), QtCore.Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft), text)


class Console(QtWidgets.QWidget):
    """A small, asynchronous shell command console inside Nexora."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.directory = Path.home()
        self.decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self.process = QtCore.QProcess(self)
        self.process.setProcessChannelMode(QtCore.QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.error)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        self.location = QtWidgets.QLabel(objectName='caption')
        layout.addWidget(self.location)
        self.output = QtWidgets.QPlainTextEdit(readOnly=True, objectName='consoleOutput')
        self.output.setMaximumBlockCount(300)
        self.output.setPlainText('Nexora Shell · Bash\nBir komut gir ve Enter’a bas.')
        layout.addWidget(self.output, 1)
        line = QtWidgets.QHBoxLayout()
        self.input = QtWidgets.QLineEdit(placeholderText='Komut yaz…', objectName='consoleInput')
        self.input.returnPressed.connect(self.run)
        line.addWidget(self.input, 1)
        self.run_button = QtWidgets.QPushButton('Çalıştır', objectName='primary')
        self.run_button.clicked.connect(self.run)
        line.addWidget(self.run_button)
        self.stop_button = QtWidgets.QPushButton('Durdur')
        self.stop_button.clicked.connect(self.process.kill)
        self.stop_button.setEnabled(False)
        line.addWidget(self.stop_button)
        layout.addLayout(line)
        self.update_location()

    def update_location(self):
        location = str(self.directory)
        home = str(Path.home())
        if location == home or location.startswith(home + '/'):
            location = '~' + location[len(home):]
        self.location.setText('KONSOL  ·  ' + location)

    def append(self, text):
        cursor = self.output.textCursor()
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self.output.setTextCursor(cursor)
        self.output.ensureCursorVisible()

    def run(self):
        if self.process.state() != QtCore.QProcess.ProcessState.NotRunning:
            return
        command = self.input.text().strip()
        if not command:
            return
        self.input.clear()
        if command == 'clear':
            self.output.clear()
            return
        self.append('\n$ ' + command + '\n')
        try:
            words = shlex.split(command)
        except ValueError as error:
            self.append(str(error) + '\n')
            return
        if words and words[0] == 'cd' and len(words) <= 2:
            target = Path(words[1]).expanduser() if len(words) == 2 else Path.home()
            if not target.is_absolute():
                target = self.directory / target
            if target.is_dir():
                self.directory = target.resolve()
                self.update_location()
            else:
                self.append('Dizin bulunamadı.\n')
            return
        self.decoder.reset()
        self.process.setWorkingDirectory(str(self.directory))
        self.process.setStandardInputFile('/dev/null')
        self.run_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.process.start('/bin/bash', ['-c', command])

    def read_output(self):
        data = self.decoder.decode(bytes(self.process.readAllStandardOutput()))
        self.append(data[-32768:])

    def finished(self, code, status):
        self.read_output()
        self.append(self.decoder.decode(b"", final=True))
        self.append(f'\n[Çıkış: {code}]\n')
        self.run_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def error(self, error):
        if error == QtCore.QProcess.ProcessError.FailedToStart:
            self.append('Komut başlatılamadı.\n')
            self.run_button.setEnabled(True)
            self.stop_button.setEnabled(False)


class OutsideClickWatcher(QtCore.QObject):
    """Listen for XInput2 raw button presses only while the island is open."""
    pressed = QtCore.pyqtSignal()

    class EventMask(ctypes.Structure):
        _fields_ = [('deviceid', ctypes.c_int), ('mask_len', ctypes.c_int),
                    ('mask', ctypes.POINTER(ctypes.c_ubyte))]

    class Cookie(ctypes.Structure):
        _fields_ = [('type', ctypes.c_int), ('serial', ctypes.c_ulong), ('send_event', ctypes.c_int),
                    ('display', ctypes.c_void_p), ('extension', ctypes.c_int), ('evtype', ctypes.c_int),
                    ('cookie', ctypes.c_uint), ('data', ctypes.c_void_p)]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.display = None
        self.notifier = None
        self.available = False
        if QtWidgets.QApplication.platformName() != 'xcb':
            return
        try:
            self.x11 = ctypes.CDLL(ctypes.util.find_library('X11') or 'libX11.so.6')
            self.xi = ctypes.CDLL(ctypes.util.find_library('Xi') or 'libXi.so.6')
            self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.x11.XOpenDisplay.restype = ctypes.c_void_p
            self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
            self.x11.XConnectionNumber.argtypes = [ctypes.c_void_p]
            self.x11.XPending.argtypes = [ctypes.c_void_p]
            self.x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            self.x11.XFlush.argtypes = [ctypes.c_void_p]
            self.xi.XIQueryVersion.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
            self.xi.XISelectEvents.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(self.EventMask), ctypes.c_int]
            self.available = True
        except OSError:
            pass

    def start(self):
        if not self.available or self.display:
            return
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            return
        major, minor = ctypes.c_int(2), ctypes.c_int(0)
        if self.xi.XIQueryVersion(self.display, ctypes.byref(major), ctypes.byref(minor)) != 0:
            self.stop()
            return
        raw_button_press = 15
        mask = (ctypes.c_ubyte * 2)()
        mask[raw_button_press // 8] = 1 << (raw_button_press % 8)
        event_mask = self.EventMask(1, len(mask), mask)  # XIAllMasterDevices
        root = self.x11.XDefaultRootWindow(self.display)
        if self.xi.XISelectEvents(self.display, root, ctypes.byref(event_mask), 1) != 0:
            self.stop()
            return
        self.x11.XFlush(self.display)
        self.notifier = QtCore.QSocketNotifier(self.x11.XConnectionNumber(self.display), QtCore.QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(self.read_events)

    def read_events(self, *_):
        pressed = False
        event = (ctypes.c_long * 24)()
        while self.display and self.x11.XPending(self.display):
            self.x11.XNextEvent(self.display, ctypes.byref(event))
            cookie = ctypes.cast(ctypes.byref(event), ctypes.POINTER(self.Cookie)).contents
            if cookie.type == 35 and cookie.evtype == 15:  # GenericEvent, XI_RawButtonPress
                pressed = True
        if pressed:
            self.pressed.emit()

    def stop(self):
        if self.notifier is not None:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
            self.notifier = None
        if self.display:
            self.x11.XCloseDisplay(self.display)
            self.display = None


class ControlTile(QtWidgets.QPushButton):
    """Small stateful glass tile with an event-driven color transition."""
    def __init__(self, text):
        super().__init__(text)
        self.motion = True
        self._amount = 0.0
        self._transition = QtCore.QVariantAnimation(self)
        self._transition.setDuration(220)
        self._transition.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
        self._transition.valueChanged.connect(self._paint_state)
        self._paint_state(0.0)

    def _paint_state(self, value):
        self._amount = float(value)
        mix = self._amount
        red = round(26 + 28 * mix)
        green = round(31 + 65 * mix)
        blue = round(39 + 104 * mix)
        self.setStyleSheet(f"""QPushButton {{ background-color: rgba({red},{green},{blue},235); border: 1px solid rgba(194,222,255,{35+round(105*mix)}); border-radius: 14px; padding: 12px; color: #f5f8ff; }} QPushButton:hover {{ border-color: rgba(220,239,255,150); }} QPushButton:pressed {{ border-color: #9fc5ff; }} QPushButton:disabled {{ color: #7e8ba0; }}""")

    def set_active(self, active):
        target = 1.0 if active else 0.0
        if self._transition.state() == QtCore.QAbstractAnimation.State.Running:
            self._transition.stop()
        if not self.motion or abs(self._amount-target) < .001:
            self._paint_state(target)
            return
        self._transition.setStartValue(self._amount)
        self._transition.setEndValue(target)
        self._transition.start()


class QuickPanel(QtWidgets.QWidget):
    """Event-driven controls for the actual Linux desktop session."""
    open_network = QtCore.pyqtSignal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self.processes = set()
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.shutdown)
        self.muted = False
        self.wifi_enabled = False
        self.dark = False
        self.quiet = False
        self.bluetooth_enabled = None
        self.mic_muted = False
        self.brightness_value = None
        self.volume_value = None
        self._closing = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 8)
        self.date = QtWidgets.QLabel(objectName='title')
        layout.addWidget(self.date)
        volume = QtWidgets.QFrame(objectName='card')
        row = QtWidgets.QHBoxLayout(volume)
        self.mute = QtWidgets.QPushButton('Ses')
        self.mute.setEnabled(False)
        self.mute.clicked.connect(lambda: self.run('wpctl', ['set-mute', '@DEFAULT_AUDIO_SINK@', 'toggle'], self.refresh_volume))
        row.addWidget(self.mute)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.sliderReleased.connect(self.set_volume)
        self.slider.actionTriggered.connect(lambda _: QtCore.QTimer.singleShot(0, self._keyboard_volume))
        self.slider.valueChanged.connect(lambda value: self.level.setText(f'%{value}'))
        self.slider.setEnabled(False)
        row.addWidget(self.slider, 1)
        self.level = QtWidgets.QLabel('–')
        row.addWidget(self.level)
        layout.addWidget(volume)
        brightness = QtWidgets.QFrame(objectName='card')
        brightness_row = QtWidgets.QHBoxLayout(brightness)
        brightness_label = QtWidgets.QLabel('Parlaklık')
        brightness_row.addWidget(brightness_label)
        self.brightness_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(1, 100)
        self.brightness_slider.setEnabled(False)
        self.brightness_slider.sliderReleased.connect(self.set_brightness)
        self.brightness_slider.actionTriggered.connect(lambda _: QtCore.QTimer.singleShot(0, self._keyboard_brightness))
        self.brightness_slider.valueChanged.connect(lambda value: self.brightness_level.setText(f'%{value}'))
        brightness_row.addWidget(self.brightness_slider, 1)
        self.brightness_level = QtWidgets.QLabel('–')
        brightness_row.addWidget(self.brightness_level)
        layout.addWidget(brightness)
        self.brightness_card = brightness
        brightness.setVisible(False)
        tiles = QtWidgets.QGridLayout()
        self.wifi = ControlTile('Wi-Fi')
        self.wifi.clicked.connect(self.open_network.emit)
        self.wifi.setEnabled(False)
        self.theme = ControlTile('Görünüm')
        self.theme.clicked.connect(lambda: self.run('gsettings', ['set', 'org.gnome.desktop.interface', 'color-scheme', 'default' if self.dark else 'prefer-dark'], self.refresh_theme))
        self.theme.setEnabled(False)
        tiles.addWidget(self.wifi, 0, 0)
        tiles.addWidget(self.theme, 0, 1)
        self.bluetooth = ControlTile('Bluetooth · —')
        self.bluetooth.setEnabled(False)
        self.bluetooth.clicked.connect(self.toggle_bluetooth)
        tiles.addWidget(self.bluetooth, 1, 0)
        display = QtWidgets.QPushButton('Ekran ayarları')
        display.setEnabled(bool(shutil.which('gnome-control-center')))
        display.clicked.connect(lambda: QtCore.QProcess.startDetached('gnome-control-center', ['display']))
        tiles.addWidget(display, 1, 1)
        self.quiet_button = ControlTile('Bildirimler')
        self.quiet_button.clicked.connect(lambda: self.run('gsettings', ['set', 'org.gnome.desktop.notifications', 'show-banners', 'true' if self.quiet else 'false'], self.refresh_quiet))
        self.quiet_button.setEnabled(False)
        tiles.addWidget(self.quiet_button, 2, 0)
        self.microphone = ControlTile('Mikrofon')
        self.microphone.setEnabled(False)
        self.microphone.clicked.connect(lambda: self.run('wpctl', ['set-mute', '@DEFAULT_AUDIO_SOURCE@', 'toggle'], self.refresh_microphone))
        tiles.addWidget(self.microphone, 2, 1)
        layout.addLayout(tiles)
        self.error = QtWidgets.QLabel(objectName='secondary')
        layout.addWidget(self.error)

    def run(self, program, args, callback=None, on_error=None):
        if self._closing:
            return
        if not shutil.which(program):
            self.error.setText(f'{program} kullanılamıyor')
            if on_error:
                on_error()
            return
        process = QtCore.QProcess(self)
        self.processes.add(process)
        def finished(code, status):
            output = bytes(process.readAllStandardOutput()).decode(errors='replace').strip()
            if code == 0:
                if callback:
                    callback(output)
            else:
                self.error.setText(f'{program}: işlem tamamlanamadı')
                if on_error:
                    on_error()
            self.processes.discard(process)
            process.deleteLater()
        process.finished.connect(finished)
        def failed(error):
            if error == QtCore.QProcess.ProcessError.FailedToStart:
                self.error.setText(f'{program} başlatılamadı')
                if on_error:
                    on_error()
                self.processes.discard(process)
                process.deleteLater()
        process.errorOccurred.connect(failed)
        process.start(program, args)

    def shutdown(self):
        self._closing = True
        for process in list(self.processes):
            process.finished.disconnect()
            process.errorOccurred.disconnect()
            if process.state() != QtCore.QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(300)
        self.processes.clear()

    def refresh(self):
        self.date.setText(QtCore.QLocale(QtCore.QLocale.Language.Turkish).toString(QtCore.QDateTime.currentDateTime(), 'dddd, d MMMM  ·  HH:mm'))
        self.error.clear()
        self.refresh_volume()
        self.refresh_wifi()
        self.refresh_theme()
        self.refresh_quiet()
        self.refresh_bluetooth()
        self.refresh_brightness()
        self.refresh_microphone()

    def refresh_microphone(self, *_):
        def update(output):
            self.mic_muted = "[MUTED]" in output
            self.microphone.setText("Mikrofon kapalı" if self.mic_muted else "Mikrofon açık")
            self.microphone.setEnabled(True)
            self.microphone.set_active(not self.mic_muted)
        self.run("wpctl", ["get-volume", "@DEFAULT_AUDIO_SOURCE@"], update)

    def refresh_quiet(self, *_):
        def update(output):
            self.quiet = output == "false"
            self.quiet_button.setText("Rahatsız etmeyin · açık" if self.quiet else "Bildirimler · açık")
            self.quiet_button.setEnabled(True)
            self.quiet_button.set_active(self.quiet)
        self.run("gsettings", ["get", "org.gnome.desktop.notifications", "show-banners"], update)

    def refresh_volume(self, *_):
        def update(output):
            try:
                value = round(float(output.split()[1]) * 100)
            except (IndexError, ValueError):
                return
            self.muted = '[MUTED]' in output
            self.volume_value = min(100, max(0, value))
            self.slider.setValue(self.volume_value)
            self.level.setText(f'%{value}')
            self.mute.setText('Sessiz' if self.muted else 'Ses açık')
            self.slider.setEnabled(True)
            self.mute.setEnabled(True)
        self.run('wpctl', ['get-volume', '@DEFAULT_AUDIO_SINK@'], update)

    def _keyboard_volume(self):
        if not self.slider.isSliderDown():
            self.set_volume()

    def set_volume(self):
        if self.slider.value() == self.volume_value:
            return
        self.volume_value = self.slider.value()
        self.run('wpctl', ['set-volume', '@DEFAULT_AUDIO_SINK@', f'{self.slider.value()}%'], self.refresh_volume)

    def refresh_wifi(self, *_):
        def update(output):
            self.wifi_enabled = output == 'enabled'
            self.wifi.setText('Wi-Fi açık' if self.wifi_enabled else 'Wi-Fi kapalı')
            self.wifi.setEnabled(True)
            self.wifi.set_active(self.wifi_enabled)
        self.run('nmcli', ['radio', 'wifi'], update)

    def refresh_theme(self, *_):
        def update(output):
            self.dark = 'prefer-dark' in output
            self.theme.setText('Koyu görünüm' if self.dark else 'Açık görünüm')
            self.theme.setEnabled(True)
            self.theme.set_active(self.dark)
        self.run('gsettings', ['get', 'org.gnome.desktop.interface', 'color-scheme'], update)

    def refresh_bluetooth(self, *_):
        if not shutil.which('bluetoothctl'):
            self.bluetooth.setText('Bluetooth kullanılamıyor')
            return
        def update(output):
            match = re.search(r'^\s*Powered:\s*(yes|no)\b', output, re.MULTILINE)
            self.bluetooth_enabled = None if not match else match.group(1) == 'yes'
            self.bluetooth.setEnabled(match is not None)
            self.bluetooth.setText('Bluetooth · açık' if self.bluetooth_enabled else
                                   'Bluetooth · kapalı' if match else 'Bluetooth kullanılamıyor')
        self.run('bluetoothctl', ['show'], update)

    def toggle_bluetooth(self):
        if self.bluetooth_enabled is not None:
            self.run('bluetoothctl', ['power', 'off' if self.bluetooth_enabled else 'on'], self.refresh_bluetooth)

    def brightness_arguments(self, method):
        return ['call', '--session', '--dest', 'org.gnome.SettingsDaemon.Power',
                '--object-path', '/org/gnome/SettingsDaemon/Power',
                '--method', 'org.freedesktop.DBus.Properties.' + method,
                'org.gnome.SettingsDaemon.Power.Screen', 'Brightness']

    def refresh_brightness(self, *_):
        if not shutil.which('gdbus') or not any(Path('/sys/class/backlight').glob('*')):
            return
        def update(output):
            match = re.search(r'<(-?\d+)>', output)
            if match is None or int(match.group(1)) < 0:
                return
            self.brightness_value = min(100, int(match.group(1)))
            self.brightness_slider.setValue(max(1, self.brightness_value))
            self.brightness_level.setText(f'%{self.brightness_value}')
            self.brightness_slider.setEnabled(True)
            self.brightness_card.show()
        self.run('gdbus', self.brightness_arguments('Get'), update)

    def _keyboard_brightness(self):
        if not self.brightness_slider.isSliderDown():
            self.set_brightness()

    def set_brightness(self):
        value = self.brightness_slider.value()
        if value == self.brightness_value:
            return
        self.brightness_value = value
        self.run('gdbus', self.brightness_arguments('Set') + [f'<int32 {value}>'], self.refresh_brightness)


class NetworkPage(QtWidgets.QWidget):
    def __init__(self, controls, go_back):
        super().__init__()
        self.controls = controls
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 5)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel('Wi-Fi', objectName='title'), 1)
        self.toggle = ControlTile('Durum kontrol ediliyor')
        self.toggle.setEnabled(False)
        self.toggle.clicked.connect(self.toggle_wifi)
        top.addWidget(self.toggle)
        layout.addLayout(top)
        self.summary = QtWidgets.QLabel('Yakındaki ağlar', objectName='caption')
        layout.addWidget(self.summary)
        self.networks = QtWidgets.QListWidget()
        self.networks.setStyleSheet('QListWidget { background: transparent; border: 0; color: #f1f5fc; font-size: 13px; } QListWidget::item { padding: 10px; margin: 3px; background: rgba(108,135,180,14); border: 1px solid rgba(195,217,255,24); border-radius: 12px; } QListWidget::item:selected { background: rgba(102,161,242,75); }')
        layout.addWidget(self.networks, 1)
        row = QtWidgets.QHBoxLayout()
        back = QtWidgets.QPushButton('‹  Kontroller')
        back.clicked.connect(go_back)
        row.addWidget(back)
        refresh = QtWidgets.QPushButton('Yenile')
        refresh.clicked.connect(self.refresh)
        row.addWidget(refresh)
        settings = QtWidgets.QPushButton('Ağ ayarları')
        settings.clicked.connect(lambda: QtCore.QProcess.startDetached('gnome-control-center', ['wifi']))
        row.addWidget(settings)
        layout.addLayout(row)
        self.networks.itemActivated.connect(lambda _: QtCore.QProcess.startDetached('gnome-control-center', ['wifi']))

    def refresh(self):
        self.toggle.setEnabled(False)
        self.controls.run('nmcli', ['radio', 'wifi'], self.update_state, lambda: self.summary.setText('Wi-Fi bilgisi kullanılamıyor'))

    def update_state(self, output):
        self.controls.wifi_enabled = output.strip() == 'enabled'
        enabled = self.controls.wifi_enabled
        self.toggle.setText('Açık' if enabled else 'Kapalı')
        self.toggle.setEnabled(True)
        self.toggle.set_active(enabled)
        self.networks.clear()
        if enabled:
            self.summary.setText('Yakındaki ağlar yükleniyor…')
            self.controls.run('nmcli', ['-t', '-e', 'yes', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list', '--rescan', 'no'], self.update_networks, lambda: self.summary.setText('Ağ listesi alınamadı'))
        else:
            self.summary.setText('Wi-Fi kapalı')

    def update_networks(self, output):
        self.networks.clear()
        seen = set()
        for line in output.splitlines():
            fields = re.split(r'(?<!\\):', line)
            if len(fields) != 4:
                continue
            active, ssid, strength, security = fields
            ssid = ssid.replace(r'\:', ':').replace(r'\\', '\\')
            if not ssid or ssid in seen:
                continue
            seen.add(ssid)
            prefix = '●  ' if active == '*' else '○  '
            label = f'{prefix}{ssid}   ·   %{strength}   {"🔒" if security and security != "--" else ""}'
            self.networks.addItem(label)
            if len(seen) >= 18:
                break
        self.summary.setText('Yakındaki ağlar' if seen else 'Görünür ağ bulunamadı')

    def toggle_wifi(self):
        self.toggle.setEnabled(False)
        self.controls.run('nmcli', ['radio', 'wifi', 'off' if self.controls.wifi_enabled else 'on'], lambda _: self.refresh(), self.refresh)


class FileSearchSignals(QtCore.QObject):
    results = QtCore.pyqtSignal(int, object, bool)


class FileSearch(QtCore.QRunnable):
    """Bounded XDG folder search on explicit requests only. No persistent index."""
    def __init__(self, query, generation, stop_event, roots):
        super().__init__()
        self.query = query.casefold()
        self.generation = generation
        self.stop_event = stop_event
        self.roots = roots
        self.signals = FileSearchSignals()

    def run(self):
        paths = deque((root, 0) for root in self.roots)
        matches = []
        entries = 0
        deadline = time.monotonic() + 0.75
        limited = False
        while paths and not self.stop_event.is_set():
            if entries >= 6000 or time.monotonic() >= deadline or len(matches) >= 40:
                limited = True
                break
            root, depth = paths.popleft()
            try:
                with os.scandir(root) as entries_iter:
                    for entry in entries_iter:
                        entries += 1
                        if self.stop_event.is_set():
                            return
                        if entries >= 6000 or time.monotonic() >= deadline or len(matches) >= 40:
                            limited = True
                            break
                        if entry.name.startswith('.'):
                            continue
                        try:
                            is_dir = entry.is_dir(follow_symlinks=False)
                            if self.query in entry.name.casefold() and (is_dir or entry.is_file(follow_symlinks=False)):
                                matches.append((entry.path, is_dir))
                            if is_dir and depth < 5:
                                paths.append((entry.path, depth + 1))
                        except OSError:
                            continue
            except OSError:
                continue
            if limited:
                break
        matches.sort(key=lambda result: (not Path(result[0]).name.casefold().startswith(self.query),
                                         Path(result[0]).name.casefold()))
        if not self.stop_event.is_set():
            self.signals.results.emit(self.generation, matches[:18], limited)


class SearchPanel(QtWidgets.QWidget):
    """Search local installed apps and evaluate small arithmetic expressions."""
    operations = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                  ast.Div: operator.truediv, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}

    def __init__(self, launched, parent=None):
        super().__init__(parent)
        self.launched = launched
        self.apps = None
        self.file_generation = 0
        self.file_cancel = None
        self.file_timer = QtCore.QTimer(self, singleShot=True, interval=220)
        self.file_timer.timeout.connect(self.start_file_search)
        self.file_pool = QtCore.QThreadPool.globalInstance()
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.cancel_file_search)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 8)
        self.input = QtWidgets.QLineEdit(placeholderText='Uygulama ara veya hesapla…')
        self.input.setStyleSheet('background: rgba(220,235,255,38); border: 1px solid rgba(230,240,255,65); border-radius: 14px; padding: 13px; font-size: 15px;')
        self.input.textChanged.connect(self.update_results)
        self.input.returnPressed.connect(self.activate)
        self.input.installEventFilter(self)
        layout.addWidget(self.input)
        self.hint = QtWidgets.QLabel('Uygulamalar · hesaplama · dosya: <ad>')
        self.hint.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.hint.setObjectName('secondary')
        layout.addWidget(self.hint)
        self.results = QtWidgets.QListWidget()
        self.results.setStyleSheet('QListWidget { background: transparent; border: 0; outline: 0; } QListWidget::item { padding: 8px; border-radius: 10px; } QListWidget::item:selected { background: rgba(190,220,255,55); }')
        self.results.itemActivated.connect(lambda _: self.activate())
        self.results.setIconSize(QtCore.QSize(22, 22))
        layout.addWidget(self.results, 1)

    def _calculate(self, value):
        def walk(node):
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                result = node.value
            elif isinstance(node, ast.BinOp) and type(node.op) in self.operations:
                result = self.operations[type(node.op)](walk(node.left), walk(node.right))
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                result = walk(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
            else:
                raise ValueError()
            if abs(result) > 1e15:
                raise ValueError()
            return result
        if len(value) > 60 or not any(char in value for char in '+-*/%'):
            return None
        try:
            return str(walk(ast.parse(value, mode='eval').body))
        except (ValueError, SyntaxError, ArithmeticError):
            return None

    def prepare(self):
        if self.apps is None:
            try:
                from gi.repository import Gio
                self.apps = sorted((app for app in Gio.AppInfo.get_all() if app.should_show()), key=lambda app: app.get_display_name().casefold())
            except ImportError:
                self.apps = []
        self.input.clear()
        self.update_results('')

    def eventFilter(self, watched, event):
        if watched is self.input and event.type() == QtCore.QEvent.Type.KeyPress:
            key = event.key()
            if key in (QtCore.Qt.Key.Key_Down, QtCore.Qt.Key.Key_Up,
                       QtCore.Qt.Key.Key_PageDown, QtCore.Qt.Key.Key_PageUp):
                count = self.results.count()
                if count:
                    offset = {QtCore.Qt.Key.Key_Down: 1, QtCore.Qt.Key.Key_Up: -1,
                              QtCore.Qt.Key.Key_PageDown: 6, QtCore.Qt.Key.Key_PageUp: -6}[key]
                    self.results.setCurrentRow(max(0, min(count - 1, self.results.currentRow() + offset)))
                return True
            if key == QtCore.Qt.Key.Key_Escape:
                self.cancel_file_search()
                self.launched()
                return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        self.cancel_file_search()
        super().hideEvent(event)

    def cancel_file_search(self):
        self.file_timer.stop()
        self.file_generation += 1
        if self.file_cancel is not None:
            self.file_cancel.set()
            self.file_cancel = None

    def start_file_search(self):
        query = self.input.text().strip().partition(':')[2].strip()
        locations = (QtCore.QStandardPaths.StandardLocation.DesktopLocation,
                     QtCore.QStandardPaths.StandardLocation.DocumentsLocation,
                     QtCore.QStandardPaths.StandardLocation.DownloadLocation,
                     QtCore.QStandardPaths.StandardLocation.PicturesLocation,
                     QtCore.QStandardPaths.StandardLocation.MusicLocation,
                     QtCore.QStandardPaths.StandardLocation.MoviesLocation)
        roots = set()
        for location in locations:
            path = QtCore.QStandardPaths.writableLocation(location)
            if path and Path(path).is_dir() and Path(path).resolve() != Path.home().resolve():
                roots.add(str(Path(path).resolve()))
        self.file_cancel = threading.Event()
        work = FileSearch(query, self.file_generation, self.file_cancel, sorted(roots))
        work.signals.results.connect(self.file_results)
        self.file_pool.start(work)

    @QtCore.pyqtSlot(int, object, bool)
    def file_results(self, generation, matches, limited):
        if generation != self.file_generation:
            return
        self.results.clear()
        self.matches = []
        for path, is_dir in matches:
            self.matches.append(('file', path))
            item = QtWidgets.QListWidgetItem(f'{Path(path).name}  ·  {Path(path).parent.name}')
            item.setToolTip(path)
            item.setIcon(QtGui.QIcon.fromTheme('folder' if is_dir else 'text-x-generic'))
            self.results.addItem(item)
        if self.matches:
            self.results.setCurrentRow(0)
        status = f'{len(matches)} sonuç' if matches else 'Dosya bulunamadı'
        self.hint.setText(status + (' · sınırlı tarama' if limited else '') + ' · Enter ile aç')

    def update_results(self, query):
        self.cancel_file_search()
        self.results.clear()
        self.matches = []
        query = query.strip().casefold()
        if query.startswith(('dosya:', 'file:')):
            if len(query.partition(':')[2].strip()) < 2:
                self.hint.setText('Dosya adından en az iki karakter yaz')
            else:
                self.hint.setText('Kişisel klasörlerde aranıyor…')
                self.file_timer.start()
            return
        self.hint.setText('↑ ↓ seç · Enter aç · dosya: <ad>')

        result = self._calculate(query)
        if result is not None:
            self.matches.append(('calculation', result))
            self.results.addItem('=  ' + result)
        for app in (self.apps or []):
            if query not in app.get_display_name().casefold():
                continue
            if len(self.matches) >= 12:
                break
            self.matches.append(('app', app))
            item = QtWidgets.QListWidgetItem(app.get_display_name())
            icon = app.get_icon()
            if icon and hasattr(icon, 'get_names'):
                item.setIcon(QtGui.QIcon.fromTheme(icon.get_names()[0]))
            self.results.addItem(item)
        if self.matches:
            self.results.setCurrentRow(0)

    def activate(self):
        row = self.results.currentRow()
        if row < 0 or row >= len(self.matches):
            return
        kind, value = self.matches[row]
        if kind == 'calculation':
            QtWidgets.QApplication.clipboard().setText(value)
            self.hint.setText('Sonuç panoya kopyalandı')
        elif kind == 'file':
            if QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(value)):
                self.launched()
        else:
            try:
                value.launch([], None)
                self.launched()
            except Exception:
                return


class Island(QtWidgets.QWidget):
    def __init__(self, edge=None):
        flags = (QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.Tool |
                 QtCore.Qt.WindowType.WindowStaysOnTopHint)
        super().__init__(None, flags)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle('Nexora')
        self.settings = QtCore.QSettings('Nexora', 'Nexora')
        self.edge = edge or self.settings.value('edge', 'top')
        if self.edge not in ('top', 'bottom'):
            self.edge = 'top'
        self.reduced_motion = self.settings.value('reducedMotion', False, type=bool)
        self.duration = max(1, min(1440, self.settings.value('duration', 25, type=int)))
        self.deadline = None
        self.completed = False
        self.expanded = False
        self.console_open = False
        self.outside_clicks = OutsideClickWatcher(self)
        self.outside_clicks.pressed.connect(self.collapse_if_outside)
        self.power = battery()
        self.is_charging = charging()
        self.media = Media(self)
        self.media.changed.connect(self.update_media)
        self.animation = QtCore.QPropertyAnimation(self, b'geometry', self)
        self.animation.setDuration(410)
        self.animation.setEasingCurve(QtCore.QEasingCurve.Type.OutQuart)
        self.setStyleSheet('''
            QWidget { color: #f2f4f8; font-family: "Inter", "DejaVu Sans", sans-serif; font-size: 12px; }
            QLabel#caption { color: #a5aebf; font-size: 10px; font-weight: 600; }
            QLabel#title { color: #f0f3fa; font-size: 14px; font-weight: 700; }
            QLabel#secondary { color: #a7b1c2; font-size: 11px; }
            QLabel#number { color: #b8d7ff; font-size: 18px; font-weight: 700; }
            QPushButton { background: rgba(215, 231, 255, 25); border: 1px solid rgba(215, 231, 255, 43); border-radius: 12px; padding: 8px 12px; font-weight: 600; }
            QPushButton:hover { background: #343e4e; border-color: #4c5d75; }
            QPushButton:pressed { background: #425167; }
            QPushButton:disabled { color: #626b7a; background: #1b2029; border-color: #252c36; }
            QPushButton#header { background: transparent; border: 0; padding: 0 12px; font-size: 12px; }
            QPushButton#header:hover, QPushButton#header:pressed, QPushButton#header:focus { background: transparent; border: 0; outline: 0; }
            QPushButton#primary { background: #b8d7ff; color: #142031; border: 0; }
            QPushButton#primary:hover { background: #d0e5ff; }
            QFrame#card { background: rgba(126, 153, 193, 14); border: 1px solid rgba(232, 240, 255, 29); border-radius: 20px; }
            QPlainTextEdit#consoleOutput, QLineEdit#consoleInput { background: rgba(4, 11, 23, 128); border: 1px solid rgba(210, 230, 255, 48); border-radius: 11px; padding: 9px; font-family: "DejaVu Sans Mono"; font-size: 11px; color: #dcecff; selection-background-color: #426490; }
            QProgressBar { border: 0; border-radius: 3px; background: #343e4e; }
            QProgressBar::chunk { border-radius: 3px; background: #b8d7ff; }
        ''')
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(19, 2, 19, 7)
        root.setSpacing(5)
        root.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetNoConstraint)
        self.header = QtWidgets.QPushButton(objectName='header', cursor=QtCore.Qt.CursorShape.PointingHandCursor)
        self.header.setFixedHeight(30)
        self.header.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.header.clicked.connect(self.toggle)
        root.addWidget(self.header)
        self.details = QtWidgets.QWidget()
        details = QtWidgets.QVBoxLayout(self.details)
        details.setContentsMargins(5, 0, 5, 5)
        details.setSpacing(8)

        media_card, media_layout = self.card('ŞİMDİ ÇALINIYOR')
        self.track = Text('Etkin medya yok')
        self.track.setObjectName('title')
        self.artist = Text('Bir medya oynatıcı aç')
        self.artist.setObjectName('secondary')
        media_row = QtWidgets.QHBoxLayout()
        self.art = QtWidgets.QLabel('♫')
        self.art.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.art.setFixedSize(57, 57)
        self.art.setStyleSheet('background: #202630; color: #c2d7fa; border-radius: 15px; font-size: 23px;')
        self.art_url = None
        media_row.addWidget(self.art)
        media_text = QtWidgets.QVBoxLayout()
        media_text.addWidget(self.track)
        media_text.addWidget(self.artist)
        media_row.addLayout(media_text, 1)
        media_layout.addLayout(media_row)
        controls = QtWidgets.QHBoxLayout()
        self.media_buttons = {}
        for text, action, name in [('◀◀', 'Previous', 'Önceki'), ('▶', 'PlayPause', 'Oynat veya duraklat'), ('▶▶', 'Next', 'Sonraki')]:
            button = QtWidgets.QPushButton(text, toolTip=name, accessibleName=name)
            button.clicked.connect(lambda checked=False, value=action: self.media.control(value))
            self.media_buttons[action] = button
            controls.addWidget(button)
        media_layout.addLayout(controls)
        self.track_progress = QtWidgets.QProgressBar(textVisible=False, maximum=1000)
        self.track_progress.setFixedHeight(4)
        media_layout.addWidget(self.track_progress)
        self.track_time = QtWidgets.QLabel('–:–', objectName='secondary')
        media_layout.addWidget(self.track_time)
        activity_row = QtWidgets.QHBoxLayout()
        activity_row.setSpacing(7)
        activity_row.addWidget(media_card, 3)

        focus_card, focus_layout = self.card('ODAK ZAMANI')
        focus_row = QtWidgets.QVBoxLayout()
        self.remaining_label = QtWidgets.QLabel(objectName='number')
        focus_row.addWidget(self.remaining_label, 1)
        self.timer_button = QtWidgets.QPushButton('Başlat', objectName='primary')
        self.timer_button.clicked.connect(self.toggle_timer)
        focus_row.addWidget(self.timer_button)
        focus_layout.addLayout(focus_row)
        self.progress = QtWidgets.QProgressBar(textVisible=False, maximum=1000)
        self.progress.setFixedHeight(6)
        focus_layout.addWidget(self.progress)
        activity_row.addWidget(focus_card, 2)
        details.addLayout(activity_row)
        footer = QtWidgets.QHBoxLayout()
        self.power_label = QtWidgets.QLabel(objectName='secondary')
        footer.addWidget(self.power_label, 1)
        settings = QtWidgets.QPushButton('Ayarlar', toolTip='Nexora ayarları')
        settings.clicked.connect(self.open_settings_panel)
        console_button = QtWidgets.QPushButton("⌘  Konsol")
        console_button.clicked.connect(self.open_console)
        footer.addWidget(console_button)
        quick_button = QtWidgets.QPushButton("Kontroller")
        quick_button.clicked.connect(self.open_quick)
        footer.addWidget(quick_button)
        footer.addWidget(settings)
        details.addLayout(footer)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.details)
        terminal_page = QtWidgets.QWidget()
        terminal_layout = QtWidgets.QVBoxLayout(terminal_page)
        terminal_layout.setContentsMargins(5, 0, 5, 5)
        terminal_card = QtWidgets.QFrame(objectName='card')
        terminal_card_layout = QtWidgets.QVBoxLayout(terminal_card)
        terminal_card_layout.setContentsMargins(0, 0, 0, 0)
        self.console = Console()
        terminal_card_layout.addWidget(self.console)
        terminal_layout.addWidget(terminal_card, 1)
        back = QtWidgets.QPushButton('‹  Etkinliklere dön')
        back.clicked.connect(self.close_console)
        terminal_layout.addWidget(back)
        self.stack.addWidget(terminal_page)
        quick_page = QtWidgets.QWidget()
        quick_layout = QtWidgets.QVBoxLayout(quick_page)
        quick_layout.setContentsMargins(5, 0, 5, 5)
        self.quick = QuickPanel()
        self.quick.open_network.connect(self.open_network)
        quick_layout.addWidget(self.quick)
        back_quick = QtWidgets.QPushButton('‹  Etkinliklere dön')
        back_quick.clicked.connect(self.close_console)
        quick_layout.addWidget(back_quick)
        self.stack.addWidget(quick_page)
        self.search_panel = SearchPanel(self.toggle)
        self.stack.addWidget(self.search_panel)
        calendar_page = QtWidgets.QWidget()
        calendar_layout = QtWidgets.QVBoxLayout(calendar_page)
        calendar_layout.setContentsMargins(12, 4, 12, 6)
        calendar_layout.setSpacing(10)
        self.calendar = QtWidgets.QCalendarWidget(gridVisible=False)
        self.calendar.setLocale(QtCore.QLocale(QtCore.QLocale.Language.Turkish))
        self.calendar.setVerticalHeaderFormat(QtWidgets.QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.calendar.setStyleSheet('''
            QCalendarWidget QWidget#qt_calendar_navigationbar { background: #202735; border-radius: 14px; }
            QCalendarWidget QToolButton { color: #eaf2ff; background: transparent; padding: 5px; font-weight: 600; }
            QCalendarWidget QAbstractItemView { background: transparent; color: #eff4ff; selection-background-color: #346fd3; selection-color: white; border: 0; outline: 0; }
            QCalendarWidget QAbstractItemView:enabled { alternate-background-color: rgba(210,225,255,10); }
            QCalendarWidget QMenu { background: #263650; }
            QCalendarWidget QSpinBox { background: transparent; color: white; }
        ''')
        self.calendar_summary = QtWidgets.QLabel(objectName='title')
        self.calendar_summary.setStyleSheet('font-size: 20px; font-weight: 700; color: #f7f9ff; padding: 6px 2px;')
        self.calendar.selectionChanged.connect(lambda: self.calendar_summary.setText(
            self.calendar.locale().toString(self.calendar.selectedDate(), 'dddd, d MMMM yyyy')))
        calendar_layout.addWidget(self.calendar_summary)
        calendar_layout.addWidget(self.calendar)
        back_calendar = QtWidgets.QPushButton('‹  Etkinliklere dön')
        back_calendar.clicked.connect(self.close_console)
        calendar_actions = QtWidgets.QHBoxLayout()
        today = QtWidgets.QPushButton('Bugün')
        today.clicked.connect(lambda: self.calendar.setSelectedDate(QtCore.QDate.currentDate()))
        calendar_actions.addWidget(back_calendar, 1)
        calendar_actions.addWidget(today)
        calendar_layout.addLayout(calendar_actions)
        self.stack.addWidget(calendar_page)
        self.network_page = NetworkPage(self.quick, self.open_quick)
        self.stack.addWidget(self.network_page)
        settings_page = QtWidgets.QWidget()
        preferences = QtWidgets.QVBoxLayout(settings_page)
        preferences.setContentsMargins(12, 5, 12, 7)
        heading = QtWidgets.QLabel('Ada ayarları', objectName='title')
        heading.setStyleSheet('font-size: 21px; font-weight: 700;')
        preferences.addWidget(heading)
        for title, callback in [('↑  Üst kenar', lambda: self.set_edge('top')), ('↓  Alt kenar', lambda: self.set_edge('bottom')), ('◈  Görünüm ve cam efektleri', launch_settings), ('◌  Hareket azaltma', self.toggle_motion)]:
            tile = QtWidgets.QPushButton(title)
            tile.setStyleSheet('text-align:left; padding: 13px; border-radius: 15px; background: #202734;')
            tile.clicked.connect(callback)
            preferences.addWidget(tile)
        back_settings = QtWidgets.QPushButton('‹  Etkinliklere dön')
        back_settings.clicked.connect(self.close_console)
        preferences.addWidget(back_settings)
        self.stack.addWidget(settings_page)
        root.addWidget(self.stack)
        self.stack.hide()
        self.content_effect = QtWidgets.QGraphicsOpacityEffect(self.stack)
        self.stack.setGraphicsEffect(self.content_effect)
        self.content_effect.setOpacity(1)
        self.content_effect.setEnabled(False)
        self.fade = QtCore.QPropertyAnimation(self.content_effect, b'opacity', self)
        self.fade.setDuration(280)
        self.fade.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
        self.fade.finished.connect(self.finish_transition)
        self.animation.finished.connect(self.finish_transition)

        self.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.media_tick = QtCore.QTimer(self, interval=1000)
        self.media_tick.timeout.connect(self.update_timeline)
        self.tick = QtCore.QTimer(self, interval=1000)
        self.tick.timeout.connect(self.update_timer)
        self.power_tick = QtCore.QTimer(self, interval=60000)
        self.power_tick.timeout.connect(self.refresh_power)
        if self.power is not None:
            self.power_tick.start()
        self.update_media()
        self.refresh_power()
        self.update_timer()
        self.setGeometry(self.target_rect(False))
        app = QtWidgets.QApplication.instance()
        for screen in app.screens():
            self.watch_screen(screen)
        app.screenAdded.connect(self.watch_screen)
        app.primaryScreenChanged.connect(self.reposition)

    def card(self, title):
        frame = QtWidgets.QFrame(objectName='card')
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(5)
        layout.addWidget(QtWidgets.QLabel(title, objectName='caption'))
        return frame, layout

    def watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self.reposition)
        self.reposition()

    def target_rect(self, expanded):
        area = QtWidgets.QApplication.primaryScreen().availableGeometry()
        width = min(area.width(), (590 if self.console_open else 510 if self.stack.currentIndex() in (3, 4, 6) else 475 if self.stack.currentIndex() in (2, 5) else 480) if expanded else 226)
        height = min(area.height(), (365 if self.console_open else 395 if self.stack.currentIndex() in (3, 4, 6) else 420 if self.stack.currentIndex() in (2, 5) else 250) if expanded else 40)
        x = area.x() + (area.width() - width) // 2
        y = area.y() if self.edge == 'top' else area.bottom() - height + 1
        return QtCore.QRect(x, y, width, height)

    def reposition(self, *_):
        self.animation.stop()
        self.fade.stop()
        self.setGeometry(self.target_rect(self.expanded))
        self.stack.setVisible(self.expanded)
        if not self.expanded:
            self.stack.setCurrentIndex(0)
        self.content_effect.setEnabled(False)
        self.update_timeline()
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        width, height = float(self.width()), float(self.height())
        if self.edge == 'bottom':
            painter.translate(0, height)
            painter.scale(1, -1)
        rect = QtCore.QRectF(0, 0, width, height)
        shoulder = min(16.0, width / 8.0)
        radius = min(27.0, (height - 2) / 2.0)
        outline = QtGui.QPainterPath()
        outline.moveTo(0, 0)
        outline.lineTo(width, 0)
        outline.cubicTo(width - 10, 0, width - shoulder, 8, width - shoulder, radius)
        outline.lineTo(width - shoulder, height - radius)
        outline.quadTo(width - shoulder, height - 1, width - shoulder - radius, height - 1)
        outline.lineTo(shoulder + radius, height - 1)
        outline.quadTo(shoulder, height - 1, shoulder, height - radius)
        outline.lineTo(shoulder, radius)
        outline.cubicTo(shoulder, 8, 10, 0, 0, 0)
        outline.closeSubpath()
        body = QtGui.QLinearGradient(rect.topLeft(), rect.bottomRight())
        body.setColorAt(0.0, QtGui.QColor(23, 29, 40, 255))
        body.setColorAt(.5, QtGui.QColor(6, 8, 13, 255))
        body.setColorAt(1.0, QtGui.QColor(16, 21, 31, 250))
        painter.fillPath(outline, body)
        rim = QtGui.QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim.setColorAt(0, QtGui.QColor(210, 229, 251, 135))
        rim.setColorAt(.45, QtGui.QColor(151, 171, 198, 28))
        rim.setColorAt(1, QtGui.QColor(182, 205, 239, 72))
        painter.setPen(QtGui.QPen(QtGui.QBrush(rim), 1.1))
        painter.drawPath(outline)

    def finish_transition(self):
        if self.animation.state() == QtCore.QAbstractAnimation.State.Running or self.fade.state() == QtCore.QAbstractAnimation.State.Running:
            return
        self.stack.setVisible(self.expanded)
        if not self.expanded:
            self.stack.setCurrentIndex(0)
        self.content_effect.setEnabled(False)
        self.update_timeline()

    def transition(self):
        if self.expanded:
            self.outside_clicks.start()
        else:
            self.outside_clicks.stop()
        self.update_header()
        self.animation.stop()
        self.fade.stop()
        if self.reduced_motion:
            self.reposition()
            return
        self.content_effect.setEnabled(True)
        self.stack.show()
        self.fade.setStartValue(0.0 if self.expanded else self.content_effect.opacity())
        self.fade.setEndValue(1.0 if self.expanded else 0.0)
        self.animation.setStartValue(self.geometry())
        target = self.target_rect(self.expanded)
        self.animation.setKeyValues([])
        self.animation.setStartValue(self.geometry())
        self.animation.setEndValue(target)
        if self.expanded:
            # Short, controlled settle rather than a large geometry overshoot.
            overshoot = QtCore.QRect(target).adjusted(-4, 0, 4, 3)
            if self.edge == 'bottom':
                overshoot = QtCore.QRect(target).adjusted(-4, -3, 4, 0)
            self.animation.setKeyValueAt(0.88, overshoot)
        self.animation.start()
        self.fade.start()

    def toggle(self):
        self.expanded = not self.expanded
        if not self.expanded:
            self.console_open = False
        self.transition()

    def collapse_if_outside(self):
        if not self.expanded:
            return
        position = QtGui.QCursor.pos()
        if self.frameGeometry().contains(position):
            return
        popup = QtWidgets.QApplication.activePopupWidget()
        if popup and popup.frameGeometry().contains(position):
            return
        self.toggle()

    def event(self, event):
        if (event.type() == QtCore.QEvent.Type.WindowDeactivate and
                getattr(self, 'expanded', False) and not self.outside_clicks.display and
                not QtWidgets.QApplication.activePopupWidget()):
            self.toggle()
        return super().event(event)

    def open_console(self):
        self.console_open = True
        self.expanded = True
        self.stack.setCurrentIndex(1)
        self.transition()
        self.show()
        self.activateWindow()
        self.console.input.setFocus()

    def open_quick(self):
        self.console_open = False
        self.expanded = True
        self.stack.setCurrentIndex(2)
        for tile in (self.quick.wifi, self.quick.theme, self.quick.bluetooth, self.quick.quiet_button):
            tile.motion = not self.reduced_motion
        self.quick.refresh()
        self.transition()
        self.show()

    def open_settings_panel(self):
        self.console_open = False
        self.expanded = True
        self.stack.setCurrentIndex(6)
        self.transition()
        self.show()

    def open_network(self):
        self.console_open = False
        self.expanded = True
        self.stack.setCurrentIndex(5)
        self.network_page.toggle.motion = not self.reduced_motion
        self.network_page.refresh()
        self.transition()
        self.show()

    def open_search(self):
        self.console_open = False
        self.expanded = True
        self.stack.setCurrentIndex(3)
        self.search_panel.prepare()
        self.transition()
        self.show()
        self.activateWindow()
        self.search_panel.input.setFocus()

    def open_calendar(self):
        self.console_open = False
        self.expanded = True
        self.stack.setCurrentIndex(4)
        self.calendar.setSelectedDate(QtCore.QDate.currentDate())
        self.calendar_summary.setText(self.calendar.locale().toString(self.calendar.selectedDate(), 'dddd, d MMMM yyyy'))
        self.transition()
        self.show()

    def close_console(self):
        self.console_open = False
        self.stack.setCurrentIndex(0)
        self.transition()

    def refresh_power(self):
        self.power = battery()
        self.is_charging = charging()
        self.power_label.setText(("Şarj oluyor · " if self.is_charging else "Pil · ") + f"%{self.power}" if self.power is not None else "")
        self.update_header()

    def update_media(self):
        url = self.media.properties.get('Metadata', {}).get('mpris:artUrl', '')
        if url != self.art_url:
            self.art_url = url
            local = QtCore.QUrl(str(url)).toLocalFile()
            image = QtGui.QPixmap()
            if local and Path(local).is_file():
                reader = QtGui.QImageReader(local)
                reader.setScaledSize(QtCore.QSize(57, 57))
                image = QtGui.QPixmap.fromImage(reader.read())
            if image.isNull():
                self.art.clear()
                self.art.setText('♫')
            else:
                self.art.setPixmap(image)
        self.track.setText(self.media.title or 'Etkin medya yok')
        self.artist.setText(self.media.artist or ('Medya oynatıcı' if self.media.service else 'Bir medya oynatıcı aç'))
        self.media_buttons['Previous'].setEnabled(bool(self.media.properties.get('CanGoPrevious')))
        self.media_buttons['Next'].setEnabled(bool(self.media.properties.get('CanGoNext')))
        self.media_buttons['PlayPause'].setEnabled(bool(self.media.properties.get('CanControl')))
        self.media_buttons['PlayPause'].setText('Ⅱ' if self.media.playing else '▶')
        self.update_header()
        self.update_timeline()

    def update_timeline(self):
        position, length = self.media.timeline()
        self.track_progress.setValue(round(position / length * 1000) if length else 0)
        def stamp(seconds):
            seconds = int(seconds)
            return f'{seconds // 60}:{seconds % 60:02d}'
        self.track_time.setText(f'{stamp(position)}  /  {stamp(length)}' if length else '—')
        active = self.expanded and self.stack.currentIndex() == 0 and self.media.playing and length > 0
        if active and not self.media_tick.isActive():
            self.media_tick.start()
        elif not active:
            self.media_tick.stop()

    def seconds_remaining(self):
        return max(0, math.ceil(self.deadline - time.monotonic())) if self.deadline else 0

    def update_header(self):
        parts = []
        if self.expanded and self.stack.currentIndex() == 5:
            parts.append('⌁  Bağlantılar')
        elif self.expanded and self.stack.currentIndex() == 4:
            parts.append('▦  Takvim')
        elif self.expanded and self.stack.currentIndex() == 6:
            parts.append('⚙  Ayarlar')
        elif self.console_open and self.expanded:
            parts.append('›_  Konsol')
        if self.deadline:
            seconds = self.seconds_remaining()
            parts.append(f'◷ {seconds // 60:02d}:{seconds % 60:02d}')
        elif self.completed:
            parts.append('Süre doldu')
        if self.media.playing and self.media.title:
            parts.append('♫ ' + self.media.title)
        if self.power is not None:
            parts.append(('⚡ ' if self.is_charging else '') + f'%{self.power}')
        content = '  ·  '.join(parts)
        width = max(80, self.target_rect(self.expanded).width() - 38)
        content = self.header.fontMetrics().elidedText(content, QtCore.Qt.TextElideMode.ElideRight, width)
        self.header.setText(content)
        self.header.setAccessibleName('Dinamik adayı daralt' if self.expanded else 'Dinamik adayı genişlet')

    def start_timer(self, minutes):
        self.duration = minutes
        self.settings.setValue('duration', minutes)
        self.completed = False
        self.deadline = time.monotonic() + minutes * 60
        self.timer_button.setText('Durdur')
        self.tick.start()
        self.update_timer()

    def stop_timer(self):
        self.deadline = None
        self.completed = False
        self.tick.stop()
        self.timer_button.setText('Başlat')
        self.update_timer()

    def toggle_timer(self):
        if self.deadline:
            self.stop_timer()
        else:
            self.start_timer(self.duration)

    def update_timer(self):
        seconds = self.seconds_remaining() if self.deadline else (0 if self.completed else self.duration * 60)
        self.remaining_label.setText(f'{seconds // 60:02d}:{seconds % 60:02d}')
        self.progress.setValue(round(1000 * (1 - seconds / (self.duration * 60))))
        if self.deadline and seconds == 0:
            self.deadline = None
            self.completed = True
            self.tick.stop()
            self.timer_button.setText('Yeniden başlat')
            notify('Odak zamanı tamamlandı', 'Nexora zamanlayıcısının süresi doldu.')
        self.update_header()

    def menu(self, point, source=None):
        menu = QtWidgets.QMenu(self)
        for text, edge in [('Üst kenar', 'top'), ('Alt kenar', 'bottom')]:
            action = menu.addAction(text, lambda checked=False, value=edge: self.set_edge(value))
            action.setCheckable(True)
            action.setChecked(self.edge == edge)
        duration = menu.addMenu('Odak süresi')
        for minutes in (5, 15, 25, 45, 60):
            action = duration.addAction(f'{minutes} dakika', lambda checked=False, value=minutes: self.choose_duration(value))
            action.setCheckable(True)
            action.setChecked(minutes == self.duration)
        motion = menu.addAction('Azaltılmış hareket', self.toggle_motion)
        motion.setCheckable(True)
        motion.setChecked(self.reduced_motion)
        menu.addAction('Görünüm ayarları', launch_settings)
        menu.addAction('Konsol', self.open_console)
        menu.addSeparator()
        menu.addAction('Çıkış', QtWidgets.QApplication.instance().quit)
        menu.exec((source or self).mapToGlobal(point))

    def set_edge(self, edge):
        self.edge = edge
        self.settings.setValue('edge', edge)
        self.reposition()

    def choose_duration(self, minutes):
        self.stop_timer()
        self.duration = minutes
        self.settings.setValue('duration', minutes)
        self.update_timer()

    def toggle_motion(self):
        self.reduced_motion = not self.reduced_motion
        self.settings.setValue('reducedMotion', self.reduced_motion)
        self.reposition()

    def status(self):
        return {'version': VERSION, 'edge': self.edge, 'expanded': self.expanded, 'console': self.console_open,
                'media': self.media.title, 'playing': self.media.playing,
                'timer_seconds': self.seconds_remaining(), 'battery': self.power}


def launch_settings():
    QtCore.QProcess.startDetached(sys.executable, [str(Path(__file__).with_name('nexora_settings.py'))])


def command(island, request):
    action = request.get('command')
    if request.get('edge') in ('top', 'bottom'):
        island.set_edge(request['edge'])
    if action == 'toggle':
        island.toggle()
    elif action == 'open':
        island.show()
        if not island.expanded:
            island.toggle()
        elif island.stack.currentIndex() != 0:
            island.close_console()
    elif action == 'console':
        island.open_console()
    elif action == 'quick':
        island.open_quick()
    elif action == 'wifi':
        island.open_network()
    elif action == 'search':
        island.open_search()
    elif action == 'calendar':
        island.open_calendar()
    elif action == 'settings':
        launch_settings()
    elif action == 'timer':
        minutes = int(request['minutes'])
        if not 1 <= minutes <= 1440:
            raise ValueError('Geçersiz süre')
        island.start_timer(minutes)
    elif action == 'stop':
        island.stop_timer()
    elif action == 'show':
        island.show()
    return island.status()


def icon():
    canvas = QtGui.QPixmap(128, 128)
    canvas.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(canvas)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor('#131820'))
    painter.drawRoundedRect(3, 3, 122, 122, 32, 32)
    painter.setBrush(QtGui.QColor('#b8d7ff'))
    painter.drawRoundedRect(20, 48, 88, 32, 16, 16)
    painter.setBrush(QtGui.QColor('#131820'))
    painter.drawEllipse(29, 56, 16, 16)
    painter.end()
    return QtGui.QIcon(canvas)


def send_request(request):
    client = QtNetwork.QLocalSocket()
    client.connectToServer(SERVER)
    if not client.waitForConnected(150):
        return None
    client.write(json.dumps(request).encode() + b'\n')
    client.waitForBytesWritten(500)
    if not client.canReadLine() and not client.waitForReadyRead(1500):
        raise RuntimeError('Nexora yanıt vermedi')
    return json.loads(bytes(client.readLine()))


def main():
    parser = argparse.ArgumentParser(description='Nexora — Linux etkinlik adası')
    parser.add_argument('command', nargs='?', default='show', choices=['show', 'open', 'toggle', 'console', 'quick', 'wifi', 'search', 'calendar', 'settings', 'timer', 'stop', 'status', 'quit'])
    parser.add_argument('--minutes', type=int, default=25)
    parser.add_argument('--edge', choices=['top', 'bottom'])
    parser.add_argument('--version', action='version', version=VERSION)
    args = parser.parse_args()
    if not 1 <= args.minutes <= 1440:
        parser.error('--minutes 1 ile 1440 arasında olmalı')
    response = send_request(vars(args))
    if response is not None:
        if args.command == 'status':
            print(json.dumps(response, ensure_ascii=False, indent=2))
        return 0
    if args.command in ('status', 'quit', 'stop'):
        if args.command == 'status':
            print('Nexora çalışmıyor')
            return 1
        return 0
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName('Nexora')
    app.setWindowIcon(icon())
    app.setQuitOnLastWindowClosed(False)
    # A process lock prevents simultaneous launches from replacing a live socket.
    runtime = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.RuntimeLocation)
    lock = QtCore.QLockFile(str(Path(runtime) / f'{SERVER}.lock'))
    if not lock.tryLock(100):
        print('Nexora zaten başlatılıyor', file=sys.stderr)
        return 1
    server = QtNetwork.QLocalServer()
    server.setSocketOptions(QtNetwork.QLocalServer.SocketOption.UserAccessOption)
    QtNetwork.QLocalServer.removeServer(SERVER)
    if not server.listen(SERVER):
        raise RuntimeError(server.errorString())
    island = Island(args.edge)
    app.aboutToQuit.connect(island.console.process.kill)
    app.aboutToQuit.connect(island.outside_clicks.stop)

    def accept():
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()

            def read_command(connection=socket):
                if not connection.canReadLine():
                    return
                try:
                    request = json.loads(bytes(connection.readLine()))
                    response = command(island, request)
                    connection.write(json.dumps(response).encode() + b'\n')
                    connection.flush()
                    if request.get('command') == 'quit':
                        QtCore.QTimer.singleShot(50, app.quit)
                except (ValueError, KeyError, TypeError):
                    connection.write(b'{"error":"invalid command"}\n')
                    connection.flush()
                connection.disconnectFromServer()

            socket.readyRead.connect(read_command)
            socket.disconnected.connect(socket.deleteLater)
            read_command()

    server.newConnection.connect(accept)
    island.show()
    if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
        tray = QtWidgets.QSystemTrayIcon(app.windowIcon(), app)
        tray.setToolTip('Nexora')
        menu = QtWidgets.QMenu()
        menu.addAction('Genişlet / daralt', island.toggle)
        menu.addAction('Konsol', island.open_console)
        menu.addAction('Üst kenar', lambda: island.set_edge('top'))
        menu.addAction('Alt kenar', lambda: island.set_edge('bottom'))
        menu.addSeparator()
        menu.addAction('Çıkış', app.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: island.toggle() if reason == QtWidgets.QSystemTrayIcon.ActivationReason.Trigger else None)
        tray.show()
    command(island, vars(args))
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
