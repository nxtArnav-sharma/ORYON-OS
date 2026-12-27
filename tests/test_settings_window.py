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
            with patch.object(panel, "spawn") as spawn:
                next(
                    b for b in buttons if b.text().startswith("Change password")
                ).click()
                self.assertEqual(spawn.call_args.args[-1], "/usr/bin/passwd")
                self.assertNotIn("sudo", spawn.call_args.args)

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
