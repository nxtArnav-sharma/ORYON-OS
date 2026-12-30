"""Files safety and native navigation checks. No hardware, user Trash or real mounts."""

import importlib.util
import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oryon import files_ops as ops


class FilesOpsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "world.zip"

    def zip(self, name="world/test.txt", data="hello"):
        with zipfile.ZipFile(self.src, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(name, data)

    def test_extract_and_collision(self):
        self.zip()
        target = ops.extract(self.src)
        self.assertEqual((target / "world/test.txt").read_text(), "hello")
        self.zip(data="new")
        with self.assertRaises(ValueError):
            ops.extract(self.src)
        self.assertEqual((target / "world/test.txt").read_text(), "hello")

    def test_unsafe_names_and_symlink(self):
        link = zipfile.ZipInfo("linked")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for path in ("../file", "a/../../b", "C:/bad", "/rootfile", link):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.zip(path)
                ops.extract(self.src)
        # ZipFile on Windows normalizes backslashes during archive creation.
        with (
            patch.object(ops.worlds, "entries", return_value=[("x\\file", 0, None)]),
            self.assertRaises(ValueError),
        ):
            ops.extract(self.src)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_bomb_and_partial_cleanup(self):
        self.zip(data=b"\0" * (1024**2))
        with self.assertRaises(ValueError):
            ops.extract(self.src)
        with zipfile.ZipFile(self.src, "w") as z:
            z.writestr("ok", "yes")
            z.writestr("../bad", "no")
        with self.assertRaises(ValueError):
            ops.extract(self.src)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_tar(self):
        archive = self.root / "save.tar.gz"
        with tarfile.open(archive, "w:gz") as z:
            item = tarfile.TarInfo("save.txt")
            item.size = 4
            z.addfile(item, io.BytesIO(b"data"))
        self.assertEqual((ops.extract(archive) / "save.txt").read_bytes(), b"data")

    def test_copy_reject_nested_and_overwrite(self):
        src = self.root / "one"
        src.mkdir()
        folder = self.root / "two"
        folder.mkdir()
        (src / "a").write_text("one")
        with self.assertRaises(ValueError):
            ops.copy(src, src)
        target = ops.copy(src, folder)
        with self.assertRaises(ValueError):
            ops.copy(src, folder)
        with self.assertRaises(OSError):
            ops.unique_move(src, target)
        self.assertEqual((target / "a").read_text(), "one")

    def test_trash_restore(self):
        if os.name == "nt":
            self.skipTest("Linux GIO paths")
        uri = "trash:///my%20world"
        path = self.root / "my world"
        with patch.object(ops.system, "output", return_value=f"{uri}\t{path}") as run:
            self.assertEqual(ops.trash_items(), {uri: path})
            ops.restore(uri, path)
            run.assert_called_with("gio", "trash", "--restore", uri, timeout=30)
            path.touch()
            with self.assertRaises(ValueError):
                ops.restore(uri, path)
            with self.assertRaises(ValueError):
                ops.restore("trash:///bad", path)
            ops.trash(path)
            run.assert_called_with("gio", "trash", str(path), timeout=30)

    def test_usb_ignores_non_usb_and_system_mounts(self):
        base = {"type": "part", "fstype": "ext4", "mountpoints": [None], "uuid": "u"}
        rows = [
            {**base, "name": "/dev/sda", "type": "disk", "tran": "sata"},
            {
                "type": "disk",
                "name": "/dev/sdb",
                "tran": "usb",
                "children": [
                    {**base, "name": "/dev/sdb1", "mountpoints": ["/run/live/medium"]},
                    {**base, "name": "/dev/sdb2"},
                ],
            },
        ]
        with patch.object(
            ops.system, "output", return_value=json.dumps({"blockdevices": rows})
        ) as run:
            (volume,) = ops.devices()
            self.assertEqual(volume.device, "/dev/sdb2")
            with self.assertRaises(ValueError):
                ops.eject(volume)
            current = run.return_value
            rows[1]["children"][1]["mountpoints"] = ["/media/user/MyDrive"]
            run.side_effect = [current, "", json.dumps({"blockdevices": rows})]
            self.assertEqual(ops.toggle_volume(volume)[0].mount, "/media/user/MyDrive")
            run.side_effect = None
            run.assert_any_call(
                "udisksctl",
                "mount",
                "--options",
                "nosuid,nodev,noexec",
                "--block-device",
                "/dev/sdb2",
                "--no-user-interaction",
                timeout=45,
            )
            run.return_value = json.dumps({"blockdevices": []})
            with self.assertRaises(ValueError):
                ops.toggle_volume(volume)
            rows[1]["children"][1]["mountpoints"] = [None]
            rows[1]["children"].pop(0)
            run.return_value = json.dumps({"blockdevices": rows})
            (ready,) = ops.devices()
            ops.eject(ready)
            run.assert_any_call(
                "udisksctl", "power-off", "--block-device", "/dev/sdb", timeout=45
            )


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires Qt")
class FileWindowTests(unittest.TestCase):
    def test_tabs_favorites_and_grid(self):
        from PySide6.QtWidgets import QApplication, QWidget

        from oryon import files

        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        app = QApplication.instance() or QApplication([])
        desktop = QWidget()
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(files.updates, "SETTINGS", root))
        view = files.open_files(desktop, root)
        try:
            self.assertIs(files.open_files(desktop), view)
            view.new_tab()
            view.go(root.parent)
            view.travel(False)
            self.assertEqual(view.path, root)
            view.travel(True)
            self.assertEqual(view.path, root.parent)
            view.tabs.setCurrentIndex(0)
            self.assertEqual(view.path, root)
            self.assertEqual(view.tabs.count(), 2)
            view.favorite()
            self.assertEqual(files.favorites(), [root])
            view.favorite()
            self.assertEqual(files.favorites(), [])
            view.display(1)
            self.assertTrue(view.details.isVisible())
            view.close_tab(1)
            self.assertEqual(view.tabs.count(), 1)
        finally:
            view.close()
            app.processEvents()
            desktop.close()
        self.assertIsNone(desktop.files_window)
