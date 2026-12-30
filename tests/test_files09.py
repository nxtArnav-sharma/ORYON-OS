"""Files and world import checks using disposable local directories only."""

import gzip
import hashlib
import importlib.util
import json
import os
import stat
import tempfile
import unittest
import zipfile
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from oryon import core, native, updates, worlds
from oryon import files_ops as ops


class FilePlans(unittest.TestCase):
    engine = None

    def setUp(self):
        self.enterContext(patch.object(native, "executable", return_value=self.engine))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(core, "SERVERS", self.root / "servers"))
        self.enterContext(patch.object(core, "BACKUPS", self.root / "backups"))
        self.enterContext(patch.object(core, "state", return_value="Stopped"))
        self.world = core.path("Sun") / "game/world"
        self.world.mkdir(parents=True)
        self.original = gzip.compress(b"\x0a\0\0original")
        (self.world / "level.dat").write_bytes(self.original)
        self.archive = self.root / "sample.zip"

    def test_search_hidden_links_and_limits(self):
        hidden = self.root / ".secret"
        hidden.mkdir()
        (hidden / "LEVEL.dat").touch()
        if os.name == "posix":
            (self.root / "linked").symlink_to(self.world)
        self.assertEqual(
            ops.search(self.root, "Level").paths, [self.world / "level.dat"]
        )
        self.assertEqual(len(ops.search(self.root, "Level", hidden=True).paths), 2)
        for i in range(202):
            (self.root / f"item{i}").touch()
        found = ops.search(self.root, "item")
        self.assertTrue(found.limited)
        self.assertEqual(len(found.paths), 200)
        with self.assertRaises(ValueError):
            ops.search(self.root, " ")

    def test_preview_only_reads_index(self):
        with zipfile.ZipFile(self.archive, "w") as z:
            for i in range(201):
                z.writestr(f"picture{i}", b"data")
        with patch.object(zipfile.ZipFile, "open", side_effect=AssertionError):
            count, size, members = ops.zip_preview(self.archive)
        self.assertEqual((count, size, len(members)), (201, 804, 200))
        self.assertEqual(members[0], ("picture0", 4))
        self.assertFalse((self.root / "sample").exists())

    def test_conflicts_and_devices_rejected_before_inflating(self):
        fifo = zipfile.ZipInfo("pipe")
        fifo.external_attr = (stat.S_IFIFO | 0o600) << 16
        for second in ("a/file", "./a", "../escape", fifo):
            with self.subTest(second=second):
                with zipfile.ZipFile(self.archive, "w") as z:
                    z.writestr("a", b"data")
                    z.writestr(second, b"")
                with (
                    patch.object(zipfile.ZipFile, "open", side_effect=AssertionError),
                    self.assertRaises(ValueError),
                ):
                    ops.extract(self.archive)
                self.assertFalse((self.root / "sample").exists())

    def test_explicit_rejection_and_malformed_reply(self):
        with (
            patch.object(native, "request", return_value={"error": "Denied"}),
            self.assertRaisesRegex(ValueError, "Denied"),
        ):
            worlds.backup("Sun")
        response = {
            "paths": ["../level.dat"],
            "scanned": 1,
            "skipped": 0,
            "limited": False,
        }
        with (
            patch.object(native, "request", return_value=response),
            self.assertRaisesRegex(ValueError, "Invalid search result"),
        ):
            ops.search(self.root, "level")
        self.assertFalse(core.BACKUPS.exists())

    def test_restore_checks_space_and_running_server_before_publishing(self):
        with patch.object(worlds.shutil, "disk_usage") as usage:
            usage.return_value.free = worlds.RESERVE
            with self.assertRaisesRegex(ValueError, "Not enough free space"):
                worlds.backup("Sun")
        with (
            patch.object(core, "state", side_effect=["Stopped", "Running"]),
            self.assertRaises(ValueError),
        ):
            worlds.backup("Sun")
        self.assertEqual(list(core.BACKUPS.rglob("*.zip")), [])
        with zipfile.ZipFile(self.archive, "w") as z:
            z.writestr("one/level.dat", self.original)
            z.writestr("two/level.dat", self.original)
        with self.assertRaisesRegex(ValueError, "single world"):
            worlds.restore("Sun", self.archive)
        self.assertEqual((self.world / "level.dat").read_bytes(), self.original)

    def test_round_trip_and_engine_parity(self):
        (self.world / "region").mkdir()
        (self.world / "region/data.mca").write_bytes(b"blocks")
        with patch.object(native, "executable", return_value=None):
            fallback = worlds._plan(self.world)
            search = ops.search(self.root, "level")
        if self.engine:
            self.assertIsNotNone(
                native.request("files", "backup", {"root": str(self.world)})
            )
        plan, required = worlds._plan(self.world)
        self.assertEqual(
            ([(Path(k).as_posix(), n) for k, n in plan], required), fallback
        )
        self.assertEqual(ops.search(self.root, "level"), search)
        archive = worlds.backup("Sun")
        (self.world / "level.dat").write_bytes(b"current")
        safety = worlds.restore("Sun", archive)
        self.assertEqual((self.world / "level.dat").read_bytes(), self.original)
        self.assertEqual((self.world / "region/data.mca").read_bytes(), b"blocks")
        with zipfile.ZipFile(safety) as z:
            self.assertEqual(z.read("world/level.dat"), b"current")

    def test_usb_only_idle_disks_can_eject(self):
        part = {
            "name": "/dev/sdb1",
            "uuid": "a",
            "fstype": "vfat",
            "mountpoints": [None],
        }
        other = {
            "name": "/dev/sdb2",
            "uuid": "b",
            "fstype": "ext4",
            "mountpoints": ["/run/live/medium"],
        }
        disk = {
            "name": "/dev/sdb",
            "type": "disk",
            "tran": "usb",
            "children": [part, other],
        }
        data = {"blockdevices": [disk, {**disk, "tran": "sata"}]}
        if self.engine:
            self.assertIsNotNone(native.request("files", "volumes", data))
        with patch.object(
            ops.system, "output", side_effect=lambda *_: json.dumps(data)
        ):
            self.assertEqual(ops.devices(), [ops.Volume("/dev/sdb1", "a", "sdb1", "")])
            other["mountpoints"] = [None]
            self.assertEqual(ops.devices()[0].ejectable, "/dev/sdb")
            other["fstype"] = "swap"
            self.assertFalse(ops.devices()[0].ejectable)


@unittest.skipUnless(
    os.getenv("ORYON_TEST_ENGINE"), "Set ORYON_TEST_ENGINE for Rust parity"
)
class NativeFilePlans(FilePlans):
    engine = os.getenv("ORYON_TEST_ENGINE")


class UpdateStorage(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.object(updates, "VERSION", "0.9.0"))
        self.root = home / "updates"
        self.root.mkdir()
        self.enterContext(patch.object(updates, "ROOT", self.root))
        if os.name != "posix":
            self.enterContext(patch.object(updates, "_transaction", nullcontext))
        self.cache = home / ".cache/oryon/engine"
        self.digest = hashlib.sha256(b"engine").hexdigest()
        (self.root / "active").write_text("0.8.5")
        (self.root / "previous").write_text("0.8.0")

        def verified(path, version):
            if (path / "oryon.pyz.sig").read_bytes() != b"valid":
                raise ValueError("Wrong signature.")

        self.enterContext(patch.object(updates, "verify", side_effect=verified))

    def release(self, version):
        directory = self.root / version
        directory.mkdir()
        with zipfile.ZipFile(directory / "oryon.pyz", "w") as z:
            z.writestr("version", version)
            z.writestr("native/sha256", self.digest)
        (directory / "oryon.pyz.sig").write_bytes(b"valid")
        cache = self.cache / version
        cache.mkdir(parents=True)
        (cache / ("engine-" + self.digest)).write_bytes(b"engine")
        return directory

    def test_only_verified_superseded_files_and_matching_cache(self):
        for version in ("0.8.5", "0.8.0", "0.9.0", "0.9.1", "0.8.6", "0.7.0"):
            self.release(version)
        (self.release("0.6.0") / "note").touch()
        (self.release("0.5.0") / "oryon.pyz.sig").write_bytes(b"invalid")
        self.release("0.4.0")
        (self.cache / "0.4.0" / ("engine-" + self.digest)).write_bytes(b"wrong")
        if os.name == "posix":
            (self.root / "0.3.0").symlink_to(self.root / "0.8.0")
        plan = updates.reclaimable()
        self.assertEqual(list(plan), ["0.7.0"])
        size = updates.reclaim_size(plan)
        self.assertGreater(size, 0)
        self.assertEqual(updates.reclaim(plan), size)
        self.assertFalse((self.root / "0.7.0").exists())
        self.assertFalse((self.cache / "0.7.0").exists())
        for version in (
            "0.8.5",
            "0.8.0",
            "0.9.0",
            "0.9.1",
            "0.8.6",
            "0.6.0",
            "0.5.0",
            "0.4.0",
        ):
            self.assertTrue((self.root / version / "oryon.pyz").exists())
            self.assertTrue((self.cache / version).is_dir())

    def test_selection_and_file_changes_cancel_cleanup(self):
        directory = self.release("0.7.0")
        plan = updates.reclaimable()
        (self.root / "previous").write_text("0.7.0")
        with self.assertRaises(ValueError):
            updates.reclaim(plan)
        (self.root / "previous").write_text("0.8.0")
        (directory / "user-file").touch()
        with self.assertRaises(ValueError):
            updates.reclaim(plan)
        self.assertTrue((directory / "oryon.pyz").exists())
        self.assertTrue((directory / "user-file").exists())


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires Qt")
class FilesDialogs(unittest.TestCase):
    def test_search_reveal_and_zip_preview(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QTreeWidget, QWidget

        from oryon import files

        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        app = QApplication.instance() or QApplication([])
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(updates, "SETTINGS", root / "config"))
        desktop = QWidget()
        self.addCleanup(desktop.close)
        target = root / "nested/map.zip"
        target.parent.mkdir()
        with zipfile.ZipFile(target, "w") as z:
            z.writestr("file.txt", "hello")
        view = files.open_files(desktop, root)
        self.addCleanup(app.processEvents)
        self.addCleanup(view.close)
        view.resize(760, 500)
        seen = []

        def inspect():
            dialog = app.activeModalWidget()
            if dialog is None:
                return
            try:
                tree = dialog.findChild(QTreeWidget)
                if tree:
                    item = tree.topLevelItem(0)
                    seen.append((item.text(0), item.text(1)))
            finally:
                dialog.accept()

        view.query.setText("map")
        QTimer.singleShot(0, inspect)
        view.search_results(root, "map", ops.search(root, "map"))
        app.processEvents()
        self.assertEqual(view.path, target.parent)
        self.assertEqual(view.selected(), target)
        view.display(1)
        self.assertEqual(view.selected(), target)
        QTimer.singleShot(0, inspect)
        view.show_zip(target, ops.zip_preview(target))
        self.assertEqual(seen, [("map.zip", "nested"), ("file.txt", "5")])
