"""Native settings regression tests. No external processes or network access required."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oryon import core, system, updates


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires PySide6")
class SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, ORYON_OFFLINE="1"))
        self.enterContext(patch.object(core, "SERVERS", root / "servers"))
        self.enterContext(patch.object(updates, "SETTINGS", root / "config"))
        self.enterContext(patch.object(updates, "ROOT", root / "updates"))
        self.enterContext(patch.object(system, "read", return_value=""))
        self.enterContext(patch.object(system, "live", return_value=False))
        self.enterContext(patch("oryon.hotkeys.sound", return_value=(50, False)))

    def dispose(self, widget):
        widget.hide()
        widget.deleteLater()
        self.app.processEvents()

    def test_settings_park_dock_and_close(self):
        from oryon.desktop import Window
        from PySide6.QtWidgets import QPushButton

        with patch.dict(os.environ, ORYON_SHELL="1"):
            desktop = Window()
            self.addCleanup(self.dispose, desktop)
            self.addCleanup(desktop.end_helpers)
            desktop.show()
            desktop.open_settings("Sound")
            panel = desktop.settings
            page = panel.scroll.widget()
            dot = next(
                b
                for b in panel.findChildren(QPushButton)
                if b.accessibleName() == "Minimize"
            )
            for _ in range(10):
                dot.click()
                self.app.processEvents()
                self.assertTrue(panel.isHidden() and desktop.isVisible())
                self.assertFalse(desktop.isMinimized())
                desktop.tiles["settings"].click()
                self.assertIs(page, panel.scroll.widget())
                self.assertTrue(panel.isVisible())
            panel.close()
            desktop.tiles["settings"].click()
            self.assertEqual(panel.view, "System")

    def test_password_dialog_mismatch_and_cancel(self):
        from PySide6.QtWidgets import QDialogButtonBox, QLineEdit, QLabel
        from PySide6.QtCore import QTimer
        from oryon.settings_window import SettingsWindow
        from oryon import password_ui

        panel = SettingsWindow()
        self.addCleanup(self.dispose, panel)
        panel.open_section("System")
        result = []

        def attempt():
            d = self.app.activeModalWidget()
            try:
                edits = d.findChildren(QLineEdit)
                for field, text in zip(edits, ("dummy", "0007", "0009")):
                    field.setText(text)
                d.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
                result.extend(
                    [
                        len(edits),
                        all(e.echoMode() == QLineEdit.Password for e in edits),
                        d.isVisible(),
                        d.findChild(QLabel, "error").text(),
                    ]
                )
            finally:
                d.reject()

        with patch.object(panel, "work") as work:
            QTimer.singleShot(10, attempt)
            password_ui.password_dialog(panel, True)
            work.assert_not_called()
        self.assertEqual(result[:3], [3, True, True])
        self.assertIn("match", result[3])
        self.assertFalse(password_ui.validate("old", "0007", "0007"))

    def test_power_controls(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QPushButton
        from oryon import power_ui
        from oryon.settings_window import SettingsWindow

        with patch.dict(os.environ, ORYON_SHELL="1"):
            panel = SettingsWindow()
            self.addCleanup(self.dispose, panel)
            panel.open_section("Power")
            buttons = {b.text(): b for b in panel.findChildren(QPushButton)}
            for op, title, icon in power_ui.actions():
                self.assertFalse(icon.isNull())
                self.assertFalse(buttons[title].icon().isNull())
                with (
                    patch.object(panel, "work") as work,
                    patch.object(power_ui, "confirm", return_value=False) as ask,
                ):
                    buttons[title].click()
                    work.call_args.args[1]([])
                    self.assertEqual(work.call_count, 1)
                    self.assertEqual(ask.call_args.args[1], op)
                defaults = []

                def dismiss():
                    dialog = self.app.activeModalWidget()
                    defaults.extend(
                        b.text()
                        for b in dialog.findChildren(QPushButton)
                        if b.isDefault()
                    )
                    dialog.reject()

                QTimer.singleShot(10, dismiss)
                self.assertFalse(power_ui.confirm(panel, op, ["Survival"]))
                self.assertEqual(defaults, ["Cancel"])

    def test_native_icon_registration(self):
        from oryon import identity

        with tempfile.TemporaryDirectory() as path:
            data = Path(path)
            name = "org.oryonos.Desktop"
            tile = identity.artwork(False)
            identity.register(data, name, "ORYON OS", "gui", tile)
            entry = data / "applications" / (name + ".desktop")
            self.assertIn("Icon=" + name, entry.read_text())
            self.assertTrue(
                (data / "icons/hicolor/128x128/apps" / (name + ".png")).is_file()
            )
            icon = data / "icons/hicolor/128x128/apps" / (name + ".png")
            former = icon.read_bytes()
            identity.register(
                data, name, "System Settings", "settings", identity.artwork(True)
            )
            self.assertNotEqual(icon.read_bytes(), former)
            entry.write_text("custom")
            identity.register(data, name, "ORYON OS", "gui", tile)
            self.assertEqual(entry.read_text(), "custom")

    @patch.dict(os.environ, ORYON_SHELL="")
    def test_desktop_routes_preserve_hidden_manager(self):
        from oryon.desktop import Window

        desktop = Window()
        self.addCleanup(self.dispose, desktop)
        desktop.show()
        desktop.hide_app()
        page = desktop.pages.currentWidget()
        for section in system.SECTIONS:
            with self.subTest(section=section):
                desktop.navigate(section)
                self.app.processEvents()
                self.assertEqual(desktop.settings.view, section)
                self.assertTrue(desktop.settings.isVisible())
                self.assertTrue(desktop.settings.isWindow())
                self.assertTrue(desktop.window.isHidden())
                self.assertIs(desktop.pages.currentWidget(), page)
                self.assertEqual(desktop.view, "Overview")
                desktop.settings.close()
        desktop.navigate("Preferences")
        self.assertTrue(desktop.window.isVisible())
        self.assertTrue(desktop.settings.isHidden())

    def test_standalone_settings_search_and_password(self):
        from PySide6.QtWidgets import QPushButton

        from oryon.settings_window import SettingsWindow

        with patch("oryon.desktop.Window", side_effect=AssertionError):
            panel = SettingsWindow()
            self.addCleanup(self.dispose, panel)
            panel.open_section("Sound")
            panel.query.setText("password")
            panel.open_match()
            self.assertEqual(panel.view, "System")
            buttons = panel.scroll.widget().findChildren(QPushButton)
            with (
                patch("oryon.password_ui.password_dialog") as change,
                patch.object(panel, "spawn") as spawn,
            ):
                next(
                    b for b in buttons if b.text().startswith("Change password")
                ).click()
                change.assert_called_once_with(panel)
                spawn.assert_not_called()

    def test_manage_connections_requests_authorization(self):
        from PySide6.QtWidgets import QPushButton
        from oryon.settings_window import SettingsWindow

        panel = SettingsWindow()
        self.addCleanup(self.dispose, panel)
        panel.open_section("Network")
        buttons = panel.scroll.widget().findChildren(QPushButton)
        with patch("oryon.control_center.subprocess.Popen") as launch:
            next(b for b in buttons if b.text() == "Manage connections").click()
            launch.assert_called_once_with(
                ["foot", "--title", "Manage connections", "sudo", "/usr/bin/nmtui"],
                start_new_session=True,
            )
            panel.admin_timer.stop()
            panel.admin_task = None

    def test_release_offered_without_manager(self):
        from PySide6.QtWidgets import QPushButton

        from oryon.settings_window import SettingsWindow

        panel = SettingsWindow()
        self.addCleanup(self.dispose, panel)
        panel.open_section("Updates")
        release = ("1.2.3", "v1.2.3", "Signed test release")
        with patch.object(updates, "install") as install:
            panel.release_available(release, "")
            buttons = panel.scroll.widget().findChildren(QPushButton)
            self.assertIn("Update now", [b.text() for b in buttons])
            install.assert_not_called()
            panel.release_available(None, "Offline")
            self.assertIsNone(panel.release)
            self.assertEqual(panel.status, "Offline")
