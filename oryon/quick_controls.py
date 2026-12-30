"""On-demand desktop controls. Hardware reads run outside Qt's event loop."""

import html
import os
import re
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QFileSystemWatcher,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QWidget

from . import appearance, hotkeys, native, system, updates
from .visual import frame, icon

STYLE = """
QPushButton {border:2px solid transparent;padding:5px 7px;border-radius:8px;}
QPushButton#detail {background:transparent;text-align:left;font-weight:600;}
QPushButton#detail:hover {background:rgba(128,128,152,40);}
QPushButton#switch {font-weight:600;border-radius:13px;min-width:22px;}
QPushButton#switch:checked {background:#3268d7;color:white;}
QPushButton#switch:disabled {background:rgba(128,128,152,26);}
QPushButton:hover {background:#3268d7;}
QPushButton:focus, QPushButton#detail:focus, QPushButton#switch:focus, QSlider:focus {border:2px solid #92eeff;}
QSlider {min-height:24px;border:2px solid transparent;border-radius:8px;padding:0 4px;}
QSlider::groove:horizontal {height:10px;background:#4c5567;border-radius:5px;}
QSlider::sub-page:horizontal {background:#71f4ff;border-radius:5px;}
QSlider::handle:horizontal {background:#fff;width:20px;border-radius:10px;margin:-5px 0;}
QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {background:#626e83;}
"""


def radios():
    devices = system.read(
        "nmcli", "-t", "-e", "no", "-f", "TYPE,STATE,CONNECTION", "device", "status"
    )
    adapters = [s for s in devices.split("\n") if s.startswith("wifi:")]
    radio = system.read("nmcli", "radio", "wifi") if adapters else ""
    data = system.read("bluetoothctl", "show")
    result = native.request("device", "radios", [devices, radio, data])
    if (
        isinstance(result, list)
        and len(result) == 3
        and all(v is None or type(v) is bool for v in (result[0], result[2]))
        and isinstance(result[1], str)
    ):
        wifi, detail, bt = result
    else:
        wifi = {"enabled": True, "disabled": False}.get(radio.strip())
        detail = {True: "Not connected", False: "Off", None: "Unavailable"}[wifi]
        if not adapters and devices:
            detail = "No adapter"
        elif wifi:
            for line in adapters:
                if line.startswith("wifi:connected:"):
                    detail = line.split(":", 2)[2] or "Connected"
                    break
        match = re.search(r"(?m)^\s*Powered:[ \t]*(yes|no)\s*$", data)
        bt = match[1] == "yes" if match else None
    if not detail.isprintable():
        detail = "Connected"
    return {
        "Wi-Fi": (wifi, detail),
        "Bluetooth": (
            bt,
            {True: "Radio on", False: "Radio off", None: "Unavailable"}[bt],
        ),
    }


def media():
    try:
        light = hotkeys.brightness()
    except (OSError, ValueError, RuntimeError):
        light = None
    return {"Display": (light, False), "Sound": hotkeys.sound()}


def adjust(section, target):
    if section == "Display":
        return hotkeys.brightness(target - hotkeys.brightness()), False
    return hotkeys.audio(target)


def _radio_icon(name, ink):
    # P3 does not include the Qt SVG image plugin.
    tile = QPixmap(48, 48)
    tile.fill(Qt.transparent)
    p = QPainter(tile)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(ink), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if name == "Wi-Fi":
        for radius in (27, 17, 8):
            p.drawArc(
                24 - radius, 37 - radius, 2 * radius, 2 * radius, 48 * 16, 84 * 16
            )
        p.drawPoint(24, 38)
    else:
        p.drawPolyline(
            [
                QPoint(*xy)
                for xy in ((12, 13), (35, 33), (23, 43), (23, 5), (35, 15), (12, 35))
            ]
        )
    p.end()
    return QIcon(tile)


def _button(text, fn, style="", accessible=""):
    button = QPushButton(text)
    button.setObjectName(style)
    button.setAccessibleName(accessible or text)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(lambda: fn())
    return button


class Controls(QWidget):
    result = Signal(str, object, str)

    def __init__(self, desktop):
        super().__init__(desktop)
        self.desktop = desktop
        self.anchor = None
        self.setAccessibleName("Control Center")
        self.panel, box = frame("quickPanel", True, 15, 10)
        self.panel.setParent(self)
        self.arrival = QPropertyAnimation(self.panel, b"pos", self)
        self.arrival.setEasingCurve(QEasingCurve.OutCubic)
        self.arrival.setDuration(145)
        self.detail_icons = {}
        header = QHBoxLayout()
        title = QLabel("Control Center")
        title.setObjectName("section")
        header.addWidget(title)
        header.addStretch()
        self.close_button = _button(
            "Close", self.hide, accessible="Close Control Center"
        )
        self.close_button.setToolTip("Close   Esc")
        header.addWidget(self.close_button)
        box.addLayout(header)

        self.radios = {}
        connections = QHBoxLayout()
        for name in ("Wi-Fi", "Bluetooth"):
            card, inner = frame("quickCard", True, 9, 3)
            head = QHBoxLayout()
            head.setSpacing(0)
            button = _button(
                name,
                lambda: self.open_settings("Network"),
                "detail",
                f"{name} settings",
            )
            self.detail_icons[name] = button
            button.setIconSize(QSize(21, 21))
            head.addWidget(button, 1)
            switch = _button("…", lambda n=name: self.toggle_radio(n), "switch", name)
            switch.setCheckable(True)
            switch.setEnabled(False)
            head.addWidget(switch)
            inner.addLayout(head)
            status = QLabel("Checking…")
            status.setTextFormat(Qt.PlainText)
            status.setObjectName("status")
            status.setContentsMargins(9, 0, 0, 4)
            inner.addWidget(status)
            connections.addWidget(card, 1)
            self.radios[name] = switch, status
        box.addLayout(connections)

        self.sliders = {}
        self.changes = {}
        for key, title in (("Display", "Brightness"), ("Sound", "Volume")):
            card, inner = frame("quickCard", True, 9, 3)
            head = QHBoxLayout()
            button = _button(
                title,
                lambda k=key: self.open_settings(k),
                "detail",
                f"Open {key} settings",
            )
            self.detail_icons[key] = button
            button.setIconSize(QSize(20, 20))
            head.addWidget(button)
            head.addStretch()
            value = QLabel("Checking…")
            value.setContentsMargins(0, 0, 5, 0)
            head.addWidget(value)
            if key == "Sound":
                self.mute = _button("Mute", self.toggle_mute)
                self.mute.setEnabled(False)
                head.addWidget(self.mute)
            inner.addLayout(head)
            slider = QSlider(Qt.Horizontal)
            slider.setRange(5 if key == "Display" else 0, 100)
            slider.setPageStep(5)
            slider.setAccessibleName(title)
            slider.setEnabled(False)
            slider.valueChanged.connect(lambda n, k=key: self.changed(k, n))
            inner.addWidget(slider)
            box.addWidget(card)
            self.sliders[key] = slider, value

        self.notice = QLabel()
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("hint")
        self.notice.hide()
        box.addWidget(self.notice)
        footer = QHBoxLayout()
        for key, title in (
            ("Network", "Network"),
            ("Power", "Power"),
            ("System", "Settings"),
        ):
            button = _button(title, lambda k=key: self.open_settings(k))
            self.detail_icons[key] = button
            footer.addWidget(button, 1)
        box.addLayout(footer)
        self.close_key = QShortcut(QKeySequence("Escape"), self, activated=self.hide)
        self.close_key.setContext(Qt.WidgetWithChildrenShortcut)
        self.defer = QTimer(self)
        self.defer.setSingleShot(True)
        self.defer.timeout.connect(self.flush)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.pool.setExpiryTimeout(1000)
        self.result.connect(self.update_state, Qt.QueuedConnection)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(lambda: self.work("media", media))

    def work(self, key, operation):
        def run():
            try:
                value = operation()
            except (RuntimeError, OSError, ValueError) as exc:
                value, error = None, str(exc)
            else:
                error = ""
            try:
                self.result.emit(key, value, error)
            except RuntimeError:
                pass  # The desktop closed while the hardware query was running.

        self.pool.start(run)

    def changed(self, key, value):
        self.sliders[key][1].setText(f"{value}%")
        self.sliders[key][0].setAccessibleDescription(f"{value}%")
        self.changes[key] = value
        self.defer.start(160)

    def flush(self):
        for key, value in self.changes.items():
            self.work(key, lambda k=key, v=value: adjust(k, v))
        self.changes.clear()
        self.defer.stop()

    def toggle_mute(self):
        self.flush()
        self.mute.setEnabled(False)
        self.work("Sound", lambda: adjust("Sound", "mute"))

    def toggle_radio(self, name):
        switch, _ = self.radios[name]
        target = switch.isChecked()
        switch.setChecked(not target)
        if self.desktop.admin_task:
            return self.message("Wait for the current operation to finish.")
        action = "on" if target else "off"
        cmd = (
            ["/usr/bin/nmcli", "radio", "wifi"]
            if name == "Wi-Fi"
            else ["/usr/bin/bluetoothctl", "power"]
        )
        self.open_settings("Network")
        self.desktop.settings.admin(f"Turn {name} {action}", [*cmd, action])

    def message(self, text):
        self.notice.setText(text)
        self.notice.setVisible(bool(text))
        self.panel.adjustSize()

    def update_state(self, key, data, error):
        if not self.isVisible():
            return
        if error:
            self.message(f"{key} unavailable. {' '.join(error.split())[:120]}")
            if key in self.sliders:
                self.work("media", media)
            return
        if key == "radios":
            for name, (on, detail) in data.items():
                switch, status = self.radios[name]
                switch.setEnabled(on is not None)
                switch.setChecked(bool(on))
                switch.setText({None: "—", True: "On", False: "Off"}[on])
                switch.setAccessibleDescription(detail)
                status.setText(
                    status.fontMetrics().elidedText(
                        detail, Qt.ElideRight, self.panel.width() // 2 - 55
                    )
                )
                status.setToolTip(html.escape(detail))
            return
        if key in self.sliders:
            data = {key: data}
            self.message("")
        for section, (n, muted) in data.items():
            slider, value = self.sliders[section]
            if section in self.changes or slider.isSliderDown():
                continue
            slider.setEnabled(n is not None)
            slider.blockSignals(True)
            slider.setValue(n if n is not None else slider.minimum())
            slider.blockSignals(False)
            value.setText(f"{n}%" if n is not None else "Unavailable")
            if section == "Sound":
                self.mute.setEnabled(n is not None)
                self.mute.setText("Unmute" if muted else "Mute")
                self.mute.setAccessibleName(self.mute.text())
                if muted:
                    value.setText(f"Muted · {n}%")
            slider.setAccessibleDescription(value.text())

    def open_settings(self, key):
        self.hide()
        self.desktop.navigate(key)

    def place(self):
        self.arrival.stop()
        self.setGeometry(self.desktop.rect())
        self.panel.move(self.width() - self.panel.width() - 12, 40)

    def reveal(self, anchor):
        self.anchor = anchor
        theme = appearance.Theme()
        ink = theme.accent if theme.light else theme.bright
        if theme.contrast:
            ink = "#002075" if theme.light else "#ffde67"
        style = STYLE.replace("#3268d7", theme.accent).replace("#71f4ff", ink)
        style = style.replace("#92eeff", ink)
        if theme.light:
            style = style.replace("#4c5567", "#d0d1de")
            style += "QSlider::handle:horizontal {border:1px solid #62667a;}"
        detail = "#1e2030" if theme.light else "#f6f7fc"
        style += f"QPushButton:hover,QPushButton#detail:hover {{color:{detail};background:rgba(128,128,152,50);}}"
        if theme.contrast:
            style += f"QPushButton, QPushButton#switch {{border:1px solid {detail};}}"
            style += f"QPushButton:focus, QPushButton#switch:focus {{border:2px solid {ink};}}"
        self.setStyleSheet(theme.sheet() + style)
        for key, button in self.detail_icons.items():
            if key in self.radios:
                button.setIcon(_radio_icon(key, ink))
            else:
                button.setIcon(icon(system.SECTIONS[key], ink))
        self.panel.setFixedWidth(448 if updates.flag("large-text") else 412)
        self.message("")
        for switch, status in self.radios.values():
            switch.setEnabled(False)
            switch.setChecked(False)
            switch.setText("…")
            switch.setAccessibleDescription("Checking…")
            status.setText("Checking…")
            status.setToolTip("")
        for slider, value in self.sliders.values():
            slider.setEnabled(False)
            value.setText("Checking…")
        self.mute.setEnabled(False)
        self.panel.adjustSize()
        self.place()
        self.show()
        self.raise_()
        if not (updates.flag("reduced-motion") or updates.flag("power-saver")):
            end = self.panel.pos()
            self.arrival.setStartValue(end - QPoint(0, 10))
            self.arrival.setEndValue(end)
            self.arrival.start()
        self.desktop.installEventFilter(self)
        self.close_button.setFocus()
        if os.getenv("XDG_RUNTIME_DIR"):
            path = Path(os.environ["XDG_RUNTIME_DIR"]) / "oryon-media"
            if path.is_file():
                self.watcher.addPath(str(path))
        self.work("media", media)
        self.work("radios", radios)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.place()
        elif event.type() == QEvent.WindowDeactivate:
            self.hide()
        return False

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.hide()
        event.accept()

    def hideEvent(self, event):
        self.arrival.stop()
        try:
            self.desktop.removeEventFilter(self)
        except RuntimeError:
            return  # Parent deletion also dispatches a final hide event.
        self.flush()
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        if self.anchor:
            self.anchor.setFocus()
        super().hideEvent(event)

    def focusNextPrevChild(self, forward):
        items = [
            w
            for w in self.panel.findChildren(QWidget)
            if w.isVisible() and w.isEnabled() and w.focusPolicy() & Qt.TabFocus
        ]
        if not items:
            return False
        current = self.focusWidget()
        index = items.index(current) if current in items else -1
        items[(index + (1 if forward else -1)) % len(items)].setFocus()
        return True


def show_controls(desktop, anchor=None):
    if not hasattr(desktop, "quick_controls"):
        desktop.quick_controls = Controls(desktop)
    pane = desktop.quick_controls
    if pane.isVisible():
        pane.hide()
    else:
        pane.reveal(anchor)
    return pane
