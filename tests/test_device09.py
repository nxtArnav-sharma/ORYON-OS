"""Device bridge and Qt controls, with simulated hardware and no power writes."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from oryon import hotkeys, native, power, system, updates

ENGINE = os.getenv("ORYON_TEST_ENGINE")
QT = importlib.util.find_spec("PySide6") is not None
if QT:
    from PySide6.QtWidgets import (
        QApplication,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QLineEdit,
        QProgressBar,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    from oryon import gestures, laptop, quick_controls
    from oryon.control_center import ControlCenter


class DeviceTests(unittest.TestCase):
    @unittest.skipUnless(ENGINE, "Requires a built Linux engine")
    def test_engine(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fixtures = [
            ("swipe", [4, -80, 5, 80], "4-left"),
            ("swipe", [3, -80, 75, 80], ""),
            ("level", "Mono: Playback [62%] [off]", [62, True]),
            (
                "battery",
                {"charge_now": "45", "current_now": "30", "status": "Discharging"},
                [None, 90],
            ),
            (
                "power",
                {"uid": 2000, "inhibitors": [], "sessions": [2000, 1000]},
                ["session", 1],
            ),
            (
                "power",
                {
                    "uid": 1000,
                    "inhibitors": [["idle:shutdown", "block"]],
                    "sessions": [],
                },
                ["inhibitor", 0],
            ),
            (
                "network",
                ["eno1:ethernet:connected", "127.0.0.1/8\n192.0.2.1/24"],
                [["eno1    ·    ethernet    ·    connected"], ["192.0.2.1"], False],
            ),
            (
                "wifi-scan",
                f"*:77:{mac}:WPA2:Café:5G",
                [[True, 77, "Café:5G", "WPA2", mac]],
            ),
            (
                "radios",
                ["wifi:connected:Café:5G", "enabled", " Powered: yes"],
                [True, "Café:5G", True],
            ),
        ]
        with patch.object(native, "executable", return_value=ENGINE):
            for action, data, expected in fixtures:
                with self.subTest(action=action):
                    self.assertEqual(native.request("device", action, data), expected)

    def test_backlight_one_writer(self):
        with (
            patch.object(
                native, "request", return_value=["intel_backlight", 60, 5]
            ) as request,
            patch.object(hotkeys, "_run") as run,
        ):
            self.assertEqual(hotkeys.brightness(-10), 5)
            request.assert_called_once_with("device", "backlight", -10, timeout=0.25)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[-2:], ("intel_backlight", "60"))

    def test_shutdown_identifiers_only(self):
        blockers = [["sleep:shutdown", "Editor", "Private document", "block-weak"]]
        sessions = [["1", 1000, "someone"]]
        for answer in (["inhibitor", 0], None, ["session", 9000], ["clear", 0]):
            with (
                patch.object(power, "login", side_effect=[blockers, sessions]),
                patch.object(power.os, "getuid", create=True, return_value=1000),
                patch.object(native, "request", return_value=answer) as request,
                self.assertRaisesRegex(RuntimeError, "Editor"),
            ):
                power.check_session()
            request.assert_called_once_with(
                "device",
                "power",
                {
                    "uid": 1000,
                    "sessions": [1000],
                    "inhibitors": [["sleep:shutdown", "block-weak"]],
                },
            )

    def test_scan_drops_unsafe_rows_with_or_without_engine(self):
        good = [True, 79, "Home:5G", "WPA3", "11:22:33:44:55:66"]
        raw = "*:79:11:22:33:44:55:66:WPA3:Home:5G\n:112:00:11:22:33:44:55::Bad\n:75:00:11:22:33:44:GG::Bad"
        for rows in (
            None,
            [good, [*good[:-1], "--ask"], [False, 112, *good[2:]], ["broken"]],
        ):
            with (
                patch.object(system, "output", return_value=raw),
                patch.object(native, "request", return_value=rows),
            ):
                self.assertEqual(system.wifi_scan(), [tuple(good)])


@unittest.skipUnless(QT, "Requires PySide6")
class DeviceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(updates, "SETTINGS", self.root / "settings"))
        self.request = self.enterContext(
            patch.object(native, "request", return_value=None)
        )
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.layout = QVBoxLayout(self.window)

    def test_battery_gauge_and_estimate(self):
        panel = self.root / "BAT0"
        panel.mkdir()
        for key, value in {
            "status": "Discharging",
            "capacity": "71",
            "energy_now": "60",
            "current_now": "40",
        }.items():
            (panel / key).write_text(value)
        self.assertNotIn("left", laptop.battery(panel))
        (panel / "power_now").write_text("40")
        self.assertIn("1 h 30 min", laptop.battery(panel))
        with (
            patch.object(laptop, "Path", return_value=self.root),
            patch.object(laptop.shutil, "which", return_value=None),
        ):
            self.assertTrue(laptop.power(self.window, lambda *_: self.layout))
        self.assertEqual(self.window.findChild(QProgressBar).value(), 71)

    def test_gestures_restore_and_cancel(self):
        controller = gestures.Gestures(self.window)
        self.addCleanup(self.app.removeEventFilter, controller)
        self.assertIsNone(gestures.direction(3, float("nan"), 90, 80))
        self.request.assert_not_called()
        self.request.return_value = "4-left"
        self.assertEqual(gestures.direction(4, -120, 5, 80), "4-left")

        def cancel(dialog):
            boxes = dialog.findChildren(QComboBox)
            self.assertEqual(len(boxes), 8)
            boxes[-1].setCurrentText("Search")
            buttons = dialog.findChild(QDialogButtonBox)
            buttons.button(QDialogButtonBox.RestoreDefaults).click()
            self.assertEqual(boxes[-1].currentText(), "Off")
            return QDialog.Rejected

        with patch.object(QDialog, "exec", cancel):
            controller.configure(self.window)
        self.assertIsNone(controller.tester)
        self.assertFalse((updates.SETTINGS / "swipe-4-right").exists())

    def test_wifi_filter_selects_bssid_only(self):
        window = self.window
        window.admin_task = None
        window.admin = Mock()
        window.theme = Mock(light=False, bright="#ffffff")
        window.access_points = [
            (True, 90, "Home", "WPA2", "00:22:33:44:55:66"),
            (False, 77, "Café:5G", "WPA3", "11:22:33:44:55:66"),
        ]
        with (
            patch.object(system, "network", return_value=([], [], True)),
            patch.object(system, "read", return_value="enabled"),
            patch.object(laptop, "connections"),
        ):
            ControlCenter.system_view(window, "Network", self.layout, Mock())
        search = window.findChild(QLineEdit)
        join = next(
            b for b in window.findChildren(QPushButton) if b.text() == "Connect"
        )
        search.setText("unknown")
        self.assertFalse(join.isEnabled())
        search.setText("CAFÉ")
        join.click()
        window.admin.assert_called_once_with(
            "Join Wi-Fi",
            [
                "/usr/bin/nmcli",
                "--ask",
                "device",
                "wifi",
                "connect",
                "11:22:33:44:55:66",
            ],
        )

    def test_multiple_radios_share_one_status_read(self):
        with patch.object(
            system,
            "read",
            side_effect=[
                "wifi:disconnected:\nwifi:connected:Home:5G",
                "enabled",
                "Powered: no",
            ],
        ) as read:
            self.assertEqual(quick_controls.radios()["Wi-Fi"], (True, "Home:5G"))
            self.assertEqual(read.call_count, 3)
