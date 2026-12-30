#!/usr/bin/env python3
"""Nexora: a native Linux desktop activity capsule."""
import argparse
import json
import math
import os
import sys
import shutil
import time
from pathlib import Path

from PyQt6 import QtCore, QtDBus, QtGui, QtNetwork, QtWidgets

VERSION = '0.1.0'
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


class Island(QtWidgets.QWidget):
    def __init__(self, edge=None):
        flags = (QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.Tool |
                 QtCore.Qt.WindowType.WindowStaysOnTopHint | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus)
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
        self.power = battery()
        self.media = Media(self)
        self.media.changed.connect(self.update_media)
        self.animation = QtCore.QPropertyAnimation(self, b'geometry', self)
        self.animation.setDuration(200)
        self.animation.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
        self.setStyleSheet('''
            QWidget { color: #f2f4f8; font-family: "Inter", "DejaVu Sans", sans-serif; font-size: 12px; }
            QLabel#caption { color: #a5aebf; font-size: 10px; font-weight: 600; }
            QLabel#title { color: #f0f3fa; font-size: 14px; font-weight: 700; }
            QLabel#secondary { color: #a7b1c2; font-size: 11px; }
            QLabel#number { color: #b8d7ff; font-size: 18px; font-weight: 700; }
            QPushButton { background: #242b36; border: 1px solid #303947; border-radius: 12px; padding: 8px 12px; font-weight: 600; }
            QPushButton:hover { background: #343e4e; border-color: #4c5d75; }
            QPushButton:pressed { background: #425167; }
            QPushButton:disabled { color: #626b7a; background: #1b2029; border-color: #252c36; }
            QPushButton#header { background: transparent; border: 0; padding: 0 12px; font-size: 12px; }
            QPushButton#header:hover { background: #222a35; }
            QPushButton#primary { background: #b8d7ff; color: #142031; border: 0; }
            QPushButton#primary:hover { background: #d0e5ff; }
            QFrame#card { background: #1c222c; border: 1px solid #2b3544; border-radius: 17px; }
            QProgressBar { border: 0; border-radius: 3px; background: #343e4e; }
            QProgressBar::chunk { border-radius: 3px; background: #b8d7ff; }
        ''')
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)
        root.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetNoConstraint)
        self.header = QtWidgets.QPushButton(objectName='header', cursor=QtCore.Qt.CursorShape.PointingHandCursor)
        self.header.setFixedHeight(36)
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
        media_layout.addWidget(self.track)
        media_layout.addWidget(self.artist)
        controls = QtWidgets.QHBoxLayout()
        self.media_buttons = {}
        for text, action, name in [('◀◀', 'Previous', 'Önceki'), ('▶', 'PlayPause', 'Oynat veya duraklat'), ('▶▶', 'Next', 'Sonraki')]:
            button = QtWidgets.QPushButton(text, toolTip=name, accessibleName=name)
            button.clicked.connect(lambda checked=False, value=action: self.media.control(value))
            self.media_buttons[action] = button
            controls.addWidget(button)
        media_layout.addLayout(controls)
        details.addWidget(media_card)

        focus_card, focus_layout = self.card('ODAK ZAMANI')
        focus_row = QtWidgets.QHBoxLayout()
        self.remaining_label = QtWidgets.QLabel(objectName='number')
        focus_row.addWidget(self.remaining_label, 1)
        self.timer_button = QtWidgets.QPushButton('Başlat', objectName='primary')
        self.timer_button.clicked.connect(self.toggle_timer)
        focus_row.addWidget(self.timer_button)
        focus_layout.addLayout(focus_row)
        self.progress = QtWidgets.QProgressBar(textVisible=False, maximum=1000)
        self.progress.setFixedHeight(6)
        focus_layout.addWidget(self.progress)
        details.addWidget(focus_card)
        footer = QtWidgets.QHBoxLayout()
        self.power_label = QtWidgets.QLabel(objectName='secondary')
        footer.addWidget(self.power_label, 1)
        settings = QtWidgets.QPushButton('Ayarlar', toolTip='Nexora ayarları')
        settings.clicked.connect(lambda: self.menu(settings.rect().bottomLeft(), settings))
        footer.addWidget(settings)
        details.addLayout(footer)
        root.addWidget(self.details)
        self.details.hide()

        self.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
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
        width = min(area.width() - 12, 356 if expanded else 280)
        height = 300 if expanded else 48
        x = area.x() + (area.width() - width) // 2
        y = area.y() + 8 if self.edge == 'top' else area.bottom() - height - 7
        return QtCore.QRect(x, y, width, height)

    def reposition(self, *_):
        self.animation.stop()
        self.setGeometry(self.target_rect(self.expanded))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        rect = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QtGui.QPen(QtGui.QColor('#3b4657'), 1))
        painter.setBrush(QtGui.QColor('#131820'))
        painter.drawRoundedRect(rect, 23, 23)

    def toggle(self):
        self.expanded = not self.expanded
        self.details.setVisible(self.expanded)
        self.update_header()
        self.animation.stop()
        if self.reduced_motion:
            self.reposition()
            return
        self.animation.setStartValue(self.geometry())
        self.animation.setEndValue(self.target_rect(self.expanded))
        self.animation.start()

    def refresh_power(self):
        self.power = battery()
        self.power_label.setText(f'Pil %{self.power}' if self.power is not None else 'Nexora · Linux')
        self.update_header()

    def update_media(self):
        self.track.setText(self.media.title or 'Etkin medya yok')
        self.artist.setText(self.media.artist or ('Medya oynatıcı' if self.media.service else 'Bir medya oynatıcı aç'))
        self.media_buttons['Previous'].setEnabled(bool(self.media.properties.get('CanGoPrevious')))
        self.media_buttons['Next'].setEnabled(bool(self.media.properties.get('CanGoNext')))
        self.media_buttons['PlayPause'].setEnabled(bool(self.media.properties.get('CanControl')))
        self.media_buttons['PlayPause'].setText('Ⅱ' if self.media.playing else '▶')
        self.update_header()

    def seconds_remaining(self):
        return max(0, math.ceil(self.deadline - time.monotonic())) if self.deadline else 0

    def update_header(self):
        parts = ['◈']
        if self.deadline:
            seconds = self.seconds_remaining()
            parts.append(f'{seconds // 60:02d}:{seconds % 60:02d}')
        elif self.completed:
            parts.append('Süre doldu')
        if self.media.playing and self.media.title:
            parts.append('♫ ' + self.media.title)
        if len(parts) == 1:
            parts.append('NEXORA')
        if self.power is not None:
            parts.append(f'%{self.power}')
        content = '  ·  '.join(parts)
        width = max(160, self.target_rect(self.expanded).width() - 52)
        content = self.header.fontMetrics().elidedText(content, QtCore.Qt.TextElideMode.ElideRight, width)
        self.header.setText(content + ('  ⌃' if self.expanded else '  ⌄'))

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
        return {'version': VERSION, 'edge': self.edge, 'expanded': self.expanded,
                'media': self.media.title, 'playing': self.media.playing,
                'timer_seconds': self.seconds_remaining(), 'battery': self.power}


def command(island, request):
    action = request.get('command')
    if request.get('edge') in ('top', 'bottom'):
        island.set_edge(request['edge'])
    if action == 'toggle':
        island.toggle()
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
    parser.add_argument('command', nargs='?', default='show', choices=['show', 'toggle', 'timer', 'stop', 'status', 'quit'])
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
