import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from oryon.portable import candidates, copy_files


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.part = {
            "name": "sdb1",
            "type": "part",
            "fstype": "vfat",
            "label": "ORYONUSB",
            "size": 4_000_000_000,
            "uuid": "0123-ABCD",
            "mountpoints": [None],
            "ro": False,
        }
        self.part["maj:min"] = "8:17"
        self.disk = {
            "type": "disk",
            "tran": "usb",
            "ro": False,
            "model": "Demo",
            "mountpoints": [None],
            "children": [self.part],
        }

    def test_target(self):
        self.assertEqual(
            next(candidates([self.disk]))[0], "sdb1:8:17:0123-ABCD:4000000000"
        )

    def test_exclusions(self):
        for field, value in [("tran", "sata"), ("tran", "nvme"), ("ro", True)]:
            self.assertFalse(list(candidates([{**self.disk, field: value}])))
        for field, value in [
            ("mountpoints", ["/run/live/medium"]),
            ("label", "EFI"),
            ("size", 128),
            ("fstype", "ext4"),
            ("ro", True),
            ("name", "../sda1"),
            ("uuid", ""),
        ]:
            self.assertFalse(
                list(
                    candidates(
                        [{**self.disk, "children": [{**self.part, field: value}]}]
                    )
                )
            )

    def test_nonempty(self):
        with TemporaryDirectory() as target:
            path = Path(target)
            (path / ".keep").write_text("data")
            with self.assertRaises(ValueError):
                copy_files(path, path)
            self.assertEqual((path / ".keep").read_text(), "data")

    def test_no_escape(self):
        with TemporaryDirectory() as src, TemporaryDirectory() as dest:
            (Path(src) / "sha256sum.txt").write_text("abcd  ./live/../../outside")
            with self.assertRaises(ValueError):
                copy_files(Path(src), Path(dest))
            self.assertFalse(list(Path(dest).iterdir()))
