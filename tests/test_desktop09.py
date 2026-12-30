"""Cross-check 0.9 desktop interactions with temporary user data only."""

import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from oryon import VERSION, accounts, core, dualboot, events, native, pin, updates

ENGINE = os.getenv("ORYON_TEST_ENGINE")
QT = importlib.util.find_spec("PySide6")


class Contracts(unittest.TestCase):
    def test_signed_login_actions(self):
        with patch.object(pin, "package", return_value=Path("/tmp/demo")):
            for action in ("rename", "cancelrename"):
                cmd = pin.command(action)
                self.assertEqual(cmd[-1], action)
                compile(cmd[6], "bootstrap", "exec")
        for login in ("", "A", "1admin", "a:b", "--root", "user\nid", "x" * 32):
            self.assertFalse(accounts.valid_login(login))
            self.assertFalse(dualboot.valid_login(login))
        self.assertTrue(dualboot.valid_login("astaroth"))
        self.assertFalse(dualboot.valid_login("root"))
        with patch.object(dualboot, "preflight") as disk:
            with self.assertRaises(ValueError):
                dualboot.deploy("demo", "0000", "-bad")
            disk.assert_not_called()

    def test_activity_privacy_and_order(self):
        for kind, subject in (
            ("heat", "hidden"),
            ("update", "secret"),
            ("backup", "../other"),
        ):
            self.assertFalse(events.valid(kind, subject))
        rows = [
            ["backup", "Dawn", 100, 1],
            ["disk", "", 104, 1],
            ["crash", "Sun", 101, 1],
        ]
        self.assertEqual(
            events.groups(rows),
            {"All": [0, 1, 2], "Critical": [1, 2], "Servers": [0, 2], "System": [1]},
        )

    def test_malformed_release(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(updates, "ROOT", Path(folder)),
            patch.object(
                updates.net,
                "get",
                return_value={
                    "tag_name": "v1.2.3",
                    "assets": [
                        {"name": "oryon.pyz"},
                        {"name": "oryon.pyz"},
                        {"name": "oryon.pyz.sig"},
                    ],
                },
            ),
        ):
            self.assertIsNone(updates.release())

    @unittest.skipUnless(ENGINE, "Linux engine")
    def test_native_activity_release_and_recovery(self):
        with patch.object(native, "executable", return_value=ENGINE):
            req = lambda action, data: native.request("desktop", action, data)
            self.assertEqual(req("health", {})["version"], VERSION)
            fresh = {"active": VERSION, "previous": "0.8.5"}
            self.assertEqual(req("startup", fresh), "begin")
            for n, action in enumerate(("retry", "restore"), 1):
                fresh["starting"] = VERSION + " " + str(n)
                self.assertEqual(req("startup", fresh), action)
            fresh["confirmed"] = VERSION
            self.assertEqual(req("startup", fresh), "ignore")
            candidate = {
                "item": {
                    "tag_name": "v1.0.1",
                    "assets": [{"name": "oryon.pyz"}, {"name": "oryon.pyz.sig"}],
                },
                "active": VERSION,
                "running": VERSION,
            }
            self.assertEqual(req("release", candidate)["release"][0], "1.0.1")
            candidate["item"]["prerelease"] = True
            self.assertIsNone(req("release", candidate)["release"])
            rows = [["crash", "Sun", 100, 1]]
            self.assertEqual(
                native.request(
                    "activity",
                    "merge",
                    {"rows": rows, "event": ["crash", "Sun", 101, 1]},
                ),
                [["crash", "Sun", 101, 2]],
            )
            if os.geteuid() != 0:
                self.assertNotEqual(
                    subprocess.run(
                        [ENGINE, "apply-account"], capture_output=True
                    ).returncode,
                    0,
                )


@unittest.skipUnless(QT, "Requires Qt 6")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, ORYON_OFFLINE="1", ORYON_SHELL=""))
        self.enterContext(patch.object(core, "SERVERS", root / "servers"))
        self.enterContext(patch.object(core, "BACKUPS", root / "backups"))
        self.enterContext(patch.object(core, "state", return_value="Stopped"))
        self.enterContext(patch.object(updates, "SETTINGS", root / "config"))
        self.enterContext(patch.object(native, "executable", return_value=ENGINE))
        from oryon.desktop import Window

        core.create("Dawn", "Vanilla", "1.21.4", 25565, 2048)
        self.w = Window()
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)
        self.addCleanup(self.w.end_helpers)
        self.w.show()

    def modal(self, fn, check):
        from PySide6.QtCore import QTimer

        errors = []

        def inspect():
            dialog = self.app.activeModalWidget()
            try:
                check(dialog)
            except Exception as error:
                errors.append(error)
            finally:
                if dialog and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, inspect)
        fn()
        if errors:
            raise errors[0]

    def test_compact_order_persists(self):
        from PySide6.QtWidgets import QCheckBox, QPushButton

        before = self.w.dock.width()

        def change(d):
            buttons = {b.text(): b for b in d.findChildren(QPushButton)}
            next(
                b for b in d.findChildren(QCheckBox) if b.text() == "Compact icons"
            ).click()
            buttons["Move right"].click()
            buttons["Apply"].click()

        self.modal(self.w.customize_dock, change)
        self.assertEqual(self.w.dock_order[:2], ["folder", "launcher"])
        self.assertLess(self.w.dock.width(), before)
        self.w.apply_dock()
        self.assertEqual(
            self.w.dock.layout().itemAt(0).widget(), self.w.tiles["folder"]
        )
        self.assertEqual(self.w.dock.layout().count(), len(self.w.tiles) + 1)

    def test_launch_and_settings_search(self):
        from PySide6.QtWidgets import QLineEdit, QListWidget, QPushButton

        def check(d):
            q = d.findChild(QLineEdit)
            q.setText("critical")
            next(
                b for b in d.findChildren(QPushButton) if b.text() == "Servers"
            ).click()
            q.setText("logs dawn")
            self.assertEqual(d.findChild(QListWidget).count(), 1)
            q.returnPressed.emit()

        self.modal(self.w.launcher, check)
        self.assertEqual(self.w.view, "Console")
        self.w.open_settings("Display")
        panel = self.w.settings
        panel.query.setText("login password")
        if ENGINE:
            self.assertIsNotNone(panel.index.process)
        panel.open_match()
        self.assertEqual(panel.view, "System")
        self.assertIsNone(panel.index.process)
        panel.close()

    def test_settings_navigation(self):
        w = self.w
        w.open_settings("Network")
        w.open_settings("Power")
        w.settings.history_step(-1)
        self.assertEqual(w.settings.view, "Network")
        w.settings.history_step(1)
        self.assertEqual(w.settings.view, "Power")
        w.settings.history_step(-1)
        w.open_settings("System")
        self.assertFalse(w.settings.history_buttons[1].isEnabled())
        w.settings.close()

    def test_notification_filter_clear(self):
        from PySide6.QtWidgets import QListWidget, QPushButton

        events.post("crash", "Dawn")
        events.post("update", "1.0.1")

        def check(d):
            controls = d.findChildren(QPushButton)
            next(b for b in controls if b.text() == "Critical").click()
            self.assertEqual(d.findChild(QListWidget).count(), 1)
            events.post("backup", "Dawn")
            next(b for b in controls if b.text() == "Clear visible").click()

        self.modal(self.w.notifications, check)
        self.assertEqual([r[0] for r in events.read()], ["backup", "update"])

    def test_content_tabs(self):
        from PySide6.QtWidgets import QPushButton, QLineEdit

        self.w.showpage("Content")
        page = self.w.pages.currentWidget()
        buttons = {b.text(): b for b in page.findChildren(QPushButton)}
        field = page.findChild(QLineEdit)
        buttons["CurseForge"].click()
        self.assertFalse(field.isEnabled())
        buttons["Installed  (0)"].click()
        self.assertTrue(field.isEnabled())
        self.assertFalse(buttons["Remove"].isEnabled())
        buttons["Modrinth"].click()
        self.assertTrue(buttons["Search"].isEnabled())
