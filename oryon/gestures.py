"""Use only Qt gestures delivered to ORYON surfaces. No input device access."""

import math
import os
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFormLayout,
    QLabel,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from . import appearance, hotkeys, native, updates

DEFAULTS = {
    "3-up": "Windows",
    "3-down": "Desktop",
    "3-left": "Next workspace",
    "3-right": "Previous workspace",
    "4-up": "Search",
    "4-down": "Notifications",
    "4-left": "Off",
    "4-right": "Off",
}
ACTIONS = tuple(dict.fromkeys((*DEFAULTS.values(), "Control Center")))


def direction(fingers, x, y, limit):
    if (
        fingers not in (3, 4)
        or limit <= 0
        or not all(map(math.isfinite, (x, y, limit)))
    ):
        return None
    # Only the end of a gesture crosses the bridge, never raw touch events.
    result = native.request("device", "swipe", [fingers, x, y, limit], timeout=0.08)
    if result == "":
        return None
    if (
        isinstance(result, str)
        and result in DEFAULTS
        and result.startswith(f"{fingers}-")
    ):
        return result
    if max(abs(x), abs(y)) < limit or min(abs(x), abs(y)) * 1.4 > max(abs(x), abs(y)):
        return None
    d = (
        ("left" if x < 0 else "right")
        if abs(x) > abs(y)
        else ("up" if y < 0 else "down")
    )
    return f"{fingers}-{d}"


def workspace(parent, key):
    if key not in ("Left", "Right", "1", "2", "3", "4"):
        return
    try:
        if not os.getenv("LABWC_PID") or not shutil.which("wtype"):
            raise RuntimeError(
                "Use Super+Ctrl+Left or Right in an ORYON session. For swipe switching install wtype from Accessibility."
            )
        config = Path.home() / ".config/labwc/rc.xml"
        current, natural, tap = hotkeys._managed(config)
        if current != hotkeys._bindings(natural, tap):
            raise RuntimeError("Custom shortcuts in use. Use your own workspace keys.")
        # Fixed key names only. No arbitrary text or user input.
        subprocess.run(
            ["wtype", "-M", "logo", "-M", "ctrl", "-k", key],
            check=True,
            timeout=2,
            capture_output=True,
        )
    except (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError) as e:
        QMessageBox.information(parent, "Workspaces", str(e))


class Gestures(QObject):
    def __init__(self, desktop):
        super().__init__(desktop)
        self.desktop = desktop
        self.tester = None
        self.reload()
        self.reset()
        QApplication.instance().installEventFilter(self)

    def reload(self):
        self.mapping = {}
        for key, default in DEFAULTS.items():
            action = appearance.preference("swipe-" + key, default)
            self.mapping[key] = action if action in ACTIONS else "Off"
        try:
            self.limit = min(
                200, max(30, int(appearance.preference("swipe-distance", "80")))
            )
        except ValueError:
            self.limit = 80
        self.enabled = not updates.flag("no-swipes")

    def reset(self):
        self.fingers = 0
        self.x = self.y = 0

    def eventFilter(self, obj, event):
        if event.type() != QEvent.NativeGesture or not (
            self.enabled or self.tester is not None
        ):
            return False
        kind = event.gestureType()
        finger = event.fingerCount()
        if kind == Qt.BeginNativeGesture:
            self.reset()
            if finger in (3, 4):
                self.fingers = finger
        elif kind == Qt.PanNativeGesture and finger in (3, 4):
            if self.fingers and self.fingers != finger:
                self.reset()
            self.fingers = finger
            self.x += event.delta().x()
            self.y += event.delta().y()
        elif kind == Qt.EndNativeGesture and self.fingers:
            key = direction(self.fingers, self.x, self.y, self.limit)
            self.reset()
            if self.tester is not None:
                self.tester.setText(
                    (
                        key.replace("-", " fingers ")
                        + "   ·   "
                        + self.mapping.get(key, "Unassigned")
                    )
                    if key
                    else "Swipe farther in one direction"
                )
            elif (
                key in self.mapping
                and self.mapping[key] != "Off"
                and not QApplication.activeModalWidget()
                and not QApplication.activePopupWidget()
            ):
                QTimer.singleShot(
                    0, lambda action=self.mapping[key]: self.perform(action)
                )
            return True
        else:
            return False
        return bool(self.fingers)

    def perform(self, action):
        d = self.desktop
        if (
            not self.enabled
            or QApplication.activeModalWidget()
            or QApplication.activePopupWidget()
            or getattr(d, "_locker", None)
        ):
            return
        if action == "Desktop":
            d.hide_app()
            for panel in (
                getattr(d, "_settings", None),
                getattr(d, "monitor_window", None),
                getattr(d, "files_window", None),
            ):
                if panel and panel.isVisible():
                    if panel is getattr(d, "_settings", None):
                        panel.minimize_panel()
                    else:
                        panel.showMinimized()
            d.raise_()
        elif action in ("Next workspace", "Previous workspace"):
            workspace(d, "Right" if action.startswith("Next") else "Left")
        else:
            method = {
                "Windows": d.overview,
                "Notifications": d.notifications,
                "Search": d.launcher,
                "Control Center": d.quick,
            }.get(action)
            if method:
                method()

    def configure(self, parent):
        from PySide6.QtWidgets import QCheckBox, QDialogButtonBox

        dialog = QDialog(parent)
        dialog.setWindowTitle("Trackpad gestures")
        layout = QVBoxLayout(dialog)
        enabled = QCheckBox("Enable swipes over ORYON windows")
        enabled.setChecked(self.enabled)
        layout.addWidget(enabled)
        form = QFormLayout()
        boxes = {}
        for key in DEFAULTS:
            box = QComboBox()
            box.setAccessibleName(key.replace("-", " fingers ") + " swipe")
            box.addItems(ACTIONS)
            box.setCurrentText(self.mapping[key])
            form.addRow(key.replace("-", " fingers  ·  "), box)
            boxes[key] = box
        limit = QSpinBox()
        limit.setRange(30, 200)
        limit.setValue(self.limit)
        limit.setSuffix(" px")
        form.addRow("Minimum movement", limit)
        layout.addLayout(form)
        self.tester = QLabel("Try a swipe here. No actions will run.")
        self.tester.setTextFormat(Qt.PlainText)
        self.tester.setAccessibleName("Gesture tester")
        self.tester.setMinimumHeight(62)
        self.tester.setAlignment(Qt.AlignCenter)
        self.tester.setStyleSheet(
            "background:#193453;color:#aee7ff;border-radius:12px;padding:12px"
        )
        layout.addWidget(self.tester)
        limit.valueChanged.connect(lambda value: setattr(self, "limit", value))
        for key, box in boxes.items():
            box.currentTextChanged.connect(
                lambda value, key=key: self.mapping.update({key: value})
            )

        def restore_defaults():
            for key, box in boxes.items():
                box.setCurrentText(DEFAULTS[key])
            limit.setValue(80)
            enabled.setChecked(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults
        )
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(
            restore_defaults
        )
        buttons.rejected.connect(dialog.reject)
        apply = buttons.addButton("Save gestures", QDialogButtonBox.AcceptRole)
        apply.setObjectName("primary")
        apply.clicked.connect(dialog.accept)
        layout.addWidget(buttons)
        try:
            if dialog.exec():
                for key, box in boxes.items():
                    updates.atomic(
                        updates.SETTINGS / ("swipe-" + key), box.currentText()
                    )
                updates.atomic(updates.SETTINGS / "swipe-distance", str(limit.value()))
                updates.flag("no-swipes", not enabled.isChecked())
                self.reload()
        finally:
            self.tester = None
            self.reset()
            self.reload()
            dialog.deleteLater()
