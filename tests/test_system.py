import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oryon import system
from tools.bundle import enable_vm_storage


class SystemTests(unittest.TestCase):
    def test_review(self):
        plan = system.parse_plan(
            "Inst git [1] (2 Debian)\n1 upgraded, 0 newly installed, 0 to remove and 0 not upgraded."
        )
        self.assertEqual(plan[2], ["git"])
        self.assertNotIn("-y", system.UPGRADE)
        self.assertIn("--no-remove", system.UPGRADE)
        with self.assertRaises(RuntimeError):
            system.parse_plan("Remv git\n0 upgraded, 1 to remove")
        with self.assertRaises(RuntimeError):
            system.parse_plan("Connection failed")

    def test_browser(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Path, "home", return_value=Path(tmp)),
            patch.object(system.shutil, "which", return_value="falkon"),
            patch.object(system.subprocess, "Popen") as run,
        ):
            system.launch_browser()
            self.assertEqual(run.call_args.args[0][0], "falkon")
            self.assertTrue(run.call_args.args[0][1].startswith("file:///"))
            self.assertIn(
                "playit.gg",
                (Path(tmp) / ".local/share/oryon/browser/index.html").read_text(),
            )
            with self.assertRaises(ValueError):
                system.launch_browser("file:///etc/passwd")

    def test_hardware(self):
        with patch.object(
            system,
            "read",
            side_effect=[
                "lo:loopback:connected\nwlan0:wifi:connected",
                "127.0.0.1/8\n192.168.1.2/24",
            ],
        ):
            self.assertEqual(
                system.network(),
                (["wlan0    ·    wifi    ·    connected"], ["192.168.1.2"], True),
            )
        with patch.object(system, "read", return_value="Mono: Playback 79 [65%] [off]"):
            self.assertEqual(system.sound(), (65, True))

    def test_persistence_boot_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image"
            menu = b"label live-amd64\n\tmenu label ^Live\n\tappend boot=live components quiet splash\n"
            raw = (
                menu.ljust(2048, b"\0")
                + hashlib.sha256(menu).hexdigest().encode()
                + b"  ./isolinux/live.cfg"
            )
            path.write_bytes(raw)
            enable_vm_storage(path)
            data = path.read_bytes()
            self.assertEqual(len(data), len(raw))
            self.assertIn(b"components persistence", data)
            self.assertIn(hashlib.sha256(data[: len(menu)]).hexdigest().encode(), data)
            with self.assertRaises(ValueError):
                enable_vm_storage(path)
