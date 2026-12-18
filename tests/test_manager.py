import hashlib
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
from oryon import core, worlds, network


class TestManager(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for k,v in [('SERVERS','servers'),('BACKUPS','backups')]:
            p = patch.object(core,k,self.dir/v)
            p.start()
            self.addCleanup(p.stop)
        s = patch.object(core,'state',return_value='Stopped')
        self.state = s.start()
        self.addCleanup(s.stop)
        self.name = 'Sky'
        core.create(self.name,'Vanilla','1.21.4',25565,4096)
        self.w = core.path(self.name)/'game/world'
        self.w.mkdir()
        self.level = self.w/'level.dat'
        self.level.write_bytes(b'old')

    def test_catalog(self):
        self.assertEqual(len(set(core.TYPES)),11)
        self.assertEqual(core.PROVIDERS, ('Modrinth','CurseForge'))
        with self.assertRaises(ValueError):
            core.path('../outside')
        with self.assertRaises(ValueError):
            core.create('Sky2','Forge','1.21',25565,4096)

    def test_zip(self):
        f = worlds.backup(self.name)
        self.level.write_bytes(b'new')
        safety = worlds.restore(self.name,f)
        self.assertEqual(self.level.read_bytes(),b'old')
        self.assertEqual(zipfile.ZipFile(safety).read('world/level.dat'),b'new')

    def test_tar(self):
        f = self.dir/'previous.tar.gz'
        with tarfile.open(f,'w:gz') as z:
            z.add(self.w,'nested/world')
        self.level.write_bytes(b'new')
        worlds.restore(self.name,f)
        self.assertEqual(self.level.read_bytes(),b'old')

    def test_block(self):
        f = self.dir/'bad.zip'
        for entry in ('../x','/escape','C:\\bad','two/level.dat'):
            with zipfile.ZipFile(f,'w') as z:
                z.writestr('one/level.dat',b'changed')
                z.writestr(entry,b'evil')
            with self.assertRaises(ValueError):
                worlds.restore(self.name,f)
            self.assertEqual(self.level.read_bytes(),b'old')
        self.state.return_value = 'Running'
        with self.assertRaises(ValueError):
            worlds.backup(self.name)

    def test_hash(self):
        p = self.dir/'server.jar'
        r = io.BytesIO(b'fake')
        r.headers = {}
        with patch.object(network,'fetch',return_value=r), self.assertRaises(ValueError):
            network.download('https://example.com',p,'sha256','0'*64)
        self.assertFalse(p.exists())

    def test_headless(self):
        result = subprocess.run([sys.executable,'-S','-m','oryon','list'],
                                env={**os.environ,'ORYON_HOME':str(self.dir/'empty')})
        self.assertEqual(result.returncode,0)


if __name__ == "__main__":
    unittest.main()
