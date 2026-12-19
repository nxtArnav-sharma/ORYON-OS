import base64
import gzip
import importlib.util
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from oryon import core, network, worlds


class TestManager(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for k, v in [("SERVERS", "servers"), ("BACKUPS", "backups")]:
            p = patch.object(core, k, self.dir / v)
            p.start()
            self.addCleanup(p.stop)
        s = patch.object(core, "state", return_value="Stopped")
        self.state = s.start()
        self.addCleanup(s.stop)
        self.name = "Sky"
        core.create(self.name, "Vanilla", "1.21.4", 25565, 4096)
        self.w = core.path(self.name) / "game/world"
        self.w.mkdir()
        self.level = self.w / "level.dat"
        self.old = gzip.compress(bytes.fromhex("0a00000a0004446174610000"))
        self.level.write_bytes(self.old)

    @unittest.skipUnless(importlib.util.find_spec("libarchive"), "Debian RAR support")
    def test_rar(self):
        # Synthetic RAR5 archive containing level.dat and a compressed text file.
        f = self.dir / "world.rar"
        f.write_bytes(
            base64.b64decode(
                "UmFyIRoHAQDz4YLrCwEFBwAGAQGAgIAAHT438hkCAqAABKAAIPJdN9qAAAAJbGV2ZWwuZGF0H4sIAAAAAAAC/+NiYOBiYHFJLElkYAAA2ABQbQwAAADRBqadGgICp4AABIDwACBagdO4gAMACHRlc3QudHh0xrgkIwMvsz9pQdUUL//OTSYz67yd+0opUyplTKmVMqZUyplTKmUsHXdWUQMFBAA="
            )
        )
        worlds.restore(self.name, f)
        self.assertEqual((self.w / "test.txt").read_bytes(), b"fixture" * 2048)

    def test_bad_metadata(self):
        f = self.dir / "broken.zip"
        with zipfile.ZipFile(f, "w") as z:
            z.writestr("level.dat", b"not a world")
        with self.assertRaises(gzip.BadGzipFile):
            worlds.restore(self.name, f)
        self.assertEqual(self.level.read_bytes(), self.old)

    def test_options(self):
        core.save_options(self.name, {"gamemode": "creative", "max-players": "8"})
        self.assertEqual(core.options(self.name)["gamemode"], "creative")
        self.assertIn(
            "online-mode=true", (self.w.parent / "server.properties").read_text()
        )
        with self.assertRaises(ValueError):
            core.save_options(self.name, {"max-players": "0"})

    def test_catalog(self):
        self.assertEqual(len(set(core.TYPES)), 11)
        self.assertEqual(core.PROVIDERS, ("Modrinth", "CurseForge"))
        with self.assertRaises(ValueError):
            core.path("../outside")
        with self.assertRaises(ValueError):
            core.create("Sky2", "Forge", "1.21", 25565, 4096)

    def test_zip(self):
        f = worlds.backup(self.name)
        self.level.write_bytes(b"new")
        safety = worlds.restore(self.name, f)
        self.assertEqual(self.level.read_bytes(), self.old)
        self.assertEqual(zipfile.ZipFile(safety).read("world/level.dat"), b"new")

    def test_tar(self):
        f = self.dir / "previous.tar.gz"
        with tarfile.open(f, "w:gz") as z:
            z.add(self.w, "nested/world")
        self.level.write_bytes(b"new")
        worlds.restore(self.name, f)
        self.assertEqual(self.level.read_bytes(), self.old)

    def test_block(self):
        f = self.dir / "bad.zip"
        for entry in ("../x", "/escape", "C:\\bad", "two/level.dat"):
            with zipfile.ZipFile(f, "w") as z:
                z.writestr("one/level.dat", b"changed")
                z.writestr(entry, b"evil")
            with self.assertRaises(ValueError):
                worlds.restore(self.name, f)
            self.assertEqual(self.level.read_bytes(), self.old)
        self.state.return_value = "Running"
        with self.assertRaises(ValueError):
            worlds.backup(self.name)

    def test_hash(self):
        p = self.dir / "server.jar"
        r = io.BytesIO(b"fake")
        r.headers = {}
        with (
            patch.object(network, "fetch", return_value=r),
            self.assertRaises(ValueError),
        ):
            network.download("https://example.com", p, "sha256", "0" * 64)
        self.assertFalse(p.exists())

    def test_headless(self):
        result = subprocess.run(
            [sys.executable, "-S", "-m", "oryon", "list"],
            env={**os.environ, "ORYON_HOME": str(self.dir / "empty")},
        )
        self.assertEqual(result.returncode, 0)

    @unittest.skipUnless(os.name == "posix", "Linux advisory locks")
    def test_exclusion(self):
        @core.exclusive
        def active(n):
            with self.assertRaises(ValueError):
                worlds.backup(n)

        active(self.name)

    def test_split_world(self):
        (self.w.parent / "world_nether").mkdir()
        with self.assertRaises(ValueError):
            worlds.backup(self.name)

    def test_tar_link(self):
        f = self.dir / "bad.tar.gz"
        with tarfile.open(f, "w:gz") as z:
            link = tarfile.TarInfo("world/file")
            link.type = tarfile.SYMTYPE
            link.linkname = "/tmp/oryon-no"
            z.addfile(link)
        with self.assertRaises(ValueError):
            worlds.restore(self.name, f)
        self.assertEqual(self.level.read_bytes(), self.old)

    def test_modern_loader(self):
        root = core.path(self.name)
        rel = "libraries/net/minecraftforge/forge/1.20.1-47.4.28/unix_args.txt"
        (root / "java-args").write_text(rel)
        src = root / "game" / rel
        src.parent.mkdir(parents=True)
        src.touch()
        self.assertEqual(core.launcher(self.name), ["@" + rel])
        (root / "java-args").write_text("../../oops")
        with self.assertRaises(ValueError):
            core.launcher(self.name)

    def test_build_choice(self):
        with patch.object(
            network,
            "get",
            return_value={
                "versions": ["21.4.7", "21.4.80", "21.4.81-beta", "21.5.120"]
            },
        ):
            url, alg = network.loader_url("NeoForge", "1.21.4")
            self.assertIn("21.4.80", url)
            self.assertEqual(alg, "sha256")

    def test_release(self):
        with patch.object(network, "get", return_value={"tag_name": "v0.10.1"}):
            self.assertTrue(network.update().startswith("https://github.com/"))
        with patch.object(network, "get", return_value={"tag_name": "v0.0.1"}):
            self.assertFalse(network.update())


if __name__ == "__main__":
    unittest.main()
