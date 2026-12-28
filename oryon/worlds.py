"""Offline world snapshots and staged imports. Never extract executable server files."""

import gzip
import os
import shutil
import stat
import tarfile
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from . import core as c
from . import events


@events.record("backup")
@c.exclusive
def backup(name):
    return _backup(name)


def _backup(name):
    c.stopped(name)
    world = c.path(name) / "game/world"
    c.check(
        (world / "level.dat").is_file() and not world.is_symlink(),
        "No default world found.",
    )
    c.check(
        not any((world.parent / d).exists() for d in ("world_nether", "world_the_end")),
        "Split dimensions need a full server backup. This preview supports single-folder worlds.",
    )
    dest = c.BACKUPS / name
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    out = dest / f"{name}-{stamp}.zip"
    partial = out.with_suffix(".partial")
    try:
        with zipfile.ZipFile(partial, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as z:

            def fail(err):
                raise err

            for base, dirs, files in os.walk(world, onerror=fail):
                for entry in dirs + files:
                    f = Path(base) / entry
                    c.check(not f.is_symlink(), "World contains a link.")
                    if f.is_dir():
                        continue
                    c.check(f.is_file(), "World contains a special file.")
                    z.write(f, f.relative_to(world.parent))
        with zipfile.ZipFile(partial) as z:
            c.check(
                z.testzip() is None and "world/level.dat" in z.namelist(),
                "Could not verify backup.",
            )
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return out


def entries(source):
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            for m in z.infolist():
                c.check(
                    not stat.S_ISLNK(m.external_attr >> 16), "Archive contains a link."
                )
                if not m.is_dir():
                    yield m.filename, m.file_size, lambda m=m: z.open(m)
    elif str(source).lower().endswith((".rar", ".7z")):
        from contextlib import nullcontext

        import libarchive

        class Blocks:
            def __init__(self, entry):
                self.blocks = iter(entry.get_blocks())

            def read(self, limit):
                data = next(self.blocks, b"")
                c.check(len(data) <= limit, "Invalid archive entry size.")
                return data

        with libarchive.file_reader(str(source)) as archive:
            for entry in archive:
                c.check(
                    not entry.linkpath and (entry.isfile or entry.isdir),
                    "Unsafe archive member.",
                )
                if entry.isfile:
                    yield (
                        entry.pathname,
                        entry.size,
                        lambda e=entry: nullcontext(Blocks(e)),
                    )
    else:
        with tarfile.open(source, "r|*") as z:
            for m in z:
                c.check(m.isdir() or m.isfile(), "Archive contains a special file.")
                if m.isfile():
                    yield m.name, m.size, lambda m=m: z.extractfile(m)


@events.record("restore")
@c.exclusive
def restore(name, source):
    c.stopped(name)
    game = c.path(name) / "game"
    live = game / "world"
    c.check(not live.is_symlink(), "Linked worlds are unsupported.")
    with tempfile.TemporaryDirectory(dir=game.parent) as d:
        temp = Path(d)
        stage = temp / "incoming"
        stage.mkdir()
        extract(source, stage)
        levels = [
            f for f in stage.rglob("level.dat") if f.is_file() and f.stat().st_size
        ]
        c.check(len(levels) == 1, "Expected a single world with a nonempty level.dat.")
        with gzip.open(levels[0]) as level:
            c.check(level.read(3) == b"\x0a\x00\x00", "Expected Java world NBT.")
            # Read through the gzip trailer to catch CRC errors with bounded memory.
            for _ in range(257):
                if not level.read(65536):
                    break
            else:
                raise ValueError("World metadata exceeds 16 MiB.")
        incoming = levels[0].parent
        previous = None
        if live.exists():
            previous = _backup(name)
        c.stopped(name)
        old = temp / "previous"
        if live.exists():
            live.rename(old)
        try:
            incoming.rename(live)
        except Exception:
            if old.exists():
                old.rename(live)
            raise
        return previous


def extract(source, stage):
    for count, (key, size, reader) in enumerate(entries(source), 1):
        parts = Path(key).parts
        c.check(
            parts
            and not Path(key).anchor
            and ".." not in parts
            and "\\" not in key
            and ":" not in key
            and count <= 150000,
            "Unsafe archive.",
        )
        c.check(
            0 <= size < shutil.disk_usage(stage).free - 256 * 1024**2, "Low disk space."
        )
        f = stage / key
        f.parent.mkdir(parents=True, exist_ok=True)
        with reader() as r, f.open("xb") as w:
            remaining = size
            while remaining:
                data = r.read(min(remaining, 1024**2))
                c.check(data, "Incomplete archive.")
                w.write(data)
                remaining -= len(data)
            c.check(not r.read(1), "Invalid archive size.")
