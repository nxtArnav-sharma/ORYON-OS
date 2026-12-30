"""Incoming archives, USB filtering and multi-selection using disposable data."""

import gzip
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oryon import core, imports, native, vault
from oryon import files_ops as ops


class Restore(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(core, "SERVERS", self.root / "profiles"))
        self.enterContext(patch.object(core, "BACKUPS", self.root / "backups"))
        self.enterContext(patch.object(core, "state", return_value="Stopped"))
        self.enterContext(
            patch.object(
                native, "executable", return_value=os.getenv("ORYON_TEST_ENGINE")
            )
        )
        self.source = self.root / "shared.zip"
        self.level = gzip.compress(b"\x0a\x00\x00world")
        self.args = "libraries/net/neoforged/neoforge/21.1.268/unix_args.txt"
        self.files = {
            "world/level.dat": self.level,
            "world/playerdata/test.dat": b"player",
            "server.properties": b"online-mode=false\nenable-rcon=true\n",
            "server.jar": b"wrapper",
            "mods/sample.jar": b"fixture",
            "eula.txt": b"eula=true",
            self.args: b"--fml.mcVersion\n1.21.1\n",
        }

    def archive(self, files):
        with zipfile.ZipFile(self.source, "w") as z:
            for key, value in files.items():
                z.writestr(key, value)
        return imports.inspect(self.source)

    def test_raw_to_verified_roundtrip(self):
        item = self.archive(self.files)
        self.assertEqual(item.kind, "Modded server")
        vault.recover(self.source, "New", 25432, raw=item)
        self.assertEqual(core.launcher("New"), ["@" + self.args])
        self.assertEqual(core.config("New")["version"], "1.21.1")
        export = vault.snapshot("New")
        full = imports.inspect(export)
        self.assertEqual(full.kind, "ORYON full server")
        self.assertEqual(full.port, 25432)
        with self.assertRaises(ValueError):
            vault.recover(export, "New", 25433)
        with self.assertRaises(ValueError):
            vault.recover(export, "Copy", 25432)
        vault.recover(export, "Copy", 25433)
        for name in ("Copy", "New"):
            game = core.path(name) / "game"
            self.assertFalse((game / "eula.txt").exists())
            self.assertTrue(
                (game / "server.properties")
                .read_text()
                .endswith("online-mode=true\nenable-rcon=false\nenable-query=false\n")
            )
            self.assertEqual(
                (game / "world/playerdata/test.dat").read_bytes(), b"player"
            )
            self.assertEqual((game / "mods/sample.jar").read_bytes(), b"fixture")

    def test_nested_tar_gz(self):
        archive = self.root / "nested.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            for key, value in self.files.items():
                entry = tarfile.TarInfo(
                    "folder/"
                    + key.replace("neoforged/neoforge", "minecraftforge/forge")
                )
                entry.size = len(value)
                tf.addfile(entry, io.BytesIO(value))
        item = imports.inspect(archive)
        vault.recover(archive, "New", 25565, raw=item)
        self.assertEqual(core.config("New")["software"], "Forge")
        self.assertEqual(
            (core.path("New") / "game/world/level.dat").read_bytes(), self.level
        )

    def test_review_rejects_changed_and_ambiguous_sources(self):
        item = self.archive({"level.dat": self.level})
        self.assertEqual(item.kind, "Java world")
        for key in (
            "../escape",
            "server.properties",
            "another/level.dat",
            "world_nether/data",
            "oryon-backup.json",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.archive({"world/level.dat": self.level, key: b"{}"})
        with self.assertRaises(ValueError):
            item.unchanged()

    def test_bad_loader_does_not_publish(self):
        item = self.archive({**self.files, self.args: b"invalid"})
        with self.assertRaises(ValueError):
            vault.recover(self.source, "New", 25565, raw=item)
        self.assertFalse(core.path("New").exists())

    def test_copy_multiple_and_conflicts(self):
        a, b, dest = [self.root / k for k in ("world", "file", "usb")]
        dest.mkdir()
        a.mkdir()
        (a / "level.dat").write_bytes(self.level)
        b.write_text("hello")
        with self.assertRaises(ValueError):
            ops.copy_selection([a], a)
        self.assertEqual(ops.copy_selection([a, b], dest), 2)
        self.assertEqual((dest / "world/level.dat").read_bytes(), self.level)
        b.write_text("changed")
        with self.assertRaises(ValueError):
            ops.copy_selection([b], dest)
        self.assertEqual((dest / "file").read_text(), "hello")

    def test_hidden_transport_efi_exclusion(self):
        part = dict(type="part", fstype="vfat", uuid="1", mountpoints=[None])
        disk = dict(
            type="disk",
            name="/dev/sdb",
            children=[
                dict(
                    part,
                    name="/dev/sdb1",
                    parttype="c12a7328-f81f-11d2-ba4b-00a0c93ec93b",
                ),
                dict(part, name="/dev/sdb2", uuid="2"),
            ],
        )
        with (
            patch.object(
                ops.system, "output", return_value=json.dumps(dict(blockdevices=[disk]))
            ),
            patch.object(ops, "usb_identity") as check,
        ):
            check.return_value = False
            self.assertEqual(ops.devices(), [])
            check.return_value = True
            self.assertEqual([v.device for v in ops.devices()], ["/dev/sdb2"])
