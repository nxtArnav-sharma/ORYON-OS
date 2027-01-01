import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from oryon import core, hosting, lobby, options, server_actions


class PowerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(
            patch.multiple(
                core, SERVERS=Path(folder.name) / "servers", state=lambda n: "Stopped"
            )
        )
        self.launch = self.enterContext(patch.object(lobby, "launch"))
        self.enterContext(patch.object(lobby, "stop"))
        core.create("River", "Vanilla", "1.21.1", 25565, 1024)
        self.root = core.path("River")
        self.log = self.root / "console.log"
        self.allow = self.root / "game/whitelist.json"
        self.cfg = lobby.values("River")

    def save(self, changes):
        options.save(
            "River",
            options.read("River"),
            changes,
            self.cfg,
            None,
            25565,
            "",
            "",
            "River",
        )

    def test_private_lobby_requires_opt_in_and_exact_whitelist(self):
        self.cfg.update(enabled=True, private=True, wake=True)
        offline = {"online-mode": "false", "white-list": "true"}
        before = options.read("River")
        with self.assertRaises(ValueError):
            self.save(offline)
        self.assertEqual(options.read("River"), before)
        self.allow.write_text(json.dumps([{"name": "Pine"}]))
        self.cfg["names"] = ["pine"]
        with self.assertRaises(ValueError):
            self.save(offline)
        self.cfg["names"] = []
        self.save(offline)
        self.assertEqual(
            options.properties(options.read("River"))["server-ip"], "127.0.0.1"
        )
        self.assertEqual(lobby.values("River")["private_names"], ["Pine"])
        with patch.object(core, "_start") as start:
            lobby.wake("River")
            self.allow.write_text("[]")
            with self.assertRaises(ValueError):
                lobby.wake("River")
            start.assert_called_once_with("River")

    def test_independent_timer_and_explicit_disable(self):
        self.cfg.update(idle=15, standalone_idle=True)
        self.save({})
        self.launch.assert_called_once()
        self.assertFalse(lobby.values("River")["enabled"])
        self.assertEqual(lobby.target("River"), "127.0.0.1:25565")
        self.cfg.update(idle=0, standalone_idle=False)
        self.save({})
        self.assertFalse(lobby.needed(lobby.values("River")))
        self.launch.assert_called_once()
        self.assertFalse(lobby.needed({"enabled": False, "idle": 15}))

    def test_idle_requires_status(self):
        self.cfg.update(standalone_idle=True, idle=15)
        with self.assertRaises(ValueError):
            self.save({"enable-status": "false"})
        self.launch.assert_not_called()

    def test_nonempty_unknown_and_joining_never_stop(self):
        self.cfg.update(standalone_idle=True, idle=15)
        self.save({})
        self.log.write_bytes(b"")
        for count, extra in [(1, ""), (None, ""), (0, "Pine joined the game"), (0, "")]:

            def respond(n, command):
                self.assertEqual(command, "list")
                with self.log.open("a") as f:
                    f.write(
                        "[Server thread/INFO]: There are 0 of a max of 20 players online\n"
                        + extra
                        + "\n"
                    )

            with (
                patch.object(core, "state", return_value="Running"),
                patch.object(core, "command", side_effect=respond),
                patch.object(lobby.time, "sleep"),
                patch.object(hosting, "players", return_value=count),
                patch.object(core, "stop_wait") as stop,
            ):
                lobby.hibernate("River")
                self.assertEqual(stop.called, count == 0 and not extra)

    def test_startup_ignores_prior_ready_and_clears_transitions(self):
        self.log.write_bytes(b"Done (last run)\n")
        now = time.monotonic()
        pending = {"River": ("Starting", now, self.log.stat().st_size)}

        def phase(s):
            return server_actions.phase("River", s, pending)

        self.assertEqual(phase("Running"), "Starting")
        with self.log.open("ab") as f:
            f.write(b"[Server thread/INFO]: Done (1s)! For help\n")
        self.assertEqual(phase("Running"), "Running")
        self.assertEqual(pending["River"][0], "Running")
        pending["River"] = ("Stopping", now, 0)
        self.assertEqual(phase("Running"), "Stopping")
        self.assertEqual(phase("Stopped"), "Stopped")
        self.assertFalse(pending)
        pending["River"] = ("Starting", now, 0)
        self.assertEqual(phase("Failed"), "Failed")
        self.assertFalse(pending)
