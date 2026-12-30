"""Offline world snapshots and staged imports. Never extract executable server files."""

import gzip
import os
import shutil
import stat
import tarfile
import tempfile
import zipfile
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path, PurePosixPath

from . import core as c
from . import events, native

RESERVE = 256 * 1024**2
MAX_FILES = 150_000


def _request(action, payload):
    """An explicit engine rejection must never be retried with a different reader."""
    result = native.request("files", action, payload, timeout=30)
    if result is not None:
        c.check(isinstance(result, dict), "Invalid file engine response.")
        if "error" in result:
            raise ValueError(str(result["error"])[:600])
    return result


def _member(key, general=False):
    path = PurePosixPath(key)
    c.check(
        path.parts
        and not path.anchor
        and ".." not in path.parts
        and "\x00" not in key
        and "\\" not in key
        and ":" not in key
        and (
            not general
            or (len(path.parts) <= 32 and len(key) <= 1024 and key.isprintable())
        ),
        "Unsafe archive path.",
    )
    return path


def _plan(world):
    """Resolve the complete world before opening a backup on the destination."""
    plan = _request("backup", {"root": str(world.absolute())})
    if plan is not None:
        rows, required = plan.get("files"), plan.get("required")
        c.check(
            isinstance(rows, list)
            and len(rows) <= MAX_FILES
            and type(required) is int
            and required >= RESERVE,
            "Invalid backup plan.",
        )
        return rows, required

    def fail(err):
        raise err

    rows, required = [], RESERVE
    for base, dirs, files in os.walk(world, onerror=fail):
        for entry in dirs + files:
            path = Path(base) / entry
            meta = path.lstat()
            if stat.S_ISDIR(meta.st_mode):
                continue
            c.check(
                stat.S_ISREG(meta.st_mode), "World contains a link or special file."
            )
            c.check(len(rows) < MAX_FILES, "Too many world files.")
            rows.append((path.relative_to(world).as_posix(), meta.st_size))
            required += meta.st_size + meta.st_size // 100 + 1024
    return sorted(rows), required


@events.record("backup")
@c.exclusive
def backup(name):
    return _backup(name)


def _backup(name):
    c.stopped(name)
    world = c.path(name) / "game/world"
    c.check(
        not world.parent.is_symlink()
        and not world.is_symlink()
        and (world / "level.dat").is_file(),
        "No default world found.",
    )
    c.check(
        not any((world.parent / d).exists() for d in ("world_nether", "world_the_end")),
        "Split dimensions need a full server backup. This preview supports single-folder worlds.",
    )
    dest = c.BACKUPS / name
    c.check(
        not dest.resolve().is_relative_to(world.resolve()),
        "Choose storage outside the world.",
    )
    rows, required = _plan(world)
    dest.mkdir(parents=True, exist_ok=True)
    c.check(
        shutil.disk_usage(dest).free >= required,
        "Not enough free space for a verified backup.",
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    out = dest / f"{name}-{stamp}.zip"
    with tempfile.TemporaryDirectory(dir=dest) as directory:
        partial = Path(directory) / "world.zip"
        with zipfile.ZipFile(partial, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            resolved = world.resolve(strict=True)
            for key, size in rows:
                relative = _member(Path(key).as_posix())
                file = world / relative
                meta = file.lstat()
                c.check(
                    stat.S_ISREG(meta.st_mode)
                    and meta.st_size == size
                    and file.resolve(strict=True) == resolved / relative,
                    "World changed during backup.",
                )
                z.write(file, Path("world") / relative)
        with zipfile.ZipFile(partial) as z:
            c.check(
                z.testzip() is None
                and "world/level.dat" in z.namelist()
                and len(set(z.namelist())) == len(rows),
                "Could not verify backup.",
            )
        c.stopped(name)
        from .files_ops import unique_move

        unique_move(partial, out)
    return out


def zip_index(z, limit, general):
    """Check ZIP names, sizes and file/folder collisions without opening member data."""
    members = []
    maximum = 50_000 if general else MAX_FILES
    for item in z.infolist():
        kind = stat.S_IFMT(item.external_attr >> 16)
        c.check(
            kind in (0, stat.S_IFREG, stat.S_IFDIR),
            "Archive contains a link or special file.",
        )
        c.check(item.orig_filename == item.filename, "Unsafe archive path.")
        if not item.is_dir():
            c.check(
                kind != stat.S_IFDIR and len(members) < maximum,
                "Invalid archive file count.",
            )
            members.append(item)
    c.check(members, "Archive has no files.")
    result = _request(
        "archive",
        {
            "files": [(m.filename, m.file_size) for m in members],
            "general": general,
            "limit": max(0, limit),
        },
    )
    if result is None:
        names = sorted(_member(m.filename, general) for m in members)
        for first, second in pairwise(names):
            c.check(first != second, "Duplicate archive name.")
            c.check(
                not second.is_relative_to(first),
                "A file conflicts with an archive folder.",
            )
        total = sum(m.file_size for m in members)
    else:
        total = result.get("bytes")
        c.check(
            result.get("count") == len(members) and type(total) is int and total >= 0,
            "Invalid archive index.",
        )
    c.check(total <= limit, "Archive exceeds the space or expansion limit.")
    return members, total


def entries(source, *, limit=2**64 - 1, general=False):
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            members, _ = zip_index(z, limit, general)
            for m in members:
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
    c.check(
        not game.is_symlink() and not live.is_symlink(),
        "Linked worlds are unsupported.",
    )
    with tempfile.TemporaryDirectory(dir=game.parent) as d:
        temp = Path(d)
        stage = temp / "incoming"
        stage.mkdir()
        extract(source, stage)
        result = _request("restore", {"root": str(stage.absolute())})
        if result is None:
            levels = [
                f for f in stage.rglob("level.dat") if f.is_file() and f.stat().st_size
            ]
            c.check(
                len(levels) == 1, "Expected a single world with a nonempty level.dat."
            )
            metadata = levels[0]
        else:
            key = result.get("level")
            c.check(
                isinstance(key, str) and Path(key).name == "level.dat",
                "Invalid world metadata path.",
            )
            metadata = stage / _member(Path(key).as_posix())
        with gzip.open(metadata) as level:
            c.check(level.read(3) == b"\x0a\x00\x00", "Expected Java world NBT.")
            # Read through the gzip trailer to catch CRC errors with bounded memory.
            for _ in range(257):
                if not level.read(65536):
                    break
            else:
                raise ValueError("World metadata exceeds 16 MiB.")
        incoming = metadata.parent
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


def extract(source, stage, *, expansion_limit=None):
    """Stream into a private stage. Check again at write time for every codec."""
    general = expansion_limit is not None
    limit = shutil.disk_usage(stage).free - RESERVE
    if general:
        limit = min(limit, expansion_limit)
    total = count = 0
    for count, (key, size, reader) in enumerate(
        entries(source, limit=limit, general=general), 1
    ):
        relative = _member(key, general)
        c.check(
            count <= (50_000 if general else MAX_FILES)
            and type(size) is int
            and 0 <= size <= limit - total,
            "Archive exceeds the space, file count or expansion limit.",
        )
        total += size
        c.check(size < shutil.disk_usage(stage).free - RESERVE, "Low disk space.")
        f = stage / relative
        f.parent.mkdir(parents=True, exist_ok=True)
        with reader() as r, f.open("xb") as w:
            remaining = size
            while remaining:
                data = r.read(min(remaining, 1024**2))
                c.check(0 < len(data) <= remaining, "Archive size mismatch.")
                w.write(data)
                remaining -= len(data)
            c.check(not r.read(1), "Invalid archive size.")
    c.check(count, "Archive has no files.")
