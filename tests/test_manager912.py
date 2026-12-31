import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from oryon import core as c, options, players, lobby, rules, history, maintenance, vault


class Profile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.enterContext(
            patch.multiple(
                c,
                HOME=self.base,
                SERVERS=self.base / "servers",
                BACKUPS=self.base / "backups",
                state=lambda name: "Stopped",
            )
        )
        c.create("Dawn", "Vanilla", "1.21.1", 25565, 2048)
        self.root = c.path("Dawn")
        self.props = self.root / "game/server.properties"
        self.data = lobby.values("Dawn")

    def save(self, changes):
        options.save(
            "Dawn",
            options.read("Dawn"),
            changes,
            self.data,
            None,
            25565,
            "",
            "",
            "My World",
        )

    def test_messages(self):
        self.props.write_bytes(
            self.props.read_bytes() + b"custom=unchanged\nmotd=Old\n"
        )
        m = "§3Hello 😄\nWelcome!"
        self.save({"motd": m})
        raw = self.props.read_bytes()
        self.assertEqual(options.properties(raw)["motd"], m)
        self.assertEqual(raw.count(b"motd="), 1)
        self.assertIn(b"custom=unchanged", raw)
        self.assertEqual(
            lobby.rich("&a&lHi&r!")["extra"],
            [{"text": "Hi", "bold": True, "color": "#55ff55"}, {"text": "!"}],
        )
        self.assertEqual(c.config("Dawn")["display"], "My World")

    def test_failed_apply_restores_files(self):
        before = options.read("Dawn")
        cfg = c.config("Dawn")
        self.data["offline_text"] = "1\n2\n3"
        with self.assertRaises(ValueError):
            self.save({"motd": "changed"})
        self.assertEqual(options.read("Dawn"), before)
        self.assertEqual(cfg, c.config("Dawn"))

    def test_java_flags(self):
        for flag in (
            "-javaagent:a.jar",
            "@args",
            "-Xmx9G",
            "-Duser.dir=.",
            "-XX:+UseZGC\n-jar bad",
        ):
            with self.assertRaises(ValueError):
                options.flags(flag)
        self.assertEqual(options.flags("-XX:+UseZGC"), ["-XX:+UseZGC"])

    def test_reserved_lobby_port(self):
        self.data.update(enabled=True, port=25566)
        with patch.object(lobby, "launch"), patch.object(lobby, "stop"):
            lobby.apply("Dawn", self.data)
        self.assertEqual(lobby.target("Dawn"), "127.0.0.1:25566")
        with self.assertRaises(ValueError):
            c.create("Lake", "Paper", "1.21.4", 25566, 1024)
        with self.assertRaises(ValueError):
            vault.recover(None, "Lake", 25566)
        with self.assertRaises(ValueError):
            self.save({"online-mode": "false"})

    def test_unauthenticated_local_only(self):
        self.save({"online-mode": "false"})
        self.assertEqual(
            options.properties(self.props.read_bytes())["server-ip"], "127.0.0.1"
        )

    def test_wake_policy(self):
        with patch.object(c, "_start") as start:
            with self.assertRaises(ValueError):
                lobby.wake("Dawn")
            self.data.update(enabled=True, wake=True)
            with patch.object(lobby, "launch"), patch.object(lobby, "stop"):
                lobby.apply("Dawn", self.data)
            lobby.wake("Dawn")
            with patch.object(c, "state", return_value="Running"):
                lobby.wake("Dawn")
            start.assert_called_once_with("Dawn")

    def test_rules(self):
        self.assertIn("doDaylightCycle", rules.rule_list("1.21.1"))
        self.assertIn("minecraft:advance_time", rules.rule_list("1.21.11"))
        self.assertEqual(len(set(rules.rule_list("26.1"))), 58)
        self.assertEqual(
            rules.command("randomTickSpeed", "3"), "gamerule randomTickSpeed 3"
        )
        with self.assertRaises(ValueError):
            rules.command("test", "true\nstop")

    def test_queue_and_slots(self):
        level = self.root / "worlds" / "east" / "world" / "level.dat"
        level.parent.mkdir(parents=True)
        level.write_bytes(b"x")
        rules.manage("Dawn", "east", "west")
        self.assertTrue((self.root / "worlds/west/world/level.dat").exists())
        with self.assertRaises(ValueError):
            rules.manage("Dawn", "west", "../../bad")
        rules.queue("Dawn", "bonus")
        self.assertTrue((self.root / "bonus").exists())
        rules.queue("Dawn", "bonus")
        self.assertFalse((self.root / "bonus").exists())

    def test_players(self):
        uid = "128b6b39-edf6-4e36-b21c-ce73a77be727"
        ops = self.root / "game/ops.json"
        (self.root / "game/usercache.json").write_text(
            json.dumps([{"uuid": uid, "name": "Alex"}])
        )
        players.role("Dawn", uid, 2)
        self.assertIn("Operator 2", players.roster("Dawn")[uid]["tags"])
        players.role("Dawn", uid, 0)
        self.assertEqual(json.loads(ops.read_bytes()), [])
        with self.assertRaises(ValueError):
            players.role("Dawn", uid, 5)

    def test_custom_and_incremental(self):
        data = self.root / "game/mods/test.jar"
        data.parent.mkdir()
        data.write_bytes(b"one")
        first = history.capture("Dawn", "Incremental")
        second = history.capture("Dawn", "Incremental")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(len(list((first.parent / "objects").iterdir())), 3)
        data.write_bytes(b"two")
        third = history.capture("Dawn", "Custom", "mods")
        for i, revision in enumerate([first, third]):
            output = history.export("Dawn", revision)
            self.assertEqual(vault.verify(output), 3)
            with zipfile.ZipFile(output) as z:
                self.assertEqual(z.read("game/mods/test.jar"), [b"one", b"two"][i])
        config = history.capture("Dawn", "Configuration")
        self.assertEqual(vault.verify(history.export("Dawn", config)), 2)

    def test_broken_reinstall(self):
        jar = self.root / "game/server.jar"
        jar.write_bytes(b"previous")
        with patch.object(maintenance.network, "install_into"):
            with self.assertRaises(ValueError):
                maintenance.replace("Dawn", "Paper", "1.21.4")
        self.assertEqual(jar.read_bytes(), b"previous")
        self.assertEqual(c.config("Dawn")["software"], "Vanilla")

    def test_custom_jar(self):
        file = self.base / "test.jar"
        with zipfile.ZipFile(file, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", "")
        before = self.props.read_bytes()
        snap = maintenance.replace("Dawn", "Paper", "1.21.4", file)
        self.assertTrue(vault.verify(snap))
        self.assertEqual(self.props.read_bytes(), before)
        self.assertEqual(c.config("Dawn")["version"], "1.21.4")
        self.assertTrue(c.launcher("Dawn"))

    def test_bounded_logs(self):
        path = self.root / "old.log.gz"
        path.write_bytes(gzip.compress(b"line\n" * 4050))
        self.assertEqual(len(maintenance.log_text(path)), 4000)

    def test_delete_and_recover(self):
        from oryon import server_actions

        old = c.BACKUPS / "Dawn" / "existing.zip"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"keep")
        (self.root / "game/world").mkdir()
        (self.root / "game/world/level.dat").write_bytes(b"test")
        backup = server_actions.delete("Dawn", "Dawn")
        self.assertNotIn("Dawn", c.names())
        self.assertEqual(old.read_bytes(), b"keep")
        self.assertEqual(vault.verify(backup), 3)
        vault.recover(backup, "Dawn", 25565)
        self.assertEqual((self.root / "game/world/level.dat").read_bytes(), b"test")

    def test_delete_guards(self):
        from oryon import server_actions

        with self.assertRaises(ValueError):
            server_actions.delete("Dawn", "dawn")
        with (
            patch.object(c, "state", return_value="Running"),
            self.assertRaises(ValueError),
        ):
            server_actions.delete("Dawn", "Dawn")
        with (
            patch.object(vault, "verify", side_effect=ValueError("broken")),
            self.assertRaises(ValueError),
        ):
            server_actions.delete("Dawn", "Dawn")
        self.assertTrue(self.props.exists())

    def test_delete_disables_services(self):
        from oryon import server_actions, host

        self.data.update(enabled=True)
        with patch.object(lobby, "launch"), patch.object(lobby, "stop"):
            lobby.apply("Dawn", self.data)
        with (
            patch.object(host, "tasks", return_value=dict(login=True, hour=8, keep=4)),
            patch.object(host, "schedule") as schedule,
            patch.object(lobby, "stop") as stop,
        ):
            server_actions.delete("Dawn", "Dawn")
            schedule.assert_called_once_with("Dawn", -1, 4, False)
            stop.assert_called_once_with("Dawn")
