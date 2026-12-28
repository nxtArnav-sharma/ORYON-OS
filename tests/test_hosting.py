"""P6 exercises synthetic sensors and isolated services. Never touch host power."""

import io
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from oryon import core, host, hosting, power, updates, vault


class HostingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(hosting, "SYS", self.root / "devices"))
        self.enterContext(patch.object(core, "SERVERS", self.root / "servers"))
        self.enterContext(patch.object(core, "BACKUPS", self.root / "backups"))
        self.enterContext(patch.object(updates, "SETTINGS", self.root / "config"))
        self.post = self.enterContext(patch.object(hosting.events, "post"))
        self.state = self.enterContext(
            patch.object(core, "state", return_value="Running")
        )
        self.stop = self.enterContext(patch.object(core, "stop_wait"))
        core.create("Dawn", "Vanilla", "1.21.4", 25565, 2048)
        self.device("power_supply/AC/type", "Mains")
        self.device("power_supply/AC/online", "1")
        self.device("power_supply/BAT0/status", "Charging")
        self.device("power_supply/BAT0/capacity", "80")
        self.device("hwmon/hwmon4/name", "coretemp")
        self.device("hwmon/hwmon4/temp1_input", "52000")

    def device(self, key, value):
        path = hosting.SYS / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)

    def test_cpu_temperature_and_sensor_loss(self):
        self.assertIsNone(hosting.risk(starting=True))
        self.device("hwmon/hwmon4/temp1_input", "80000")
        self.assertEqual(hosting.risk(starting=True)[0], "heat")
        self.assertIsNone(hosting.risk())
        self.device("hwmon/hwmon4/temp1_crit", "88000")
        self.assertEqual(hosting.risk()[0], "heat")
        self.device("hwmon/hwmon4/temp1_input", "")
        self.assertEqual(hosting.risk()[0], "guard")

    def test_battery_threshold_and_ac_removal(self):
        self.device("power_supply/BAT0/capacity", "19")
        self.assertEqual(hosting.risk(starting=True)[0], "battery")
        self.assertIsNone(hosting.risk())
        self.device("power_supply/BAT0/capacity", "9")
        self.assertEqual(hosting.risk()[0], "battery")
        self.device("power_supply/AC/online", "0")
        self.assertEqual(hosting.risk()[0], "guard")

    def test_critical_battery_stops_running_servers_only_when_enabled(self):
        core.create("Night", "Vanilla", "1.21.4", 25566, 2048)
        self.state.side_effect = lambda n: "Running" if n == "Dawn" else "Stopped"
        with patch.object(host, "critical", return_value=True):
            host.protect()
            self.stop.assert_not_called()
            updates.flag("critical-stop", True)
            host.protect()
            self.stop.assert_called_once_with("Dawn")
            with self.assertRaisesRegex(ValueError, "AC power"):
                host.headroom("Dawn", core.config("Dawn"))

    def watch(self, message, reads):
        with (
            patch.object(
                os, "fstat", return_value=SimpleNamespace(st_mode=stat.S_IFIFO)
            ),
            patch.object(os, "read", return_value=message),
            patch(
                "select.select",
                side_effect=[([0], [], [])] + [(r, [], []) for r in reads],
            ),
            patch("sys.stdout", new_callable=io.StringIO) as text,
        ):
            hosting.watch()
            self.assertEqual(text.getvalue(), "READY\n")

    def test_watcher_lock_handshake_and_unlock(self):
        with self.assertRaisesRegex(SystemExit, "Screen lock"):
            self.watch(b"NO\n", [])
        self.watch(b"LOCKED\n", [[], [0]])
        self.stop.assert_not_called()

    def test_watcher_stops_on_heat(self):
        with (
            patch.object(hosting, "risk", side_effect=[None, ("heat", "Hot")]),
            self.assertRaisesRegex(SystemExit, "Hot"),
        ):
            self.watch(b"LOCKED\n", [[]])
        self.stop.assert_called_once_with("Dawn")
        self.post.assert_any_call("heat")
        with self.assertRaisesRegex(ValueError, "safety alert"):
            host.headroom("Dawn", core.config("Dawn"))

    def test_status_local_only(self):
        data = b'{"players":{"online":6}}'
        packet = bytes([len(data) + 2, 0, len(data)]) + data
        stream = Mock()
        stream.recv.side_effect = io.BytesIO(packet).read
        with patch.object(hosting.socket, "create_connection") as connect:
            connect.return_value.__enter__.return_value = stream
            self.assertEqual(list(hosting.status()), [("Dawn", "Running", 6)])
            connect.assert_called_once_with(("127.0.0.1", 25565), timeout=0.5)
            self.state.return_value = "Stopped"
            self.assertEqual(list(hosting.status()), [("Dawn", "Stopped", None)])
            self.assertIsNone(hosting.players(22))
            self.assertEqual(connect.call_count, 1)
            self.assertTrue(
                stream.sendall.call_args.args[0].endswith(b"localhost\x63\xdd\1\1\0")
            )

    def test_unknown_player_count(self):
        stream = Mock()
        with patch.object(hosting.socket, "create_connection") as connect:
            connect.return_value.__enter__.return_value = stream
            for payload in (b"", b"\xff" * 10, b"\x04\0\x04{}", b"\x04\0\x02{}"):
                stream.recv.side_effect = io.BytesIO(payload).read
                self.assertIsNone(hosting.players(25565))

    def test_disk_preflight_does_not_interrupt_players(self):
        with (
            patch.object(
                vault.shutil, "disk_usage", return_value=SimpleNamespace(free=100)
            ),
            self.assertRaisesRegex(ValueError, "free space"),
        ):
            vault.maintenance("Dawn")
        self.stop.assert_not_called()

    def test_shutdown_archive_verified_before_poweroff(self):
        updates.flag("shutdown-backup", True)
        self.stop.side_effect = lambda _: setattr(self.state, "return_value", "Stopped")
        with (
            patch.object(power, "check_session"),
            patch.object(power.subprocess, "run") as run,
        ):
            power._execute("poweroff", ["Dawn"], False)
            run.assert_called_once()
        (file,) = core.BACKUPS.rglob("*-shutdown-*.zip")
        self.assertGreaterEqual(vault.verify(file), 2)
        self.post.assert_called_with("backup", "Dawn")

    def test_failed_archive_cancels_power_request(self):
        updates.flag("shutdown-backup", True)
        with (
            patch.object(power, "check_session"),
            patch.object(power.subprocess, "run") as run,
            patch.object(vault, "shutdown_snapshot", side_effect=OSError("No space")),
            self.assertRaisesRegex(RuntimeError, "Backup failed"),
        ):
            power._execute("reboot", ["Dawn"], False)
        run.assert_not_called()
