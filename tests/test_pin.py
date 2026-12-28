"""Keep all PIN fixtures in temporary, unprivileged memory or files."""

import io
import json
import os
import socket
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import Mock, patch

from oryon import pin
from oryon import pin_service as service


class PINTests(unittest.TestCase):
    def test_strict_input(self):
        self.assertTrue(service.valid(b"0021"))
        for v in (
            "0000",
            b"012",
            b"01234",
            b"1 23",
            b"123\n",
            "٢٣٤٥".encode(),
            b"+000",
        ):
            self.assertFalse(service.valid(v))
            with self.assertRaises(ValueError):
                service.enroll(1000, v)

    def test_only_install_signed_payload(self):
        with (
            patch.object(pin, "package", return_value=None),
            self.assertRaises(ValueError),
        ):
            pin.command("set")
        with patch.object(pin, "package", return_value=Path("app.pyz")):
            with self.assertRaises(ValueError):
                pin.command("sudo")
            args = pin.command("set")
            self.assertEqual(
                args[:6], ["-k", "--", "/usr/bin/python3", "-I", "-S", "-c"]
            )
            compile(args[6], "<bootstrap>", "exec")
            self.assertLess(args[6].index("pkeyutl"), args[6].index("exec(compile"))
        self.assertEqual(service.PAM.as_posix(), "/etc/pam.d/swaylock")
        self.assertTrue(service.MANAGED.endswith(service.STANDARD))
        self.assertIn("NoNewPrivileges=yes", service.SERVICE_UNIT)
        self.assertIn("SocketMode=0600", service.SOCKET_UNIT)

    @unittest.skipUnless(sys.platform == "linux", "Linux PAM client")
    def test_password_never_forwarded_to_socket(self):
        import pwd

        with (
            patch.dict(
                os.environ,
                PAM_TYPE="auth",
                PAM_USER=pwd.getpwuid(os.getuid()).pw_name,
                PAM_SERVICE="swaylock",
            ),
            patch.object(socket, "socket") as connect,
        ):
            with patch.object(sys, "stdin", Mock(buffer=io.BytesIO(b"not-a-pin"))):
                self.assertFalse(service.client())
            with (
                patch.dict(os.environ, PAM_SERVICE="sudo"),
                patch.object(sys, "stdin", Mock(buffer=io.BytesIO(b"1234"))),
            ):
                self.assertFalse(service.client())
            connect.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux SO_PEERCRED")
    def test_socket_peer(self):
        caller, peer = socket.socketpair()
        with caller, peer, patch.object(service, "check", return_value=True) as run:
            caller.sendall(b"0009")
            caller.shutdown(socket.SHUT_WR)
            service.serve(peer)
            run.assert_called_once_with(os.getuid(), b"0009")
            self.assertEqual(caller.recv(1), b"Y")

    def fixture(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(service, "BASE", base))
        self.enterContext(patch.object(service, "RECORD", base / "credential"))
        if sys.platform != "linux":
            from contextlib import nullcontext

            self.enterContext(patch.object(service, "exclusive", nullcontext))
            self.enterContext(
                patch.object(service, "atomic", lambda path, v: path.write_bytes(v))
            )
        self.owner = self.enterContext(
            patch.object(service, "account", return_value="profile")
        )
        self.clock = self.enterContext(
            patch.object(service.time, "time", return_value=1000)
        )
        self.record = service.enroll(1000, b"0023")
        service.atomic(service.RECORD, json.dumps(self.record).encode())

    def test_persistent_limits(self):
        self.fixture()
        self.assertNotIn("0023", self.record.values())
        if sys.platform == "linux":
            self.assertEqual(service.RECORD.stat().st_mode & 0o777, 0o600)
        for failures, seconds in enumerate(service.COOLDOWNS, 1):
            self.assertFalse(service.check(1000, b"0024"))
            self.assertFalse(service.check(1000, b"0023"))
            row = json.loads(service.RECORD.read_bytes())
            self.assertEqual(row["failures"], failures)
            self.assertEqual(row["after"], self.clock.return_value + seconds)
            self.clock.return_value += seconds + 1
        self.clock.return_value += 86400
        self.assertFalse(service.check(1000, b"0023"))

    def test_password_change_and_success(self):
        self.fixture()
        self.assertFalse(service.check(1001, b"0023"))
        self.assertFalse(service.check(1000, b"0012"))
        self.clock.return_value += 10
        self.assertTrue(service.check(1000, b"0023"))
        self.assertEqual(json.loads(service.RECORD.read_bytes())["failures"], 0)
        self.owner.return_value = "changed"
        self.assertFalse(service.check(1000, b"0023"))

    def test_storage_error_prevents_unlock(self):
        self.fixture()
        with (
            patch.object(service, "atomic", side_effect=OSError),
            patch.object(service, "derive") as compare,
        ):
            with self.assertRaises(OSError):
                service.check(1000, b"0023")
            compare.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Debian service provisioning")
    def test_setup_is_scoped_and_reversible(self):
        """Exercise provisioning under a temp directory. Never touch actual PAM."""
        self.fixture()
        home = service.BASE
        service.RECORD.unlink()
        for key in ("PAM", "SOCKET", "SERVICE", "VERIFIER"):
            self.enterContext(patch.object(service, key, home / key))
        self.enterContext(patch.object(os, "geteuid", return_value=0))
        self.enterContext(patch.object(sys.stdin, "isatty", return_value=True))
        self.enterContext(patch("getpass.getpass", return_value="0023"))
        self.enterContext(patch.object(Path, "is_file", return_value=True))
        control = self.enterContext(patch.object(service, "systemctl"))
        real_stat = Path.stat

        def simulated_owner(path, *args, **kwargs):
            result = real_stat(path, *args, **kwargs)
            if path == home:
                return Mock(st_uid=0, st_mode=result.st_mode)
            return result

        self.enterContext(patch.object(Path, "stat", simulated_owner))
        service.PAM.write_bytes(b"custom")
        with self.assertRaises(SystemExit):
            service.configure("set", 1000, b"mock")
        self.assertEqual(service.PAM.read_bytes(), b"custom")
        control.assert_not_called()
        service.PAM.write_bytes(service.STANDARD)
        service.configure("set", 1000, b"mock")
        self.assertEqual(service.PAM.read_bytes(), service.MANAGED)
        self.assertEqual(service.VERIFIER.read_bytes(), b"mock")
        self.assertTrue(service.check(1000, b"0023"))
        with self.assertRaises(SystemExit):
            service.configure("remove", 1001, b"")
        service.configure("remove", 1000, b"")
        self.assertEqual(service.PAM.read_bytes(), service.STANDARD)
        for path in (service.RECORD, service.SOCKET, service.SERVICE, service.VERIFIER):
            self.assertFalse(path.exists())


@unittest.skipUnless(find_spec("PySide6"), "Qt desktop")
class LockTests(unittest.TestCase):
    def test_before_sleep_lock(self):
        from oryon import lockscreen

        args = lockscreen.idle_args(3, True)
        self.assertEqual(args[0], "-w")
        self.assertIn("180", args)
        self.assertIn("before-sleep", args)
        self.assertIn(" -f ", args[-1])
        self.assertNotIn("timeout", lockscreen.idle_args(-1, False))
        self.assertNotIn("before-sleep", lockscreen.idle_args(5, False))

    def test_no_second_locker(self):
        from oryon import lockscreen

        called = Mock()
        with patch.object(lockscreen, "available", return_value=True):
            lockscreen.lock_ready(Mock(_locker=object()), called)
        called.assert_called_once_with(False)
