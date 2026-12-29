"""Optional engine compatibility and protocol checks without a user session."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from oryon import core, native, vault


class EngineProtocol(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core, "SERVERS", self.folder / "servers"))

    def test_normalize(self):
        states = native._states({"A": "active", "B_2": "failed", "Lab-C": "unmapped"})
        self.assertEqual(
            states, {"A": "Running", "B_2": "Failed", "Lab-C": "Unavailable"}
        )
        for value in (None, [], {"../x": "active"}, {"": "active"}, {"x": True}):
            with self.assertRaises(ValueError):
                native._states(value)
        self.assertEqual(native._console("line\n"), "line\n")
        for frame in (True, {}, "x" * 32769):
            with self.assertRaises(ValueError):
                native._console(frame)

    def test_batch_limits_to_selected_profiles(self):
        with patch.object(
            native, "states", return_value={"Dawn": "Running", "Other": "Failed"}
        ) as snapshot:
            self.assertEqual(
                core.states(["Dawn", "Night"]), {"Dawn": "Running", "Night": "Stopped"}
            )
            snapshot.assert_called_once_with()
            with self.assertRaises(ValueError):
                core.states(["../linked"])
            self.assertEqual(core.states([]), {})

    def test_fallback_never_confuses_missing_bus_with_stopped(self):
        with (
            patch.object(native, "executable", return_value=None),
            patch.object(core, "state", return_value="Unavailable"),
        ):
            self.assertEqual(core.states(["Night"]), {"Night": "Unavailable"})
            self.assertIsNone(native.watch(None, None))
            self.assertIsNone(native.watch_log(None, "Night", None))
        with (
            patch.object(native, "executable", return_value=Path("test-engine")),
            patch.object(
                native.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("states", 2),
            ),
        ):
            self.assertIsNone(native.states())

    def test_preflight_prefers_valid_estimate_only(self):
        with patch.object(native, "_query", return_value=2**62):
            with self.assertRaisesRegex(ValueError, "Not enough free space"):
                vault._preflight(self.folder / "missing", self.folder / "backups")
        with patch.object(native, "_query", return_value=123):
            with self.assertRaisesRegex(ValueError, "Missing or linked game folder"):
                vault._preflight(self.folder / "missing", self.folder / "backups")
