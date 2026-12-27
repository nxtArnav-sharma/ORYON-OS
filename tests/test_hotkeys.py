import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch
from xml.etree import ElementTree as ET

from oryon import hotkeys as h


class HardwareTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.config = self.home / ".config/labwc/rc.xml"

    @patch.object(h, "_run")
    def test_install_once(self, run):
        h._install(self.home)
        h._install(self.home)
        run.assert_called_once_with("labwc", "--reconfigure")
        keys = ET.parse(self.config).find("keyboard")
        self.assertIsNotNone(keys.find("default"))
        self.assertEqual({k.get("key") for k in keys.findall("keybind")}, h.KEYS.keys())
        for bind in keys.findall("keybind"):
            action = bind.find("action")
            self.assertEqual(action.get("name"), "Execute")
            self.assertEqual(action.get("command").split()[-1], h.KEYS[bind.get("key")])
        source = (self.home / ".config/oryon/media.py").read_text()
        compile(source, "media.py", "exec")

    def test_custom_keys_unchanged(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text("<labwc_config/>")
        with self.assertRaises(RuntimeError):
            h._install(self.home)
        self.assertEqual(self.config.read_text(), "<labwc_config/>")

    @patch.object(h, "_install")
    def test_non_oryon_session(self, install):
        with patch.dict(os.environ, {"LABWC_PID": "1"}, clear=True):
            h.activate()
        install.assert_not_called()

    @patch.object(h, "_run")
    def test_brightness(self, run):
        with patch.object(h, "BACKLIGHT", self.home):
            with self.assertRaises(RuntimeError):
                h.brightness(5)
            display = self.home / "intel_backlight"
            display.mkdir()
            (display / "max_brightness").write_text("1200")
            (display / "brightness").write_text("30")
            self.assertEqual(h.brightness(), 2)
            run.assert_not_called()
            self.assertEqual(h.brightness(-5), 5)
            self.assertEqual(
                run.call_args.args[-5:],
                ("SetBrightness", "ssu", "backlight", display.name, "60"),
            )
            (display / "brightness").write_text("1199")
            run.side_effect = [RuntimeError("Inactive seat"), "ok"]
            self.assertEqual(h.brightness(10), 100)
            run.assert_called_with(
                "brightnessctl", "-c", "backlight", "-d", display.name, "set", "1200"
            )

    @patch.object(h, "_run")
    def test_alsa(self, run):
        run.side_effect = ["pvolume pswitch [55%] [off]", "[60%] [on]"]
        self.assertEqual(h._handle("up"), "Volume   60%")
        run.assert_called_with("amixer", "set", "Master", "5%+", "unmute")
        run.side_effect = ["cswitch [on]", "[off]"]
        self.assertEqual(h._handle("mic"), "Microphone muted")
        run.assert_called_with("amixer", "set", "Capture", "toggle")
        run.side_effect = ["pvolume pswitch", "[80%] [off]"]
        self.assertEqual(h._handle("mute"), "Sound muted")
        run.side_effect = [RuntimeError("No master"), "pvolume pswitch [70%] [on]"]
        self.assertEqual(h.sound(), (70, False))
        run.assert_called_with("amixer", "get", "Speaker")

    @patch.object(h, "_run")
    def test_power(self, run):
        with self.assertRaises(ValueError):
            h.power("halt")
        run.assert_not_called()
        run.side_effect = [RuntimeError("Call to Reboot failed: Access denied"), ""]
        h.power("reboot")
        cmd = (
            "/usr/bin/systemctl",
            "--no-ask-password",
            "--check-inhibitors=yes",
            "reboot",
        )
        self.assertEqual(
            run.call_args_list,
            [call(*cmd, timeout=30), call("/usr/bin/lxqt-sudo", *cmd, timeout=120)],
        )
        run.reset_mock()
        run.side_effect = RuntimeError("Shutdown inhibited")
        with self.assertRaises(RuntimeError):
            h.power("poweroff")
        self.assertEqual(run.call_count, 1)
