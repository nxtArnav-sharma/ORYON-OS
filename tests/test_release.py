import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oryon import core as c
from oryon import host, vault


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(c, "SERVERS", self.root / "servers"))
        self.enterContext(patch.object(c, "BACKUPS", self.root / "backups"))
        self.state = self.enterContext(patch.object(c, "state", return_value="Stopped"))
        c.create("Lab", "Vanilla", "1.21.4", 25565, 2048)
        self.game = c.path("Lab") / "game"
        for folder in ["world", "world_nether", "world_the_end", "mods", "config"]:
            (self.game / folder).mkdir()
            (self.game / folder / "data").write_bytes(folder.encode())
        (self.game / "eula.txt").write_text("eula=true")

    def test_full_round_trip(self):
        archive = vault.snapshot("Lab")
        self.assertGreater(vault.verify(archive), 5)
        vault.recover(archive, "Other", 25566)
        copy = c.path("Other") / "game"
        self.assertEqual((copy / "world_nether/data").read_bytes(), b"world_nether")
        self.assertFalse((copy / "eula.txt").exists())
        self.assertEqual(c.config("Other")["port"], 25566)
        self.assertIn("server-ip=127.0.0.1", (copy / "server.properties").read_text())
        with self.assertRaises(ValueError):
            vault.recover(archive, "Lab", 25567)
        self.assertTrue((self.game / "eula.txt").exists())

    def test_corrupt_and_malicious(self):
        archive = vault.snapshot("Lab")
        with zipfile.ZipFile(archive, "a") as z:
            z.writestr("../outside", "bad")
        with self.assertRaises(ValueError):
            vault.recover(archive, "Bad", 25566)
        self.assertFalse(c.path("Bad").exists())
        with self.assertRaises(ValueError):
            vault.verify(archive)

    def test_modified_data(self):
        src = vault.snapshot("Lab")
        bad = self.root / "bad.zip"
        with zipfile.ZipFile(src) as old, zipfile.ZipFile(bad, "w") as z:
            for key in old.namelist():
                z.writestr(
                    key, b"changed" if key == "game/mods/data" else old.read(key)
                )
        with self.assertRaisesRegex(ValueError, "Checksum"):
            vault.recover(bad, "Bad", 25566)
        self.assertFalse(c.path("Bad").exists())

    def test_retention(self):
        manual = vault.snapshot("Lab")
        a = vault.maintenance("Lab", 1)
        b = vault.maintenance("Lab", 1)
        self.assertTrue(manual.exists() and b.exists())
        self.assertFalse(a.exists())

    def test_restart_on_failure(self):
        self.state.return_value = "Running"
        with (
            patch.object(c, "stop_wait"),
            patch.object(c, "_start") as restart,
            patch.object(vault, "_snapshot", side_effect=OSError("full")),
        ):
            with self.assertRaises(OSError):
                vault.maintenance("Lab")
            restart.assert_called_once_with("Lab")

    def test_profile(self):
        host.tune("Lab", 3072, 250, True, 0)
        self.assertEqual(c.config("Lab")["ram"], 3072)
        with (
            patch.object(host, "available_mb", return_value=3100),
            self.assertRaises(ValueError),
        ):
            host.headroom("Lab", c.config("Lab"))
        self.assertEqual(
            [host.major(x) for x in ("1.16.5", "1.18", "1.20.5", "1.21.4", "26.1")],
            [8, 17, 21, 21, 25],
        )

    def test_no_running_snapshot(self):
        self.state.return_value = "Running"
        with self.assertRaises(ValueError):
            vault.snapshot("Lab")
