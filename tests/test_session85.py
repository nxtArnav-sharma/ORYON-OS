"""Exercise session and boot changes against fixtures only."""

import io
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4
from oryon import accounts, dualboot as db, greeter, pin, power


class SignInTests(unittest.TestCase):
    def test_partial_frame(self):
        sock = Mock()
        data = b'{"type":"success"}'
        stream = io.BytesIO(struct.pack("=I", len(data)) + data)
        sock.recv.side_effect = lambda count: stream.read(1)
        self.assertEqual(greeter.exchange(sock, "cancel_session")["type"], "success")
        with self.assertRaises(ConnectionError):
            greeter.exact(sock, 4)
        sock.recv.side_effect = [struct.pack("=I", 65537)]
        with self.assertRaises(ValueError):
            greeter.exchange(sock, "cancel_session")

    def test_only_one_secret_and_no_session_on_error(self):
        secret = {"type": "auth_message", "auth_message_type": "secret"}
        ok = {"type": "success"}
        for script, success in (
            ([secret, ok, ok], True),
            ([secret, secret, ok], False),
            ([ok, ok], False),
            ([secret, {"type": "error"}, ok], False),
        ):
            with (
                patch.dict(os.environ, GREETD_SOCK="fake"),
                patch.object(greeter.socket, "AF_UNIX", 1, create=True),
                patch.object(greeter.socket, "socket", create=True),
                patch.object(greeter, "exchange", side_effect=script) as ipc,
            ):
                self.assertEqual(greeter.authenticate("owner", "demo"), success)
                self.assertEqual(
                    ipc.call_args.args[1],
                    "start_session" if success else "cancel_session",
                )
                self.assertLessEqual(
                    sum(c.kwargs.get("response") == "demo" for c in ipc.call_args_list),
                    1,
                )

    def test_intro_once_and_muted(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, ORYON_MUTE="1", ORYON_SKIP_INTRO="0"),
            patch("tempfile.gettempdir", return_value=tmp),
            patch.object(Path, "read_text", return_value="testboot"),
            patch.object(greeter.subprocess, "run") as play,
        ):
            greeter.intro()
            greeter.intro()
            play.assert_called_once()
            self.assertIn("--volume=0", play.call_args.args[0])
            self.assertIn("--no-border", play.call_args.args[0])

    def test_custom_launcher_unchanged(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(accounts, "STARTUP", Path(tmp) / "session"),
        ):
            accounts.STARTUP.write_bytes(b"custom")
            with self.assertRaises(ValueError):
                accounts.prepare_intro()
            self.assertEqual(accounts.STARTUP.read_bytes(), b"custom")

    def test_power_rule_and_action_scope(self):
        self.assertIn("subject.local && subject.active", accounts.RULE)
        self.assertIn('isInGroup("sudo")', accounts.RULE)
        self.assertNotIn("ignore-inhibit", accounts.RULE)
        with (
            patch.object(power, "login", return_value="yes"),
            patch.object(power, "_execute") as execute,
        ):
            power.request("reboot", ["World"])
            execute.assert_called_once_with("reboot", ["World"], False)
        with patch.object(pin, "package", return_value=Path("demo")):
            for op in (
                "custom",
                "powerpolicy",
                "restorepolicy",
                "quietboot",
                "restoreboot",
            ):
                cmd = pin.command(op)
                self.assertEqual(cmd[-1], op)
                compile(cmd[6], "bootstrap", "exec")


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.uid = str(uuid4())
        (self.root / ".disk").mkdir()
        (self.root / ".disk/info").write_bytes(b"ORYON OS P3\n")
        self.original = (
            f"search --no-floppy --fs-uuid --set=root {self.uid}\nset timeout=5\n"
            + "".join(
                f"menuentry 'ORYON OS   |   {title}' {{\n linux /vmlinuz root=UUID={self.uid} ro {arg}  efi=noruntime noresume systemd.gpt_auto=0\n initrd /initrd.img\n}}\n"
                for title, arg in (
                    ("Installed system", "quiet"),
                    ("Basic graphics", "nomodeset"),
                )
            )
        ).encode()
        self.paths = db.menu_files(self.root)
        for p in self.paths:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(self.original)

    def update(self, restore=False, apply=True):
        return db.menu_update(self.root, self.uid, "efi=noruntime", restore, apply)

    def test_preview_apply_restore(self):
        before, after = self.update(apply=False)
        self.assertEqual(before, self.original)
        self.assertEqual(self.paths[0].read_bytes(), before)
        self.assertIn(b"set default=0\nset timeout_style=hidden", after)
        self.assertIn(b"efi=noruntime", after.split(b"initrd")[0])
        self.assertIn(b"Installed system", after.split(b"initrd")[0])
        self.update()
        self.assertTrue(all(p.read_bytes() == after for p in self.paths))
        self.update(True)
        self.assertTrue(all(p.read_bytes() == before for p in self.paths))

    def test_unknown_or_mixed_menus_refused(self):
        self.paths[1].write_bytes(b"custom")
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.paths[0].read_bytes(), self.original)
        for p in self.paths:
            p.write_bytes(b"custom")
        with self.assertRaises(ValueError):
            self.update()

    def test_original_loader_refused(self):
        (self.root / "EFI/OC").mkdir()
        with self.assertRaises(ValueError):
            self.update()

    def test_rollback_on_write_failure(self):
        original = Path.replace

        def fail_second(p, target):
            if target == self.paths[1]:
                raise OSError("disk full")
            return original(p, target)

        with patch.object(Path, "replace", fail_second), self.assertRaises(OSError):
            self.update()
        self.assertTrue(all(p.read_bytes() == self.original for p in self.paths))
