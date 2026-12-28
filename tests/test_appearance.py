"""User preferences and safe offline Settings behavior."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oryon import updates


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires PySide6")
class AppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from oryon.settings_window import SettingsWindow

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, ORYON_OFFLINE="1", LABWC_PID="", ORYON_SHELL="")
        )
        self.enterContext(patch.object(updates, "SETTINGS", root))
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        self.panel = SettingsWindow()
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.panel.hide)

    def buttons(self):
        from PySide6.QtWidgets import QAbstractButton

        return {
            b.accessibleName() or b.text(): b
            for b in self.panel.scroll.widget().findChildren(QAbstractButton)
        }

    def test_light_and_accent(self):
        from oryon.appearance import Theme

        self.panel.open_section("Appearance")
        self.buttons()["Light"].click()
        self.buttons()["Rose"].click()
        theme = Theme()
        self.assertTrue(theme.light)
        self.assertIn(theme.accent, self.app.styleSheet())
        self.assertEqual(theme.name, "Rose")
        self.assertTrue(self.buttons()["Rose"].isChecked())
        self.buttons()["Dark"].click()
        self.assertFalse(Theme().light)
        updates.atomic(updates.SETTINGS / "accent", "unexpected")
        self.assertEqual(Theme().name, "Blue")

    def test_keyboard_and_accessibility(self):
        self.panel.open_section("Appearance")
        self.panel.step(1)
        self.assertEqual(self.panel.view, "Accessibility")
        buttons = self.buttons()
        for name in ("High contrast", "Reduce motion", "Larger text"):
            buttons[name].click()
        self.assertTrue(updates.flag("reduced-motion"))
        self.assertTrue(self.panel.theme.contrast)
        self.assertIn("font:16px", self.app.styleSheet())
        self.panel.step(-1)
        self.assertEqual(self.panel.view, "Appearance")

    def test_profile(self):
        from PySide6.QtWidgets import QLineEdit
        from oryon.appearance import display_name

        with (
            patch("oryon.system.read", return_value="UTC"),
            patch("oryon.system.live", return_value=False),
        ):
            self.panel.open_section("System")
        entry = self.panel.scroll.widget().findChild(QLineEdit)
        entry.setText("  Pilot  ")
        self.buttons()["Save display name"].click()
        self.assertEqual(display_name(), "Pilot")

    def test_assistive_tools_opt_in(self):
        with patch("oryon.control_center.shutil.which", return_value=None):
            self.panel.open_section("Accessibility")
            self.assertNotIn("Start Orca", self.buttons())
        with (
            patch("oryon.control_center.shutil.which", return_value="/usr/bin/orca"),
            patch.object(self.panel, "spawn") as launch,
        ):
            self.panel.open_section("Accessibility")
            launch.assert_not_called()
            self.buttons()["Start Orca"].click()
            launch.assert_called_once_with("orca")

    def test_trackpad(self):
        with (
            patch.dict(os.environ, ORYON_SHELL="1", LABWC_PID="123"),
            patch("oryon.hotkeys.touchpad", return_value=(False, True)) as pad,
            patch.object(self.panel, "work", side_effect=lambda fn: fn()),
        ):
            self.panel.open_section("Accessibility")
            self.buttons()["Tap to click"].click()
            pad.assert_called_with(tap=False)
            self.buttons()["Natural scrolling"].click()
            pad.assert_called_with(natural=True)
            pad.side_effect = RuntimeError("Custom configuration")
            self.panel.open_section("Accessibility")
            self.assertNotIn("Tap to click", self.buttons())
