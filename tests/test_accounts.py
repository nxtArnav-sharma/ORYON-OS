"""No real passwords, system services, package operations or machine changes."""

import importlib.util
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from oryon import accounts, dualboot, pin


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))

    def test_installer_and_custom_password(self):
        for text in ("0007", "a", "two words", "é" * 64, "abcd:xyZ"):
            with (
                self.subTest(text=text),
                patch.object(accounts.getpass, "getpass", return_value=text),
                patch.object(accounts, "run") as run,
            ):
                self.assertTrue(dualboot.valid_password(text))
                accounts.password("owner")
                run.assert_called_once_with(
                    "/usr/sbin/chpasswd",
                    "-c",
                    "YESCRYPT",
                    input=f"owner:{text}\n".encode(),
                )

    def test_invalid_and_mismatched_passwords(self):
        for text in ("", "a\nroot:word", "a\x00b", "a" * 129, "é" * 65, "ok"):
            with (
                self.subTest(text=text),
                patch.object(
                    accounts.getpass, "getpass", side_effect=[text, "different"]
                ),
                patch.object(accounts, "run") as run,
            ):
                self.assertEqual(dualboot.valid_password(text), text == "ok")
                with self.assertRaises(ValueError):
                    accounts.password("owner")
                run.assert_not_called()

    def test_own_local_unlocked_account_only(self):
        with patch.object(
            Path, "read_text", return_value="owner:x:1000:1000::/home/owner:/bin/sh"
        ):
            for uid in (0, 999, 1001):
                with self.assertRaises(ValueError):
                    accounts.local_user(uid)
            from unittest.mock import mock_open

            with patch.object(Path, "open", mock_open(read_data="owner:!locked:2:3")):
                with self.assertRaises(ValueError):
                    accounts.local_user(1000)
            with patch.object(Path, "open", mock_open(read_data="owner:$y$:2:3")):
                self.assertEqual(accounts.local_user(1000), "owner")

    def test_signed_package_and_fresh_auth(self):
        with (
            patch.object(pin, "package", return_value=None),
            self.assertRaises(ValueError),
        ):
            pin.command("password")
        with patch.object(pin, "package", return_value=Path("app.pyz")):
            for action in ("password", "graphical", "console"):
                cmd = pin.command(action)
                self.assertEqual(cmd[:3], ["-k", "--", "/usr/bin/python3"])
                self.assertEqual(cmd[-1], action)
                self.assertIn("source=z.read(helper)", cmd[6])
                self.assertLess(cmd[6].index("pkeyutl"), cmd[6].index("exec(compile"))
            with self.assertRaises(ValueError):
                pin.command("root")

    def test_live_and_non_oryon_refused(self):
        with (
            patch.object(Path, "is_file", return_value=False),
            self.assertRaises(ValueError),
        ):
            accounts.require_installation()
        with (
            patch.object(Path, "is_file", return_value=True),
            patch.object(Path, "is_dir", return_value=True),
            self.assertRaises(ValueError),
        ):
            accounts.require_installation()

    def test_real_greeter_no_auto_login(self):
        config = tomllib.loads(accounts.CONFIG)
        self.assertNotIn("initial_session", config)
        self.assertEqual(config["terminal"]["vt"], 7)
        self.assertEqual(config["default_session"]["user"], "_greetd")
        command = config["default_session"]["command"]
        # greetd adds 'exec ' in front of the configured command.
        self.assertTrue(command.startswith("/usr/bin/env "))
        for part in ("cage -s", "/usr/bin/python3 -I", "/etc/greetd/oryon-greeter.py"):
            self.assertIn(part, command)
        self.assertIn("/opt/oryon/console-session", accounts.SESSION)
        self.assertIn("exec /usr/bin/labwc", accounts.SESSION)
        self.assertTrue(Path("oryon/assets/afterglow.png").is_file())

    @unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires PySide6")
    def test_admin_terminal_is_opt_in(self):
        from oryon import accounts_ui as ui

        panel = Mock()
        with patch.object(
            ui.QMessageBox, "question", return_value=ui.QMessageBox.Cancel
        ):
            ui.request(panel, "admin")
            panel.spawn.assert_not_called()
        with patch.object(ui.QMessageBox, "question", return_value=ui.QMessageBox.Yes):
            ui.request(panel, "admin")
            panel.spawn.assert_called_once_with(
                "foot", "--title", "Administrator Terminal", "/usr/bin/sudo", "-k", "-i"
            )


class GreeterTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(accounts, "BASE", base))
        self.enterContext(patch.object(accounts, "OVERRIDE", base / "d" / "test.conf"))
        self.enterContext(
            patch.object(accounts, "DISPLAY", base / "display-manager.service")
        )
        self.enterContext(patch.object(accounts, "STARTUP", base / "session"))
        accounts.STARTUP.write_bytes(b"ORYON_RETURN")
        self.run = self.enterContext(patch.object(accounts, "run"))
        self.enterContext(
            patch.object(accounts.subprocess, "run", return_value=Mock(returncode=3))
        )
        self.enterContext(
            patch.object(
                accounts.subprocess, "check_output", return_value="graphical.target"
            )
        )
        self.enterContext(patch.dict(sys.modules, {"pwd": Mock()}))
        self.enterContext(patch.object(os, "access", return_value=True))
        self.enterContext(patch.object(os, "fchmod", create=True))

    def test_existing_manager_left_untouched(self):
        accounts.DISPLAY.write_text("existing manager")
        with self.assertRaises(ValueError):
            accounts.enable((b"image", b"program", b"account"))
        self.run.assert_not_called()
        self.assertEqual(accounts.DISPLAY.read_text(), "existing manager")

    def test_custom_settings_left_untouched(self):
        accounts.OVERRIDE.parent.mkdir()
        accounts.OVERRIDE.write_text("custom config")
        with self.assertRaises(ValueError):
            accounts.disable()
        self.run.assert_not_called()

    def test_failed_alias_undo(self):
        with (
            patch.object(os.path, "lexists", return_value=False),
            self.assertRaisesRegex(ValueError, "could not be enabled"),
        ):
            accounts.enable((b"image", b"program", b"account"))
        for path, _, _ in accounts.files((b"", b"", b"")):
            self.assertFalse(path.exists())

    @unittest.skipIf(os.name == "nt", "Linux symlinks")
    def test_roundtrip_does_not_stop_current_session(self):
        def systemctl(*args):
            if args[1] == "enable":
                accounts.DISPLAY.symlink_to(accounts.BASE / "greetd.service")
            if args[1] == "disable":
                accounts.DISPLAY.unlink()

        self.run.side_effect = systemctl
        with patch.object(os.path, "lexists", return_value=False):
            accounts.enable((b"image", b"program", b"account"))
        for path, data, _ in accounts.files((b"image", b"program", b"account")):
            self.assertEqual(path.read_bytes(), data)
        accounts.disable()
        for path, _, _ in accounts.files((b"", b"", b"")):
            self.assertFalse(path.exists())
        self.assertIn(
            call("/usr/bin/systemctl", "enable", "greetd.service"),
            self.run.call_args_list,
        )
        self.assertIn(
            call("/usr/bin/systemctl", "disable", "greetd.service"),
            self.run.call_args_list,
        )
        self.assertFalse(accounts.OVERRIDE.parent.exists())
        self.assertFalse(
            any("--now" in action.args for action in self.run.call_args_list)
        )
