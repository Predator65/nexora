#!/usr/bin/env python3
"""Nexora appearance preferences. Changes are applied to the live dock."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PyQt6 import QtCore, QtGui, QtWidgets

DEFAULTS = {"iconSize": 43, "magnification": 1.30, "refraction": True, "animations": True}
PRESETS = {
    "Dengeli": DEFAULTS,
    "Minimal": {"iconSize": 36, "magnification": 1.12, "refraction": True, "animations": True},
    "Canlı": {"iconSize": 50, "magnification": 1.42, "refraction": True, "animations": True},
    "Performans": {"iconSize": 40, "magnification": 1.0, "refraction": False, "animations": False},
}


def appearance_path():
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'Nexora' / 'appearance.json'


def normalize(values):
    result = DEFAULTS.copy()
    if not isinstance(values, dict):
        return result
    if type(values.get('iconSize')) in (int, float):
        result['iconSize'] = max(32, min(56, round(values['iconSize'])))
    if type(values.get('magnification')) in (int, float):
        result['magnification'] = max(1.0, min(1.45, round(values['magnification'], 2)))
    for key in ('refraction', 'animations'):
        if isinstance(values.get(key), bool):
            result[key] = values[key]
    return result


def read_appearance(path):
    try:
        return normalize(json.loads(path.read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError, OverflowError):
        return DEFAULTS.copy()


def save_appearance(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    file = QtCore.QSaveFile(str(path))
    if not file.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    file.write(json.dumps(normalize(values), indent=2).encode('utf-8') + b'\n')
    if not file.commit():
        raise OSError(file.errorString())


class DockPreview(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.values = DEFAULTS.copy()
        self.setMinimumHeight(150)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.icons = [QtGui.QIcon.fromTheme(name) for name in (
            'system-search', 'web-browser', 'system-file-manager', 'utilities-terminal')]

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        rect = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        gradient = QtGui.QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0, QtGui.QColor('#192c50'))
        gradient.setColorAt(.55, QtGui.QColor('#3f497c'))
        gradient.setColorAt(1, QtGui.QColor('#6c526f'))
        painter.fillRect(rect, gradient)
        painter.setBrush(QtGui.QColor(130, 161, 231, 37))
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.drawEllipse(QtCore.QRectF(rect.width() * .62, -59, 185, 185))
        painter.drawEllipse(QtCore.QRectF(-35, 32, 185, 185))
        size = self.values['iconSize']
        dock_width = min(rect.width() - 30, (size + 16) * 4 + 100)
        dock_height = size + 19
        dock = QtCore.QRectF((rect.width() - dock_width)/2, rect.height()-dock_height-16, dock_width, dock_height)
        glass = QtGui.QLinearGradient(dock.topLeft(), dock.bottomRight())
        glass.setColorAt(0, QtGui.QColor(220, 234, 255, 65 if self.values['refraction'] else 100))
        glass.setColorAt(1, QtGui.QColor(10, 18, 39, 76 if self.values['refraction'] else 160))
        painter.setPen(QtGui.QPen(QtGui.QColor(244, 248, 255, 145), 1))
        painter.setBrush(QtGui.QBrush(glass))
        painter.drawRoundedRect(dock, 20, 20)
        slot = (dock.width() - 88) / 4
        for index, icon in enumerate(self.icons):
            display = size * (self.values['magnification'] if index == 1 and self.values['animations'] else 1)
            x = dock.x() + slot*(index+.5) - display/2
            y = dock.y() + (dock.height()-display)/2
            target = QtCore.QRect(round(x), round(y), round(display), round(display))
            if not icon.isNull():
                icon.paint(painter, target)
            else:
                palette = ['#829cca', '#a76cce', '#4badd8', '#3c506e']
                painter.setBrush(QtGui.QColor(palette[index]))
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.drawRoundedRect(QtCore.QRectF(target), 10, 10)
                painter.setFont(QtGui.QFont('DejaVu Sans', max(12, round(display * .39)), QtGui.QFont.Weight.Medium))
                painter.setPen(QtGui.QColor('#f7faff'))
                painter.drawText(target, QtCore.Qt.AlignmentFlag.AlignCenter, ['⌕', '◎', '▤', '›_'][index])
        painter.setPen(QtGui.QPen(QtGui.QColor(220, 228, 245, 75), 1))
        painter.drawLine(QtCore.QPointF(dock.right()-88, dock.y()+10), QtCore.QPointF(dock.right()-88, dock.bottom()-10))
        painter.setPen(QtGui.QColor('#f7f9ff'))
        painter.setFont(QtGui.QFont('DejaVu Sans', 10))
        painter.drawText(QtCore.QRectF(dock.right()-78, dock.y(), 70, dock.height()), QtCore.Qt.AlignmentFlag.AlignCenter, '10:45')


class SettingsWindow(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.path = appearance_path()
        self.values = read_appearance(self.path)
        self.setWindowTitle('Nexora · Görünüm')
        self.resize(650, 590)
        self.setMinimumWidth(490)
        self.setStyleSheet('''
            QWidget { background: #10141d; color: #eaf0ff; font-family: "Inter", "DejaVu Sans", sans-serif; font-size: 13px; }
            QLabel#title { font-size: 29px; font-weight: 700; }
            QLabel#subtle { color: #9faeca; font-size: 12px; }
            QFrame#card { background: #1b2230; border: 1px solid #303b4f; border-radius: 20px; }
            QFrame#card QLabel, QFrame#card QCheckBox { background: transparent; }
            QPushButton { background: #263246; color: #edf3ff; border: 1px solid #384960; border-radius: 10px; padding: 10px 13px; font-weight: 600; }
            QPushButton:hover { background: #384c67; }
            QPushButton#primary { color: #172338; background: #bdd8ff; border: 0; }
            QSlider::groove:horizontal { height: 5px; background: #415069; border-radius: 2px; }
            QSlider::handle:horizontal { background: #ccdeff; width: 17px; margin: -6px 0; border-radius: 8px; }
            QSlider::sub-page:horizontal { background: #96b8ef; border-radius: 2px; }
            QCheckBox::indicator { width: 20px; height: 20px; border-radius: 6px; border: 1px solid #5e7494; background: #293447; }
            QCheckBox::indicator:checked { background: #a6c7ff; border: 1px solid #c9ddff; }
        ''')
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 22)
        root.setSpacing(15)
        root.addWidget(QtWidgets.QLabel('◈  Görünüm', objectName='title'))
        root.addWidget(QtWidgets.QLabel('Dock ve cam efektlerini kişiselleştir.', objectName='subtle'))
        self.preview = DockPreview()
        root.addWidget(self.preview)
        preset_row = QtWidgets.QHBoxLayout()
        for name, preset in PRESETS.items():
            button = QtWidgets.QPushButton(name)
            button.clicked.connect(lambda checked=False, value=preset: self.apply_preset(value))
            preset_row.addWidget(button)
        root.addLayout(preset_row)
        card = QtWidgets.QFrame(objectName='card')
        card_layout = QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(18, 15, 18, 15)
        card_layout.setSpacing(13)
        self.size = self.slider(card_layout, 'Simge boyutu', 32, 56)
        self.magnify = self.slider(card_layout, 'Simge büyütme', 100, 145)
        self.refraction = QtWidgets.QCheckBox('Optik cam kırılması')
        self.animations = QtWidgets.QCheckBox('Akıcı geçişler ve büyütme animasyonu')
        card_layout.addWidget(self.refraction)
        card_layout.addWidget(self.animations)
        root.addWidget(card)
        footer = QtWidgets.QHBoxLayout()
        self.notice = QtWidgets.QLabel('Değişiklikler otomatik kaydedilir.', objectName='subtle')
        footer.addWidget(self.notice, 1)
        export = QtWidgets.QPushButton('Dışa aktar')
        export.clicked.connect(self.export_config)
        footer.addWidget(export)
        import_button = QtWidgets.QPushButton('İçe aktar')
        import_button.clicked.connect(self.import_config)
        footer.addWidget(import_button)
        root.addLayout(footer)
        root.addStretch(1)
        self.save_timer = QtCore.QTimer(self, singleShot=True, interval=140)
        self.save_timer.timeout.connect(self.save)
        self.apply_preset(self.values, persist=False)
        for slider, _ in (self.size, self.magnify):
            slider.valueChanged.connect(self.changed)
        self.refraction.toggled.connect(self.changed)
        self.animations.toggled.connect(self.changed)

    def slider(self, layout, name, minimum, maximum):
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel(name), 1)
        value = QtWidgets.QLabel('')
        row.addWidget(value)
        layout.addLayout(row)
        slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        slider.setRange(minimum, maximum)
        layout.addWidget(slider)
        return slider, value

    def apply_preset(self, values, persist=True):
        values = normalize(values)
        widgets = [self.size[0], self.magnify[0], self.refraction, self.animations]
        blockers = [QtCore.QSignalBlocker(widget) for widget in widgets]
        self.size[0].setValue(values['iconSize'])
        self.magnify[0].setValue(round(values['magnification'] * 100))
        self.refraction.setChecked(values['refraction'])
        self.animations.setChecked(values['animations'])
        del blockers
        self.update_preview()
        if persist:
            self.save()

    def update_preview(self):
        self.values = {'iconSize': self.size[0].value(), 'magnification': self.magnify[0].value()/100,
                       'refraction': self.refraction.isChecked(), 'animations': self.animations.isChecked()}
        self.size[1].setText(f"{self.values['iconSize']} px")
        self.magnify[1].setText(f"%{self.magnify[0].value()}")
        self.preview.values = self.values.copy()
        self.preview.update()

    def changed(self, *_):
        self.update_preview()
        self.save_timer.start()

    def save(self):
        try:
            save_appearance(self.path, self.values)
            self.notice.setText('Değişiklikler kaydedildi.')
        except OSError as error:
            self.notice.setText(str(error))

    def export_config(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, 'Görünümü dışa aktar', 'nexora-appearance.json', 'JSON (*.json)')
        if path:
            try:
                save_appearance(Path(path), self.values)
            except OSError as error:
                self.notice.setText(str(error))

    def import_config(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, 'Görünümü içe aktar', '', 'JSON (*.json)')
        if path:
            try:
                data = json.loads(Path(path).read_text(encoding='utf-8'))
                if not isinstance(data, dict):
                    raise ValueError('Geçersiz görünüm dosyası')
                self.apply_preset(data)
            except (OSError, ValueError, OverflowError) as error:
                self.notice.setText(str(error))

    def closeEvent(self, event):
        if self.save_timer.isActive():
            self.save_timer.stop()
            self.save()
        super().closeEvent(event)


def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName('Nexora Görünüm')
    window = SettingsWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
