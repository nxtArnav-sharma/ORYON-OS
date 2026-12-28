"""Exercise the compositor wire format without touching a desktop or running labwc."""

import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from oryon import hotkeys, windows


def event(target, opcode, data=b""):
    return struct.pack("=IHH", target, opcode, len(data) + 8) + data


def string(text):
    value = text.encode() + b"\0"
    return struct.pack("=I", len(value)) + value + bytes(-len(value) % 4)


def global_added(name, interface):
    return event(
        2, 0, struct.pack("=I", name) + string(interface) + struct.pack("=I", 3)
    )


class DockTests(unittest.TestCase):
    def setUp(self):
        self.desktop = Mock()
        self.desktop.tiles = {key: Mock() for key in ("terminal", "compass", "folder")}
        with patch.dict(os.environ, WAYLAND_DISPLAY=""):
            self.tracker = windows.Tracker(self.desktop)
        self.socket = Mock()
        self.tracker._socket = self.socket
        self.send(global_added(17, "wl_seat") + global_added(11, windows._MANAGER))
        self.socket.sendall.reset_mock()

    def send(self, data):
        self.socket.recv.return_value = data
        self.tracker._read()

    def started(self, handle, app, title="Window"):
        return (
            event(4, 0, struct.pack("=I", handle))
            + event(handle, 1, string(app))
            + event(handle, 0, string(title))
            + event(handle, 5)
        )

    def test_fragmented_open_restore_and_close(self):
        handle = 0xFF000000
        data = self.started(handle, "org.kde.falkon.desktop", "Local\n tabs")
        for part in (data[:3], data[3:-1]):
            self.send(part)
            self.assertEqual(self.tracker.items(), [])
        self.send(data[-1:])
        self.assertEqual(self.tracker.items(), [(handle, "compass", "Local tabs")])
        tile = self.desktop.tiles["compass"]
        tile.setProperty.assert_called_once_with("active", True)
        self.assertTrue(self.tracker.focus("compass"))
        self.socket.sendall.assert_called_once_with(
            event(handle, 3) + event(handle, 4, struct.pack("=I", 3))
        )
        self.send(event(handle, 6))
        self.assertFalse(self.tracker.activate(handle))
        tile.setProperty.assert_called_with("active", False)
        self.socket.sendall.assert_called_with(event(handle, 7))

    def test_multiple_instances_and_focus_order(self):
        first, second = 0xFF000000, 0xFF000001
        self.send(self.started(first, "foot") + self.started(second, "foot"))
        self.assertEqual(self.tracker.items()[0][0], second)
        self.send(event(first, 4, struct.pack("=II", 4, 2)) + event(first, 5))
        self.assertEqual(self.tracker.items()[0][0], first)
        self.send(event(first, 6))
        self.assertTrue(self.tracker.focus("terminal"))
        self.desktop.tiles["terminal"].setProperty.assert_called_once_with(
            "active", True
        )

    def test_ignore_title_matches_and_disconnect(self):
        self.send(self.started(0xFF000001, "other", "foot"))
        self.assertFalse(self.tracker.focus("terminal"))
        self.send(self.started(0xFF000002, "PCManFM-Qt"))
        self.assertTrue(self.tracker.focus("folder"))
        self.send(b"\0" * 8)
        self.assertFalse(self.tracker.focus("folder"))
        self.socket.close.assert_called_once()
        self.desktop.tiles["folder"].setProperty.assert_called_with("active", False)

    def test_activation_on_lost_connection(self):
        self.send(self.started(0xFF000000, "foot"))
        self.socket.sendall.side_effect = BrokenPipeError
        self.assertFalse(self.tracker.focus("terminal"))
        self.assertEqual(self.tracker.items(), [])


class InputTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.enterContext(patch.dict(os.environ, ORYON_SHELL="1", LABWC_PID="99"))
        self.run = self.enterContext(patch.object(hotkeys, "_run"))
        self.config = home / ".config/labwc/rc.xml"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(hotkeys._bindings(legacy=True))

    def test_p4_migration_and_user_choices(self):
        self.assertEqual(hotkeys.touchpad(), (False, True))
        hotkeys._install(Path.home())
        self.assertEqual(hotkeys.touchpad(natural=True), (True, True))
        self.assertEqual(hotkeys.touchpad(tap=False), (True, False))
        hotkeys._install(Path.home())
        self.assertEqual(hotkeys.touchpad(), (True, False))
        self.assertEqual(self.run.call_count, 3)
        root = ElementTree.parse(self.config)
        self.assertEqual(root.findtext("snapping/range"), "14")
        self.assertEqual(root.find("windowSwitcher").get("show"), "yes")
        self.assertIsNotNone(root.find("keyboard/default"))
        self.assertEqual(root.findtext("libinput/device/naturalScroll"), "yes")

    def test_no_overwrite_when_custom_and_rollback_on_failure(self):
        original = self.config.read_text()
        self.run.side_effect = RuntimeError("No compositor")
        with self.assertRaisesRegex(RuntimeError, "No compositor"):
            hotkeys.touchpad(tap=False)
        self.assertEqual(self.config.read_text(), original)
        changed = original + "<!-- custom -->"
        self.config.write_text(changed)
        with self.assertRaisesRegex(RuntimeError, "Custom"):
            hotkeys.touchpad(natural=True)
        self.assertEqual(self.config.read_text(), changed)
