"""Verify isolated imports and general file operations using disposable profiles."""

import gzip
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from oryon import files_ops as ops, tasks


class RestoreWorker(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.src = self.home / "sample.zip"
        with zipfile.ZipFile(self.src, "w") as z:
            z.writestr("world/level.dat", gzip.compress(b"\x0a\x00\x00world"))
            z.writestr("mods/sample.jar", b"test")
            z.writestr(
                "libraries/net/neoforged/neoforge/21.1.268/unix_args.txt",
                b"--fml.mcVersion\n1.21.1\n",
            )
            z.writestr("server.properties", b"server-port=25565\n")

    def worker(self, op, stamp=()):
        result = subprocess.run(
            tasks.command("tasks"),
            input=json.dumps([op, str(self.src), stamp, "Example", 25565]),
            env=dict(os.environ, ORYON_HOME=str(self.home)),
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        return json.loads(result.stdout)

    def test_worker_revalidates_and_restores(self):
        reviewed = self.worker("review")["value"]
        self.assertEqual(reviewed["kind"], "Modded server")
        self.assertIn("changed", self.worker("modded", [0])["error"])
        self.assertFalse((self.home / "servers/Example").exists())
        self.assertEqual(
            self.worker("modded", reviewed["identity"]), {"value": "Example"}
        )
        self.assertEqual(
            (self.home / "servers/Example/game/mods/sample.jar").read_bytes(), b"test"
        )
        self.assertIn("error", self.worker("modded", reviewed["identity"]))

    def test_zip_and_search(self):
        folder = self.home / "Notes"
        (folder / "empty").mkdir(parents=True)
        (folder / "test.TXT").write_bytes(b"note")
        archive = self.home / "New.zip"
        ops.compress([folder, self.src], archive)
        with zipfile.ZipFile(archive) as z:
            self.assertIn("Notes/empty/", z.namelist())
            self.assertEqual(z.read("Notes/test.TXT"), b"note")
            self.assertEqual(z.read("sample.zip"), self.src.read_bytes())
        with self.assertRaises(ValueError):
            ops.compress([folder], archive)
        self.assertEqual(ops.search(self.home, "t*.txt").paths, [folder / "test.TXT"])
        self.assertFalse(ops.name_matches("abcd", "abc*bc*"))
        self.assertFalse(ops.name_matches("abc", "ab*bc"))
        self.assertTrue(ops.name_matches("α.txt", "**.txt"))
