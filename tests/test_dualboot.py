import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from oryon.dualboot import APPLE, ESP, LINUX, digest, empty, identity, install_app, plan


class DualBootTests(unittest.TestCase):
    def setUp(self):
        self.parts = []
        for i, (kind, label, fs) in enumerate(
            [
                (ESP, "EFI", "vfat"),
                (APPLE, None, None),
                (ESP, "ORYONBOOT", "vfat"),
                (LINUX, "ORYONROOT", "ext4"),
            ]
        ):
            self.parts.append(
                {
                    "name": f"sda{i + 1}",
                    "type": "part",
                    "start": 2048 * (i + 1),
                    "parttype": kind,
                    "label": label,
                    "fstype": fs,
                    "fsver": "FAT32" if fs == "vfat" else "1.0",
                    "ro": False,
                    "uuid": str(uuid4()),
                    "partuuid": str(uuid4()),
                    "size": 16 * 1024**3,
                    "mountpoints": [None],
                }
            )
        self.disk = {
            "type": "disk",
            "tran": "sata",
            "name": "sda",
            "rm": False,
            "ro": False,
            "pttype": "gpt",
            "children": self.parts,
        }

    def test_installed_root_only(self):
        from oryon.dualboot import installed_boot

        self.parts[3].update({"mountpoints": ["/"], "maj:min": "8:4"})
        uid = self.parts[3]["uuid"]
        args = ([self.disk], "root=UUID=" + uid)
        self.assertEqual(installed_boot(*args, "8:4"), (self.parts[2], uid))
        with self.assertRaises(ValueError):
            installed_boot(*args, "8:1")
        self.parts[0]["mountpoints"] = ["/boot"]
        with self.assertRaises(ValueError):
            installed_boot(*args, "8:4")

    def test_exact_pair(self):
        self.assertEqual(
            plan([self.disk])[1:], (self.parts[0], self.parts[2], self.parts[3])
        )
        before = identity(self.disk)
        self.parts[3]["partuuid"] = str(uuid4())
        self.assertNotEqual(before, identity(self.disk))

    def test_protected(self):
        for index, key, value in [
            (3, "parttype", APPLE),
            (3, "fstype", "apfs"),
            (1, "label", "ORYONROOT"),
            (3, "uuid", self.parts[2]["uuid"]),
            (2, "partuuid", self.parts[0]["partuuid"]),
            (2, "size", 1024),
            (0, "mountpoints", ["/efi"]),
            (2, "fsver", "FAT16"),
            (3, "ro", True),
            (0, "children", [{}]),
            (2, "start", 1),
        ]:
            with self.subTest(key=key, value=value):
                previous = self.parts[index].copy()
                self.parts[index][key] = value
                with self.assertRaises(ValueError):
                    plan([self.disk])
                self.parts[index] = previous

    def test_wrong_disk(self):
        for key, value in [
            ("rm", True),
            ("tran", "usb"),
            ("pttype", "dos"),
            ("ro", True),
        ]:
            with self.assertRaises(ValueError):
                plan([{**self.disk, key: value}])
        with self.assertRaises(ValueError):
            plan([self.disk, self.disk])

    def test_nonempty(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            (path / "lost+found").mkdir()
            empty(path, True)
            with self.assertRaises(ValueError):
                empty(path)
            (path / "lost+found" / "recovered").touch()
            with self.assertRaises(ValueError):
                empty(path, True)

    @unittest.skipIf(os.name == "nt", "POSIX mode bits")
    def test_desktop_readable_with_private_umask(self):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "test.pyz"
            dest = Path(folder) / "installed.pyz"
            src.write_bytes(b"package")
            old = os.umask(0o077)
            try:
                install_app(src, dest, digest(src))
                self.assertEqual(dest.stat().st_mode & 0o777, 0o644)
            finally:
                os.umask(old)
