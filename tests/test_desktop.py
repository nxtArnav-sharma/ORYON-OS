import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oryon import VERSION, content, core, network, playit, updates
from tools.bundle import package


class DesktopTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        for obj, prop, val in [
            (core, "SERVERS", self.base / "servers"),
            (updates, "ROOT", self.base / "updates"),
            (updates, "SETTINGS", self.base / "settings"),
            (updates, "PUBLIC", self.base / "release.pub"),
        ]:
            self.enterContext(patch.object(obj, prop, val))
        self.enterContext(patch.object(core, "state", return_value="Stopped"))
        core.create("Sky", "Fabric", "1.21.4", 25565, 2048)

    def test_required_dependencies(self):
        def metadata(url):
            pid = url.split("/project/")[1].split("/")[0]
            if "/version?" not in url:
                return {"title": pid, "server_side": "required"}
            return [
                {
                    "project_id": pid,
                    "id": "v" + pid,
                    "version_number": "1.2",
                    "version_type": "release",
                    "game_versions": ["1.21.4"],
                    "loaders": ["fabric"],
                    "files": [
                        {
                            "filename": pid + ".jar",
                            "url": "https://cdn.modrinth.com/" + pid,
                            "primary": True,
                            "hashes": {"sha512": "f" * 128},
                        }
                    ],
                    "dependencies": [
                        {
                            "project_id": "lib",
                            "dependency_type": "required",
                            "version_id": None,
                        }
                    ],
                }
            ]

        with patch.object(network, "get", side_effect=metadata):
            plan = content.plan("Sky", "main")
        self.assertEqual(set(plan), {"main", "lib"})
        self.assertEqual(plan["main"]["requires"], ["lib"])

        def download(url, path, *args):
            if url.endswith("lib"):
                raise ValueError("corrupt dependency")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("ok", "ok")

        with (
            patch.object(network, "download", side_effect=download),
            self.assertRaises(ValueError),
        ):
            content.apply("Sky", plan)
        self.assertFalse((core.path("Sky") / "game/mods/main.jar").exists())
        self.assertEqual(content.installed("Sky"), {})

    def test_remove_checks_dependents_and_local_edits(self):
        import json
        import hashlib

        root = core.path("Sky")
        jar = root / "game/mods/lib.jar"
        jar.parent.mkdir()
        jar.write_bytes(b"edited")
        record = {
            "name": "Library",
            "folder": "mods",
            "file": {
                "filename": "lib.jar",
                "hashes": {"sha512": hashlib.sha512(b"original").hexdigest()},
            },
        }
        db = root / "modrinth.json"
        db.write_text(
            json.dumps({"lib": record, "main": {"name": "Main", "requires": ["lib"]}})
        )
        with self.assertRaisesRegex(ValueError, "Required by Main"):
            content.remove("Sky", "lib")
        db.write_text(json.dumps({"lib": record}))
        with self.assertRaisesRegex(ValueError, "modified"):
            content.remove("Sky", "lib")
        jar.write_bytes(b"original")
        content.remove("Sky", "lib")
        self.assertFalse(jar.exists())
        self.assertFalse(content.installed("Sky"))

    def test_unsupported_mod(self):
        with (
            patch.object(network, "get", return_value=[]),
            self.assertRaises(ValueError),
        ):
            content.plan("Sky", "unsupported")

    def test_playit_controls(self):
        with patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "active\n", ""),
        ) as run:
            self.assertEqual(playit.ctl("is-active"), "active")
            self.assertEqual(
                run.call_args.args[0],
                ["systemctl", "--user", "is-active", "oryon-playit.service"],
            )
            with self.assertRaises(ValueError):
                playit.ctl("invalid")

    def test_unsigned_release(self):
        with patch.object(
            network, "get", return_value={"tag_name": "v1.0.0", "assets": []}
        ):
            self.assertIsNone(updates.release())

    def test_buildtools_checks_staging_space_before_download(self):
        core.create("LowSpace", "Spigot", "1.21.4", 26200, 2048)
        with (
            patch.object(shutil, "which", return_value="/usr/bin/tool"),
            patch.object(
                shutil,
                "disk_usage",
                return_value=shutil._ntuple_diskusage(2**31, 0, 2**31),
            ),
            patch.object(network, "download") as download,
            self.assertRaisesRegex(ValueError, "3 GiB"),
        ):
            network.install("LowSpace")
        download.assert_not_called()

    def test_installers(self):
        def build(args, **opts):
            cwd = opts["cwd"]
            if "--download-server" in args:
                (cwd / "server").mkdir()
                (cwd / "server/quilt-server-launch.jar").touch()
                (cwd / "server/server.jar").touch()
            else:
                artifact = args[args.index("--compile") + 1].lower()
                (cwd / (artifact + "-1.21.4.jar")).touch()
            return subprocess.CompletedProcess(args, 0)

        with (
            patch.object(network, "download"),
            patch.object(
                network,
                "get",
                return_value=[{"url": "https://test", "hashes": {"sha256": "test"}}],
            ),
            patch.object(shutil, "which", return_value="/usr/bin/java"),
            patch.object(subprocess, "run", side_effect=build),
            patch.object(
                shutil,
                "disk_usage",
                return_value=shutil._ntuple_diskusage(8 * 1024**3, 0, 8 * 1024**3),
            ),
        ):
            for i, kind in enumerate(["Quilt", "Spigot", "CraftBukkit"]):
                core.create(kind, kind, "1.21.4", 26000 + i, 2048)
                network.install(kind)
                self.assertEqual(
                    core.launcher(kind),
                    [
                        "-jar",
                        "quilt-server-launch.jar" if kind == "Quilt" else "server.jar",
                    ],
                )

    @unittest.skipUnless(
        sys.platform == "linux" and shutil.which("openssl"),
        "Linux signing and Qt smoke",
    )
    def test_signed_activation(self):
        updates.ROOT.mkdir()
        stage = self.base / "stage"
        stage.mkdir()
        binary = stage / "oryon.pyz"
        binary.write_bytes(package())
        key = self.base / "key"
        for args in [
            ["genpkey", "-algorithm", "ed25519", "-out", key],
            ["pkey", "-in", key, "-pubout", "-out", updates.PUBLIC],
            [
                "pkeyutl",
                "-sign",
                "-rawin",
                "-inkey",
                key,
                "-in",
                binary,
                "-out",
                str(binary) + ".sig",
            ],
        ]:
            subprocess.run(["openssl", *args], check=True)
        self.assertEqual(updates.activate(stage, VERSION), VERSION)
        (updates.ROOT / VERSION / "oryon.pyz").write_bytes(b"broken")
        with self.assertRaises(ValueError):
            updates.verify(updates.ROOT / VERSION, VERSION)
        self.assertEqual(updates.rollback(), "system")
        self.assertFalse((updates.ROOT / "active").exists())
