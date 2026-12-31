import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oryon import core as c
from oryon import maintenance, vault
from oryon import modpacks as m


class Packs(unittest.TestCase):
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
        c.create("Dawn", "NeoForge", "1.21.1", 25565, 2048)
        self.root = c.path("Dawn")
        self.game = self.root / "game"
        self.path = self.base / "demo.mrpack"
        jar = io.BytesIO()
        with zipfile.ZipFile(jar, "w") as z:
            z.writestr("dummy", "abc")
        self.jar = jar.getvalue()
        self.item = {
            "path": "mods/a.jar",
            "fileSize": len(self.jar),
            "hashes": {"sha512": hashlib.sha512(self.jar).hexdigest()},
            "downloads": ["https://cdn.modrinth.com/data/A/versions/B/C.jar"],
        }
        self.doc = {
            "formatVersion": 1,
            "game": "minecraft",
            "dependencies": {"minecraft": "1.21.1", "neoforge": "21.1.268"},
            "files": [self.item],
        }
        self.opener = self.enterContext(patch.object(m, "build_opener"))
        self.opener.return_value.open.side_effect = lambda *a, **kw: io.BytesIO(
            self.jar
        )

    def prepare(self, extras=None):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("modrinth.index.json", json.dumps(self.doc))
            for k, v in (extras or {}).items():
                z.writestr(k, v)
        return m.inspect("Dawn", self.path)

    def test_install(self):
        self.doc["files"].extend(
            [
                dict(self.item, path="mods/ui.jar", env={"server": "unsupported"}),
                dict(self.item, path="mods/optional.jar", env={"server": "optional"}),
            ]
        )
        plan = self.prepare(
            {
                "overrides/config/test": "common",
                "server-overrides/config/test": "winner",
                "client-overrides/options.txt": "ignore",
            }
        )
        self.assertEqual((plan.required, plan.optional, plan.skipped), (2, 1, 1))
        self.assertTrue(vault.verify(m.install("Dawn", plan)))
        self.assertEqual((self.game / "config/test").read_text(), "winner")
        self.assertEqual((self.game / "mods/a.jar").read_bytes(), self.jar)
        self.assertFalse((self.game / "mods/ui.jar").exists())
        self.assertFalse((self.game / "mods/optional.jar").exists())
        self.assertFalse((self.game / "options.txt").exists())

    def test_reject_bad_profiles_and_urls(self):
        with (
            patch.object(c, "state", return_value="Running"),
            self.assertRaises(ValueError),
        ):
            self.prepare()
        for dep in [
            {"minecraft": "1.21.1", "forge": "x"},
            {"minecraft": "1.20", "neoforge": "x"},
        ]:
            with patch.dict(self.doc, dependencies=dep), self.assertRaises(ValueError):
                self.prepare()
        with (
            patch.dict(self.item, downloads=["https://example.org/a"]),
            self.assertRaises(ValueError),
        ):
            self.prepare()
        self.opener.assert_not_called()

    def test_reject_paths(self):
        for key in (
            "overrides/server.properties",
            "overrides/../escape",
            "server-overrides/mods/../../../run",
        ):
            with self.assertRaises(ValueError):
                self.prepare({key: "x"})
        with patch.dict(self.item, path="../a"), self.assertRaises(ValueError):
            self.prepare()
        self.opener.assert_not_called()

    def test_no_overwrite(self):
        (self.game / "mods").mkdir()
        jar = self.game / "mods/a.jar"
        jar.write_bytes(b"original")
        with self.assertRaises(ValueError):
            m.install("Dawn", self.prepare())
        self.assertEqual(jar.read_bytes(), b"original")
        self.opener.assert_not_called()

    def test_bad_download(self):
        for changes in [{"hashes": {"sha512": "0" * 128}}, {"fileSize": 1}]:
            with patch.dict(self.item, **changes), self.assertRaises(ValueError):
                m.install("Dawn", self.prepare())
            self.assertFalse((self.game / "mods").exists())

    def test_changed_pack(self):
        plan = self.prepare()
        self.prepare({"overrides/config/test": "new"})
        with self.assertRaises(ValueError):
            m.install("Dawn", plan)
        self.opener.assert_not_called()

    def test_rollback(self):
        plan = self.prepare({"overrides/config/test": "x"})
        link = os.link

        def fail(src, dst):
            if dst.name == "test":
                raise FileExistsError()
            return link(src, dst)

        with patch.object(os, "link", fail), self.assertRaises(FileExistsError):
            m.install("Dawn", plan)
        self.assertFalse((self.game / "mods").exists())

    def test_runtime_switch(self):
        libs = self.game / "libraries"
        libs.mkdir()
        (libs / "own.jar").write_bytes(b"keep")
        (libs / "original.jar").write_bytes(b"old")

        def stage(folder, cfg):
            game = folder / "game"
            (game / "server.jar").write_bytes(self.jar)
            (game / "libraries").mkdir()
            (game / "libraries/original.jar").write_bytes(b"new")

        with patch.object(maintenance.network, "install_into", stage):
            maintenance.replace("Dawn", "Fabric", "1.21.1")
        self.assertEqual((libs / "own.jar").read_bytes(), b"keep")
        self.assertEqual((libs / "original.jar").read_bytes(), b"new")
