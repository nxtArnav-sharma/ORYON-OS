"""Exercise 0.8 desktop boundaries with no real profiles or admin changes."""

import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from oryon import core, files_ops, native, native_payload, updates


class DesktopRelease(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_inventory(self):
        (self.root / "one").write_bytes(b"world")
        (self.root / "more").mkdir()
        (self.root / "more" / "two").write_bytes(b"data")
        skipped = 0
        if os.name == "posix":
            (self.root / "link").symlink_to(self.root)
            skipped = 1
        with patch.object(native, "_query", return_value=[True, 0, 1]):
            self.assertEqual(files_ops.inventory(self.root), (2, 9, skipped))
        with patch.object(native, "_query", return_value=[3, 20, 1]):
            self.assertEqual(files_ops.inventory(self.root), (3, 20, 1))

    def test_process_protocol(self):
        rows = [["java", "124", 140.0, 900.2]]
        self.assertEqual(native._processes(rows), rows)
        for data in [
            rows * 301,
            None,
            [["x", "1", float("nan"), 0]],
            [[1, 2, 3, 4]],
            [["x", "2", 1, -1]],
        ]:
            with self.assertRaises(ValueError):
                native._processes(data)

    @unittest.skipUnless(os.name == "posix", "Linux engine cache")
    def test_cache_recovers_corrupt_payload_and_rejects_shared_directory(self):
        package = self.root / "test.pyz"
        folder = self.root / "cache"
        with zipfile.ZipFile(package, "w") as z:
            z.writestr("native/oryon-engine", b"fixture")
            z.writestr("native/sha256", hashlib.sha256(b"fixture").hexdigest())
        target = native_payload.extract(package, folder)
        self.assertTrue(target)
        target.write_bytes(b"damaged")
        self.assertEqual(
            native_payload.extract(package, folder).read_bytes(), b"fixture"
        )
        folder.chmod(0o755)
        self.assertIsNone(native_payload.extract(package, folder))

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires PySide6")
    def test_sign_in_and_window_lifetime(self):
        from oryon.desktop import Window, QApplication

        self.enterContext(
            patch.dict(
                os.environ,
                ORYON_SHELL="1",
                ORYON_OFFLINE="1",
                QT_QPA_PLATFORM="offscreen",
            )
        )
        self.enterContext(patch.object(core, "SERVERS", self.root / "servers"))
        self.enterContext(patch.object(updates, "SETTINGS", self.root / "settings"))
        self.enterContext(patch.object(native, "executable", return_value=None))
        app = QApplication.instance() or QApplication([])
        w = Window()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        self.addCleanup(w.end_helpers)
        w.show()
        app.processEvents()
        self.assertIsNone(w._settings)
        self.assertTrue(w.window.isHidden())
        self.assertFalse(w.timer.isActive())
        self.assertIsNone(w.server_indicator.proc)
        w.open_settings("System")
        self.assertTrue(w.settings.isVisible())
        self.assertTrue(w.window.isHidden())
        w.settings.close()
        w.restore_app()
        self.assertTrue(w.window.isWindow())
        self.assertTrue(w.window.isVisible())
        w.close_manager()
        self.assertEqual(w.pages.count(), 0)
        w.open_monitor()
        monitor = w.monitor_window
        self.assertTrue(monitor.poll.isActive())
        monitor.hide()
        self.assertFalse(monitor.poll.isActive())
        monitor.close()
        self.assertIsNone(w.monitor_window)
