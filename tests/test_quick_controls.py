"""Control Center tests with simulated radios, panel backlight and mixer."""

import importlib.util
import os
import unittest
from unittest.mock import Mock, patch

QT = importlib.util.find_spec("PySide6") is not None
if QT:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget
    from oryon import quick_controls as q


@unittest.skipUnless(QT, "Requires PySide6")
class ControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=""))
        self.enterContext(patch.object(q.updates, "flag", return_value=False))
        self.audio = self.enterContext(
            patch.object(q.hotkeys, "audio", return_value=(72, False))
        )
        self.sound = self.enterContext(
            patch.object(q.hotkeys, "sound", return_value=(48, True))
        )
        self.light = self.enterContext(
            patch.object(q.hotkeys, "brightness", return_value=80)
        )
        self.read = self.enterContext(patch.object(q.system, "read", return_value=""))
        self.desktop = desk = QWidget()
        desk.resize(800, 570)
        desk.admin_task = False
        desk.settings = Mock()
        desk.navigate = Mock()
        desk.show()
        self.addCleanup(desk.deleteLater)
        self.addCleanup(desk.close)
        self.anchor = QPushButton(desk)
        self.anchor.show()

    def settle(self, panel):
        self.assertTrue(panel.pool.waitForDone(2500))
        self.app.processEvents()

    def test_no_hardware(self):
        self.light.side_effect = RuntimeError("Missing backlight")
        self.sound.return_value = (None, False)
        panel = q.show_controls(self.desktop)
        self.settle(panel)
        self.assertTrue(self.desktop.rect().contains(panel.panel.geometry()))
        for slider, label in panel.sliders.values():
            self.assertFalse(slider.isEnabled())
            self.assertEqual(label.text(), "Unavailable")
        self.assertFalse(panel.mute.isEnabled())
        self.assertFalse(panel.radios["Wi-Fi"][0].isEnabled())
        next(
            b for b in panel.findChildren(QPushButton) if b.text() == "Network"
        ).click()
        self.desktop.navigate.assert_called_once_with("Network")
        self.assertFalse(panel.isVisible())

    def test_radios_and_authorized_controls(self):
        self.read.side_effect = [
            "wifi:connected:<cafe:5G>",
            "enabled",
            "Controller X\n  Powered: yes\n",
        ]
        panel = q.show_controls(self.desktop)
        self.settle(panel)
        wifi, name = panel.radios["Wi-Fi"]
        self.assertEqual(name.textFormat(), Qt.PlainText)
        self.assertEqual(name.text(), "<cafe:5G>")
        self.assertNotIn("<", name.toolTip())
        self.assertTrue(wifi.isChecked())
        self.assertTrue(panel.radios["Bluetooth"][0].isChecked())
        self.desktop.admin_task = True
        wifi.click()
        self.assertTrue(wifi.isChecked())
        self.desktop.settings.admin.assert_not_called()
        self.desktop.admin_task = False
        wifi.click()
        self.desktop.settings.admin.assert_called_once_with(
            "Turn Wi-Fi off", ["/usr/bin/nmcli", "radio", "wifi", "off"]
        )

    def test_sliders_and_keys(self):
        panel = q.show_controls(self.desktop, self.anchor)
        self.settle(panel)
        self.assertEqual(panel.mute.text(), "Unmute")
        volume = panel.sliders["Sound"][0]
        self.assertEqual(volume.value(), 48)
        self.audio.assert_not_called()
        volume.setValue(59)
        volume.setValue(72)
        panel.flush()
        self.settle(panel)
        self.audio.assert_called_once_with(72)
        panel.mute.click()
        self.settle(panel)
        self.audio.assert_called_with("mute")
        self.light.return_value = 55
        panel.watcher.fileChanged.emit("oryon-media")
        self.settle(panel)
        light = panel.sliders["Display"][0]
        self.assertEqual(light.value(), 55)
        light.setValue(68)
        panel.hide()
        self.settle(panel)
        self.light.assert_called_with(13)
        self.assertFalse(panel.defer.isActive())
        self.assertFalse(panel.watcher.files())
        self.assertTrue(self.anchor.hasFocus())

    def test_keyboard_close(self):
        panel = q.show_controls(self.desktop, self.anchor)
        self.settle(panel)
        self.assertTrue(panel.close_button.hasFocus())
        for _ in range(18):
            widget = self.app.focusWidget()
            self.assertTrue(panel.isAncestorOf(widget))
            self.app.sendEvent(
                widget, QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.NoModifier)
            )
        self.app.sendEvent(
            panel.close_button, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        )
        self.assertFalse(panel.isVisible())
        self.assertTrue(self.anchor.hasFocus())
