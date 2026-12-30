"""Offline server plans. Set ORYON_TEST_ENGINE to test an isolated compiled engine too."""

import io
import json
import os
import socket
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from oryon import content, core, curseforge, hosting, native, network, playit


class ServerPlans(unittest.TestCase):
    engine = None

    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(core, "SERVERS", Path(root) / "servers"))
        self.enterContext(patch.object(core, "state", return_value="Stopped"))
        self.enterContext(patch.object(native, "executable", return_value=self.engine))
        request = native.request

        def checked(area, action, payload, **kwargs):
            result = request(area, action, payload, **kwargs)
            if self.engine and area == "server":
                self.assertIsNotNone(result, f"No native response to {action}")
            return result

        self.requests = self.enterContext(
            patch.object(native, "request", side_effect=checked)
        )
        core.create("Hill", "Fabric", "1.21.4", 25565, 2048)

    def test_profile_and_options(self):
        with self.assertRaisesRegex(ValueError, "assigned"):
            core.create("Two", "Paper", "1.21.4", 25565, 1024)
        self.assertFalse(core.path("Two").exists())
        self.assertEqual(core.config("Hill")["ram"], 2048)
        props = core.path("Hill") / "game/server.properties"
        with props.open("a") as handle:
            handle.write("rcon.password=private-text\nmax-players=5\n")
        core.save_options("Hill", {"max-players": "20", "gamemode": "creative"})
        updated = props.read_text()
        self.assertIn("rcon.password=private-text", updated)
        self.assertNotIn("private-text", str(self.requests.call_args_list))
        self.assertEqual(updated.count("max-players="), 1)
        self.assertEqual(
            core.options("Hill"), {"max-players": "20", "gamemode": "creative"}
        )
        for changes in (
            {"pvp": "wrong"},
            {"max-players": "0"},
            {"server-ip": "example"},
        ):
            with self.assertRaises(ValueError):
                core.save_options("Hill", changes)
        self.assertEqual(updated, props.read_text())

    def test_moderation_and_playit(self):
        with patch.object(core, "command") as command:
            core.moderate("Hill", "whitelist add", "User_42")
            command.assert_called_once_with("Hill", "whitelist add User_42")
            for action, player in [
                ("stop", "User_42"),
                ("op", "a\nstop"),
                ("kick", "a" * 17),
            ]:
                with self.assertRaises(ValueError):
                    core.moderate("Hill", action, player)
            self.assertEqual(command.call_count, 1)
        self.assertEqual(playit._arguments("start"), ["start", "oryon-playit.service"])
        self.assertEqual(playit._arguments("daemon-reload"), ["daemon-reload"])
        with self.assertRaises(ValueError):
            playit._arguments("restart-other")

    def test_installers(self):
        """Drive the real install dispatcher, substituting all remote I/O and Java."""
        v = "1.21.4"
        file = {
            "url": "https://example.org/server.jar",
            "checksums": {"sha256": "a" * 64},
        }
        paper = [{"id": 1, "channel": "STABLE", "downloads": {"server:default": file}}]
        official = {"downloads": {"server": {"url": file["url"], "sha1": "2" * 40}}}
        loaders = [{"loader": {"version": "0.15.1", "stable": True}}]
        installers = [{"version": "1.0", "stable": True}]
        manifests = {
            "Vanilla": [
                {
                    "versions": [
                        {
                            "id": v,
                            "type": "release",
                            "url": "https://example.org/version",
                        }
                    ]
                },
                official,
            ],
            "Snapshots": [
                {
                    "versions": [
                        {
                            "id": v,
                            "type": "snapshot",
                            "url": "https://example.org/version",
                        }
                    ]
                },
                official,
            ],
            "Paper": [paper],
            "Folia": [paper],
            "Fabric": [loaders, installers],
            "Forge": [{"promos": {v + "-recommended": "55.1.1"}}],
            "NeoForge": [{"versions": ["21.4.1", "21.4.33", "21.4.34-beta"]}],
            "Purpur": [{"build": 123, "md5": "b" * 32}],
            "Quilt": [
                [{"url": "https://example.org/quilt", "hashes": {"sha256": "b" * 64}}]
            ],
            "Spigot": [],
            "CraftBukkit": [],
        }
        self.assertEqual(set(manifests), set(core.TYPES))
        run = subprocess.run

        def emulate(args, **kwargs):
            if args[0] != "java":
                return run(args, **kwargs)
            work = kwargs["cwd"]
            if "--installServer" in args:
                prefix = (
                    "neoforged/neoforge"
                    if kind == "NeoForge"
                    else "minecraftforge/forge"
                )
                dest = work / "libraries/net" / prefix / "1.21.4/unix_args.txt"
            elif "--compile" in args:
                self.assertEqual(args[-2], kind.upper())
                dest = work / f"{kind.lower()}-{v}.jar"
            else:
                self.assertEqual(
                    args[3:], ["install", "server", v, "--download-server"]
                )
                dest = work / "server/quilt-server-launch.jar"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.touch()
            return subprocess.CompletedProcess(args, 0)

        for i, (kind, responses) in enumerate(manifests.items()):
            with (
                self.subTest(kind=kind),
                patch.object(network, "get", side_effect=responses),
                patch.object(network, "fetch", return_value=io.BytesIO(b"a" * 64)),
                patch.object(
                    network, "download", side_effect=lambda url, path, *_: path.touch()
                ) as download,
                patch.object(network.shutil, "which", return_value="/bin/git"),
                patch.object(
                    network.shutil,
                    "disk_usage",
                    return_value=network.shutil._ntuple_diskusage(2**33, 0, 2**33),
                ),
                patch.object(subprocess, "run", side_effect=emulate),
            ):
                core.create(kind, kind, v, 26000 + i, 1024)
                network.install(kind)
                self.assertTrue(core.launcher(kind))
                self.assertEqual(download.call_count, 1)
                if kind == "NeoForge":
                    self.assertIn("21.4.33", download.call_args.args[0])
                if kind == "Fabric":
                    self.assertIn("/0.15.1/1.0/", download.call_args.args[0])
        paper[0]["channel"] = "ALPHA"
        with patch.object(network, "get", return_value=paper):
            with self.assertRaisesRegex(ValueError, "stable"):
                network.resolve("Folia", v)
            self.assertEqual(network.resolve("Folia", v, True)[0], file["url"])

    def test_modrinth(self):
        dep = {"dependency_type": "required", "project_id": "lib", "version_id": "v1"}
        item = {
            "id": "v1",
            "project_id": "main",
            "version_type": "release",
            "game_versions": ["1.21.4"],
            "loaders": ["fabric"],
            "files": [{"primary": False}, {"primary": True, "url": "private-url"}],
            "dependencies": [dep],
        }
        rows = [dict(item, loaders=["forge"]), item]
        _, file, required, _ = content._select(rows, "main", None, "1.21.4", "fabric")
        self.assertTrue(file["primary"])
        self.assertEqual(list(required[0]), ["lib", "v1"])
        self.assertNotIn("private-url", str(self.requests.call_args_list))
        with self.assertRaises(ValueError):
            content._select(rows, "main", "wrong", "1.21.4", "fabric")

    def test_curseforge(self):
        base = {
            "gameId": 432,
            "classId": 6,
            "allowModDistribution": True,
            "name": "demo",
        }
        row = {
            "id": 1,
            "isAvailable": True,
            "releaseType": 1,
            "gameVersions": ["1.21.4"],
            "displayName": "Release",
            "fileName": "demo.jar",
            "downloadUrl": "https://example.forgecdn.net/file",
            "dependencies": [{"relationType": 5, "modId": 12}],
            "hashes": [{"algo": 1, "value": "a" * 40}],
        }
        with (
            patch.object(curseforge, "request", side_effect=[base, [row]]),
            self.assertRaisesRegex(ValueError, "Incompatible"),
        ):
            curseforge.plan("Hill", "cf-1", {"cf-12": {}})
        row["dependencies"] = [{"relationType": 3, "modId": 2}]
        _, _, required, _ = curseforge._select([row], "1.21.4", "Demo")
        self.assertEqual(required, ["cf-2"])
        self.assertNotIn("forgecdn.net", str(self.requests.call_args_list))
        with (
            patch.object(
                curseforge,
                "request",
                return_value=dict(base, allowModDistribution=False),
            ),
            self.assertRaisesRegex(ValueError, "Distribution"),
        ):
            curseforge.plan("Hill", "cf-1", {})

    def test_player_count_loopback(self):
        with socket.socket() as server, ThreadPoolExecutor(max_workers=1) as pool:
            server.settimeout(4)
            server.bind(("127.0.0.1", 0))
            server.listen()
            port = server.getsockname()[1]

            def reply():
                connection, _ = server.accept()
                with connection:
                    connection.settimeout(2)
                    with connection.makefile("rb") as stream:
                        request = stream.read(22)
                    data = json.dumps(
                        {
                            "players": {
                                "online": 12,
                                "sample": [{"name": "private-name"}],
                            }
                        }
                    ).encode()
                    connection.sendall(bytes([len(data) + 2, 0, len(data)]) + data)
                return request

            result = pool.submit(reply)
            self.assertEqual(list(hosting._counts([22, port, 65536])), [None, 12, None])
            self.assertEqual(
                result.result(),
                b"\x13\0\xff\xff\xff\xff\x0f\x09localhost"
                + port.to_bytes(2, "big")
                + b"\1\1\0",
            )
            self.assertNotIn("private-name", str(self.requests.call_args_list))


@unittest.skipUnless(
    os.getenv("ORYON_TEST_ENGINE"), "Set ORYON_TEST_ENGINE to a built engine"
)
class NativeServerPlans(ServerPlans):
    engine = os.getenv("ORYON_TEST_ENGINE")


class HostingPreview(unittest.TestCase):
    def test_memory_required(self):
        import importlib.util

        if not importlib.util.find_spec("PySide6"):
            self.skipTest("PySide6 unavailable")
        from PySide6.QtWidgets import (
            QApplication,
            QProgressBar,
            QSpinBox,
            QVBoxLayout,
            QWidget,
        )

        from oryon import host
        from oryon.manager_tools import ManagerTools

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        self.enterContext(
            patch.object(
                core, "config", return_value={"version": "1.21.4", "ram": 2048}
            )
        )
        self.enterContext(patch.object(host, "runtimes", return_value={}))
        self.enterContext(
            patch.object(
                host, "tasks", return_value={"hour": -1, "keep": 10, "login": False}
            )
        )
        self.enterContext(patch.object(host, "available_mb", return_value=4096))
        widget = QWidget()
        ManagerTools().hosting(QVBoxLayout(widget), "Example")
        gauge = widget.findChild(QProgressBar)
        self.assertEqual(gauge.value(), 2816)
        spin = next(s for s in widget.findChildren(QSpinBox) if s.maximum() == 65536)
        spin.setValue(4096)
        self.assertEqual(gauge.value(), 4096)
        self.assertIn("Short by 768 MiB", gauge.accessibleDescription())
        widget.deleteLater()
        app.processEvents()
