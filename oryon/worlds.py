"""Offline world snapshots and staged imports. Never extract executable server files."""

import shutil
import stat
import tarfile
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from . import core as c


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
            for f in world.rglob("*"):
                c.check(not f.is_symlink(), "World contains a link.")
                if f.is_file():
                    z.write(f, f.relative_to(world.parent))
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
                    yield m.filename, m.file_size, lambda: z.open(m)
    elif str(source).lower().endswith(".rar"):
        import rarfile

        with rarfile.RarFile(source) as z:
            for m in z.infolist():
                c.check(
                    not m.is_symlink() and not m.file_redir, "Archive contains a link."
                )
                if m.is_file():
                    yield m.filename, m.file_size, lambda: z.open(m)
    else:
        with tarfile.open(source, "r|*") as z:
            for m in z:
                c.check(m.isdir() or m.isfile(), "Archive contains a special file.")
                if m.isfile():
                    yield m.name, m.size, lambda: z.extractfile(m)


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
                0 <= size < shutil.disk_usage(d).free - 256 * 1024**2, "Low disk space."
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
        levels = [
            f for f in stage.rglob("level.dat") if f.is_file() and f.stat().st_size
        ]
        c.check(len(levels) == 1, "Expected a single world with a nonempty level.dat.")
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
