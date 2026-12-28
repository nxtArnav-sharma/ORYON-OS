import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oryon import core, events, updates
from oryon.__main__ import main


class NotificationTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core, "SERVERS", folder / "servers"))
        self.enterContext(patch.object(updates, "SETTINGS", folder / "settings"))

    def test_quiet_and_urgent(self):
        updates.flag("quiet", True)
        events.post("backup", "Sun")
        self.assertFalse(events.unread())
        events.post("disk")
        self.assertTrue(events.unread())
        updates.atomic(updates.SETTINGS / "activity-seen", "1")
        self.assertFalse(events.unread())

    def test_group_limit_and_concurrent_clear(self):
        for i in range(50):
            events.post("crash", str(i))
        snapshot = events.read()
        self.assertEqual(len(snapshot), 40)
        events.post("crash", "49")
        events.clear(snapshot)
        self.assertEqual(len(events.read()), 1)
        self.assertEqual(events.read()[0][3], 2)

    def test_faults_contained(self):
        events.history().write_text("[] invalid")
        self.assertEqual(events.read(), [])
        events.post("console", "secret")
        self.assertEqual(events.read(), [])
        with patch.object(updates, "atomic", side_effect=OSError):
            self.assertEqual(events.record("backup")(lambda n: 42)("Alpha"), 42)
        with self.assertRaises(RuntimeError):
            events.record("backup")(lambda n: self.fail_backup())("Alpha")
        self.assertNotIn("private", events.history().read_text())
        self.assertEqual(events.read()[0][0], "backup-error")

    def fail_backup(self):
        raise RuntimeError("private")

    def test_server_exits(self):
        with (
            patch.object(sys, "argv", ["oryon", "server-exit", "Alpha"]),
            patch.object(core, "names", return_value=["Alpha"]),
        ):
            with patch.dict(os.environ, SERVICE_RESULT="success"):
                main()
                self.assertEqual(events.read(), [])
            with patch.dict(os.environ, SERVICE_RESULT="exit-code"):
                main()
                self.assertEqual(events.read()[0][:2], ["crash", "Alpha"])
