import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from oryon import VERSION, updates, recovery, hotkeys, host

try:
    from PySide6.QtWidgets import QApplication, QLineEdit
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import Qt, QEvent
    from oryon import laptop, gestures, assist
except ImportError:
    QApplication = None


class Profile(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(updates, "ROOT", self.base / "updates"))
        self.enterContext(patch.object(updates, "SETTINGS", self.base / "config"))


class Safety(Profile):
    def test_managed_migration(self):
        f = self.base / ".config/labwc/rc.xml"
        f.parent.mkdir(parents=True)
        f.write_text(hotkeys._bindings(True, False, p5=True))
        with patch.object(hotkeys, "_run"):
            hotkeys._install(self.base)
        self.assertEqual(hotkeys._managed(f)[1:], (True, False))
        self.assertIn("ToggleMagnify", f.read_text())
        self.assertIn('desktops number="4"', f.read_text())

    @unittest.skipIf(os.name == "nt", "flock is a Linux facility")
    def test_two_failed_startups(self):
        updates.atomic(updates.ROOT / "previous", "0.6.0")
        updates.atomic(updates.ROOT / "active", VERSION)
        updates.flag("automatic", True)
        with patch.object(updates, "verify") as verify:
            self.assertFalse(recovery.record())
            self.assertFalse(recovery.record())
            verify.assert_not_called()
            self.assertTrue(recovery.record())
            verify.assert_called_once_with(updates.ROOT / "0.6.0", "0.6.0")
        self.assertEqual(recovery.read("active"), "0.6.0")
        self.assertFalse(updates.flag("automatic"))

    @unittest.skipIf(os.name == "nt", "flock is a Linux facility")
    def test_healthy_start(self):
        from unittest.mock import MagicMock

        updates.atomic(updates.ROOT / "active", VERSION)
        recovery.record()
        view = MagicMock()
        view.isVisible.return_value = False
        recovery.healthy(view)
        self.assertFalse(recovery.read("confirmed"))
        view.isVisible.return_value = True
        recovery.healthy(view)
        self.assertFalse(recovery.read("starting"))
        self.assertEqual(recovery.read("confirmed"), VERSION)
        self.assertFalse(recovery.record())
        self.assertFalse(recovery.read("starting"))

    def test_report_private(self):
        updates.atomic(updates.ROOT / "active", "not-a-version-secret")
        self.assertNotIn("secret", recovery.report())

    def test_power_requires_all_guards(self):
        updates.flag("critical-stop", True)
        with (
            patch("oryon.host.critical", return_value=True),
            patch("oryon.events.post"),
            patch("oryon.hosting.stop_servers", return_value=True) as stop,
            patch("oryon.power.login", return_value="challenge") as login,
            patch("oryon.power._execute") as action,
        ):
            host.protect()
            login.assert_not_called()
            updates.flag("battery-shutdown", True)
            host.protect()
            action.assert_not_called()
            login.return_value = "yes"
            stop.return_value = False
            with self.assertRaises(RuntimeError):
                host.protect()
            action.assert_not_called()
            stop.return_value = True
            host.protect()
            action.assert_called_once_with("poweroff", [], False)


@unittest.skipUnless(QApplication, "needs Qt")
class Access(Profile):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_swipes(self):
        for fingers in (3, 4):
            for x, y, d in [
                (99, 4, "right"),
                (-100, -2, "left"),
                (3, 125, "down"),
                (1, -80, "up"),
            ]:
                self.assertEqual(
                    gestures.direction(fingers, x, y, 80), f"{fingers}-{d}"
                )
        for count, x, y in [(2, 200, 0), (3, 99, 100), (4, 0, 15)]:
            self.assertIsNone(gestures.direction(count, x, y, 80))

    def test_scale_preserves_settings(self):
        old = "A=Y\n"
        env = laptop.environment(old, 40, 125)
        self.assertEqual(laptop.environment(env, 24, 100), old)
        with self.assertRaises(ValueError):
            laptop.environment("QT_SCALE_FACTOR=2", 32, 125)
        with self.assertRaises(ValueError):
            laptop.environment(env + "CUSTOM=foo", 24, 100)

    def test_battery(self):
        for name, value in (
            ("charge_full", "60"),
            ("charge_full_design", "80"),
            ("cycle_count", "35"),
        ):
            (self.base / name).write_text(value)
        self.assertIn("75%", laptop.battery(self.base))

    def test_key_aids(self):
        edit = QLineEdit()
        edit.show()
        edit.setFocus()
        self.app.processEvents()
        self.addCleanup(edit.close)
        self.addCleanup(edit.deleteLater)
        keys = assist.KeyAssist(self.app)
        self.addCleanup(self.app.removeEventFilter, keys)
        self.addCleanup(keys.reset)
        updates.flag("sticky-keys", True)
        keys.configure()

        def send(kind, k, t=""):
            self.app.sendEvent(edit, QKeyEvent(kind, k, Qt.NoModifier, t))

        send(QEvent.KeyPress, Qt.Key_Shift)
        send(QEvent.KeyRelease, Qt.Key_Shift)
        send(QEvent.KeyPress, Qt.Key_A, "a")
        self.assertEqual(edit.text(), "A")
        updates.flag("slow-keys", True)
        keys.configure()
        send(QEvent.KeyPress, Qt.Key_B, "b")
        send(QEvent.KeyRelease, Qt.Key_B, "b")
        self.assertIsNone(keys.pending)
        self.assertEqual(edit.text(), "A")
        edit.setEchoMode(QLineEdit.Password)
        send(QEvent.KeyPress, Qt.Key_C, "c")
        self.assertIsNone(keys.pending)
        self.assertEqual(edit.text(), "Ac")
