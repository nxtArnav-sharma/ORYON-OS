"""Native dock and application search checks using disposable local profiles."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oryon import core, updates


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires PySide6")
class ShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from oryon.desktop import Window

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, ORYON_OFFLINE="1", ORYON_SHELL=""))
        self.enterContext(patch.object(core, "SERVERS", root / "servers"))
        self.enterContext(patch.object(core, "BACKUPS", root / "backups"))
        self.enterContext(patch.object(core, "state", return_value="Stopped"))
        self.enterContext(patch.object(updates, "SETTINGS", root / "config"))
        core.create("Dawn", "Vanilla", "1.21.4", 25565, 2048)
        self.desktop = Window()
        self.addCleanup(self.desktop.deleteLater)
        self.addCleanup(self.desktop.close)
        self.desktop.show()

    def search(self, text):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLineEdit

        def enter_query():
            dialog = self.app.activeModalWidget()
            try:
                field = dialog.findChild(QLineEdit)
                field.setText(text)
                field.returnPressed.emit()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, enter_query)
        self.desktop.launcher()

    def test_launcher_routing(self):
        w = self.desktop
        w.hide_app()
        with patch.object(w, "open_settings") as settings:
            self.search("no such match")
            settings.assert_not_called()
            self.search("Brightness")
            settings.assert_called_once_with("Display")
            self.assertTrue(w.window.isHidden())
        self.search("Dawn")
        self.assertTrue(w.window.isVisible())
        self.assertEqual(w.view, "Server")
        self.assertEqual(w.current, "Dawn")

    def test_restore_and_reduce_motion(self):
        w = self.desktop
        page = w.pages.currentWidget()
        updates.flag("reduced-motion", True)
        tile = w.tiles["block"]
        tile.slide(1)
        self.assertEqual(tile.shift, 0)
        w.zoom()
        self.assertTrue(w.dock.isHidden())
        w.hide_app()
        self.assertTrue(w.dock.isVisible())
        tile.click()
        self.assertIs(w.pages.currentWidget(), page)
        self.assertTrue(w.window.isVisible())
        w.zoom()
        for width, height in [(800, 570), (1366, 768), (1920, 1080)]:
            w.resize(width, height)
            self.app.processEvents()
            self.assertTrue(w.rect().contains(w.dock.geometry()))
            self.assertFalse(w.dock.geometry().intersects(w.window.geometry()))

    def test_action_search(self):
        w = self.desktop
        self.search("logs Dawn")
        self.assertEqual((w.view, w.current), ("Console", "Dawn"))
        self.search("back up Dawn")
        self.assertEqual(w.view, "Backups")
        with patch.object(w, "copy_address") as copied:
            self.search("copy address Dawn")
            copied.assert_called_once_with("Dawn")

    def test_dock_and_timers(self):
        from oryon.visual import Monitor

        w = self.desktop
        monitor = w.pages.currentWidget().findChild(Monitor)
        self.assertTrue(monitor.timer.isActive())
        w.hide_app()
        self.assertFalse(monitor.timer.isActive())
        self.assertFalse(w.timer.isActive())
        w.restore_app()
        self.assertTrue(monitor.timer.isActive())
        width = w.dock.width()
        w.remove_tile("terminal")
        self.assertTrue(w.tiles["terminal"].isHidden())
        self.assertLess(w.dock.width(), width)
        self.assertTrue(updates.flag("unpinned-terminal"))
        with (
            patch.object(w.windows, "focus", return_value=True) as focus,
            patch.object(w, "spawn") as spawn,
        ):
            self.search("terminal")
            focus.assert_called_once_with("terminal")
            spawn.assert_not_called()

    def test_click_notification(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QListWidget
        from oryon import events

        self.desktop.notify("crash", "Dawn")

        def click():
            rows = self.app.activeModalWidget().findChild(QListWidget)
            rows.itemActivated.emit(rows.currentItem())

        QTimer.singleShot(0, click)
        self.desktop.notifications()
        self.assertFalse(events.unread())
        self.assertEqual(self.desktop.view, "Console")

    def test_lock_art_and_live_guard(self):
        from PySide6.QtCore import QSize
        from oryon import lockscreen

        size = QSize(800, 570)
        self.assertEqual(lockscreen.background(size).size(), size)
        with (
            patch.dict(os.environ, ORYON_SHELL="1", WAYLAND_DISPLAY="wayland-0"),
            patch("oryon.system.live", return_value=True),
        ):
            self.assertFalse(lockscreen.available())
