import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from oryon import dualboot, system, updates


class P4Tests(unittest.TestCase):
    def test_boot_menu(self):
        uid = str(uuid4())
        menu = dualboot.boot_menu(uid)
        self.assertEqual(menu.count("efi=noruntime"), 2)
        self.assertEqual(menu.count(f"root=UUID={uid} "), 4)
        self.assertNotIn("noruntime", menu.split("menuentry")[1])
        with self.assertRaises(ValueError):
            dualboot.boot_menu("wrong")

    def test_visible_networks(self):
        rows = [
            ":77:11:22:33:44:55:66:WPA2:Home:5G",
            "*:50:AA:BB:CC:DD:EE:FF::Cafe",
            ":88:11:22:33:44:55:GG:WPA2:Bad",
            ":90:11:22:33:44:55:AA:WPA2:",
        ]
        with patch.object(system, "output", return_value="\n".join(rows)):
            self.assertEqual(
                system.wifi_scan(),
                [
                    (True, 50, "Cafe", "Open", "AA:BB:CC:DD:EE:FF"),
                    (False, 77, "Home:5G", "WPA2", "11:22:33:44:55:66"),
                ],
            )

    def test_pending_release(self):
        data = {
            "tag_name": "v0.5.1",
            "assets": [{"name": n} for n in ("oryon.pyz", "oryon.pyz.sig")],
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(updates, "ROOT", Path(tmp)),
            patch.object(updates, "VERSION", "0.5.0"),
            patch.object(updates.net, "get", return_value=data),
        ):
            self.assertEqual(updates.release()[0], "0.5.1")
            for selected in ("0.5.1", "0.5.2", "0.10.0"):
                updates.atomic(Path(tmp) / "active", selected)
                self.assertIsNone(updates.release())
            data["prerelease"] = True
            data["tag_name"] = "v1.0.0"
            self.assertIsNone(updates.release())
