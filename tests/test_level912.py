"""Regression coverage for editing saved Minecraft worlds."""

import gzip
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oryon import core as c
from oryon import level, rules, vault


def text(value):
    raw = value.encode()
    return struct.pack(">H", len(raw)) + raw


def named(kind, key, payload):
    return bytes([kind]) + text(key) + payload


def compound(key, *items):
    return named(10, key, b"".join(items) + b"\x00")


def names(key, *values):
    return named(
        9, key, struct.pack(">Bi", 8, len(values)) + b"".join(map(text, values))
    )


def metadata(hardcore=0, difficulty=2, structures=1):
    return compound(
        "",
        compound(
            "Data",
            named(1, "Difficulty", bytes([difficulty])),
            named(1, "hardcore", bytes([hardcore])),
            named(7, "Mod bytes", struct.pack(">i", 5) + b"\x01\xff\x00\x80\x99"),
            named(11, "Mod ints", struct.pack(">ii", 1, 42)),
            named(12, "Mod longs", struct.pack(">iq", 1, -42)),
            named(
                9,
                "Mod list",
                struct.pack(">Bi", 10, 1) + named(1, "hardcore", b"\1") + b"\0",
            ),
            compound(
                "WorldGenSettings",
                named(4, "seed", struct.pack(">q", -123456789012345)),
                named(1, "generate_features", bytes([structures])),
            ),
            names("enabled_features", "minecraft:vanilla"),
            compound(
                "DataPacks",
                names("Enabled", "vanilla", "file/bonus.zip"),
                names("Disabled", "file/mobs.zip"),
            ),
        ),
    )


class LevelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.enterContext(
            patch.multiple(
                c,
                SERVERS=root / "servers",
                BACKUPS=root / "backups",
                state=lambda _: "Stopped",
            )
        )
        c.create("Dawn", "Vanilla", "1.21.1", 25565, 2048)
        self.file = c.path("Dawn") / "game/world/level.dat"
        self.file.parent.mkdir()
        self.old = gzip.compress(metadata())
        self.file.write_bytes(self.old)
        self.data, self.stamp = level.inspect("Dawn")

    def test_metadata(self):
        self.assertEqual(
            self.data,
            {
                "Seed": -123456789012345,
                "Difficulty": 2,
                "Hardcore": 0,
                "Generate structures": 1,
                "Enabled features": ["minecraft:vanilla"],
                "Enabled packs": ["vanilla", "file/bonus.zip"],
                "Disabled packs": ["file/mobs.zip"],
            },
        )

    def test_only_requested_bytes_changed(self):
        backup = level.apply(
            "Dawn",
            self.stamp,
            {"Hardcore": 1, "Difficulty": 3, "Generate structures": 0},
        )
        self.assertGreater(vault.verify(backup), 0)
        with zipfile.ZipFile(backup) as z:
            self.assertEqual(z.read("game/world/level.dat"), self.old)
        self.assertEqual(gzip.decompress(self.file.read_bytes()), metadata(1, 3, 0))

    def test_running(self):
        with (
            patch.object(c, "state", return_value="Running"),
            self.assertRaises(ValueError),
        ):
            level.apply("Dawn", self.stamp, {"Difficulty": 1})
        self.assertEqual(self.file.read_bytes(), self.old)

    def test_backup_failure(self):
        with (
            patch.object(vault, "_snapshot", side_effect=OSError("Disk full")),
            self.assertRaises(OSError),
        ):
            level.apply("Dawn", self.stamp, {"Difficulty": 1})
        self.assertEqual(self.file.read_bytes(), self.old)

    def test_failed_replace(self):
        with (
            patch.object(level.os, "replace", side_effect=OSError("Read only")),
            self.assertRaises(OSError),
        ):
            level.apply("Dawn", self.stamp, {"Difficulty": 1})
        self.assertEqual(self.file.read_bytes(), self.old)
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])

    def test_changed_during_backup(self):
        fresh = gzip.compress(metadata(1))
        with (
            patch.object(
                vault,
                "_snapshot",
                side_effect=lambda *args, **kwargs: self.file.write_bytes(fresh),
            ),
            self.assertRaises(ValueError),
        ):
            level.apply("Dawn", self.stamp, {"Difficulty": 1})
        self.assertEqual(self.file.read_bytes(), fresh)
        with self.assertRaises(ValueError):
            level.apply("Dawn", self.stamp, {"Hardcore": 1})

    def test_invalid_edits(self):
        for changes in (
            {"Seed": 1},
            {"Difficulty": 4},
            {"Generate structures": 2},
            {"Hardcore": -1},
            {"Difficulty": "1"},
            {},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                level.apply("Dawn", self.stamp, changes)
        self.assertEqual(self.file.read_bytes(), self.old)

    def test_malformed_or_unknown_level(self):
        for sample in (
            b"",
            metadata()[:-1],
            metadata() + b"\0",
            metadata(3),
            compound(
                "",
                compound(
                    "Data", named(1, "hardcore", b"\0"), named(1, "hardcore", b"\1")
                ),
            ),
            compound("", compound("Data", named(7, "a", b"\xff\xff\xff\xff"))),
            compound("", compound("Data", named(9, "a", b"\x01\x7f\xff\xff\xff"))),
            compound("", compound("Data", named(2, "Difficulty", b"\0\1"))),
            compound("", compound("Data", named(13, "unknown", b""))),
        ):
            with self.subTest(length=len(sample)), self.assertRaises(ValueError):
                level.parse(sample)
        with patch.object(level, "MAX_RAW", 128), self.assertRaises(ValueError):
            level.decode(self.old)
        with self.assertRaises(ValueError):
            level.decode(b"not gzip")

    def test_rules(self):
        self.assertEqual(
            rules.LEGACY["elytra_movement_check"], "disableElytraMovementCheck"
        )
        self.assertEqual(
            rules.LEGACY["player_movement_check"], "disablePlayerMovementCheck"
        )
        self.assertIn("maxCommandForkCount", rules.rule_list("1.21.4"))
        self.assertIn("minecraft:max_command_forks", rules.rule_list("1.21.11"))
