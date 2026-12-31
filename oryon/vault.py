"""Verified full-server ZIPs. Recovery always creates a separate, stopped profile."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from . import core as c
from . import events, worlds

INDEX = "oryon-backup.json"
EXTRAS = {"instance.json", "modrinth.json", "java-args"}


def _files(root):
    def fail(exc):
        raise exc

    game = root / "game"
    c.check(game.is_dir() and not game.is_symlink(), "Missing or linked game folder.")
    for extra in sorted(EXTRAS):
        item = root / extra
        c.check(not item.is_symlink(), "Linked metadata.")
        if item.is_file():
            yield item
    for tree in (game, root / "worlds"):
        c.check(not tree.is_symlink(), "Linked world store.")
        if not tree.exists():
            continue
        yield from walk(tree, fail)


def walk(game, fail):
    for folder, dirs, files in os.walk(game, onerror=fail):
        for name in dirs + files:
            item = Path(folder) / name
            c.check(
                not item.is_symlink() and (item.is_dir() or item.is_file()),
                "Links and devices cannot be backed up.",
            )
            c.check(":" not in name and "\\" not in name, "Unsupported filename.")
            if item.is_file():
                yield item


def verify(file):
    with zipfile.ZipFile(file) as z:
        names = z.namelist()
        c.check(
            len(names) <= 150000 and len(names) == len(set(names)) and INDEX in names,
            "Invalid backup index.",
        )
        c.check(z.getinfo(INDEX).file_size < 32 * 1024**2, "Index too large.")
        manifest = json.loads(z.read(INDEX))
        c.check(
            isinstance(manifest, dict)
            and manifest.get("format") == 1
            and isinstance(manifest.get("files"), dict),
            "Unknown backup format.",
        )
        files = manifest["files"]
        c.check(
            set(files) == set(names) - {INDEX}
            and {"instance.json", "game/server.properties"} <= set(files),
            "Incomplete backup.",
        )
        for key, digest in files.items():
            c.check(
                (key in EXTRAS or key.startswith(("game/", "worlds/")))
                and ".." not in Path(key).parts
                and "\\" not in key
                and ":" not in key,
                "Unexpected path.",
            )
            with z.open(key) as stream:
                c.check(
                    hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                    "Checksum mismatch for " + key,
                )
        return len(files)


@events.record("backup")
@c.exclusive
def snapshot(name, destination=None):
    return _snapshot(name, destination)


def _preflight(root, folder):
    """Estimate without compression, keeping a reserve for writes and ZIP overhead."""
    c.check(
        not folder.resolve().is_relative_to(root.resolve()),
        "Choose storage outside the server.",
    )
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    free = shutil.disk_usage(folder).free
    from . import native

    estimate = native.estimate(root)
    if estimate is not None:
        c.check(estimate <= free, "Not enough free space for a verified backup.")
        return
    required = 256 * 1024**2
    for index, item in enumerate(_files(root), 1):
        c.check(index < 150000, "Too many files for a verified backup.")
        size = item.stat().st_size
        required += size + size // 100 + 1024
        c.check(required <= free, "Not enough free space for a verified backup.")


def _snapshot(name, destination=None, kind="manual"):
    c.stopped(name)
    root = c.path(name)
    folder = Path(destination) if destination else c.BACKUPS / name / "full"
    _preflight(root, folder)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    out = folder / f"{name}-{kind}-{stamp}.zip"
    index = {}
    with tempfile.TemporaryDirectory(dir=folder) as td:
        tmp = Path(td) / "server.zip"
        with zipfile.ZipFile(tmp, "x", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            for item in _files(root):
                key = item.relative_to(root).as_posix()
                digest = hashlib.sha256()
                c.check(
                    shutil.disk_usage(folder).free > 256 * 1024**2,
                    "Backup disk nearly full.",
                )
                with item.open("rb") as src, z.open(key, "w", force_zip64=True) as dst:
                    while chunk := src.read(1024**2):
                        if src.tell() % (64 * 1024**2) == 0:
                            c.check(
                                shutil.disk_usage(folder).free > 256 * 1024**2,
                                "Backup disk nearly full.",
                            )
                        digest.update(chunk)
                        dst.write(chunk)
                index[key] = digest.hexdigest()
            z.writestr(INDEX, json.dumps({"format": 1, "files": index}))
        verify(tmp)
        c.stopped(name)
        with tmp.open("r+b") as stream:
            os.fsync(stream.fileno())
        c.check(not out.exists(), "Backup filename conflict.")
        tmp.rename(out)
    return out


@events.record("backup")
def shutdown_snapshot(name):
    """Called by the power controller while it holds the server locks."""
    return _snapshot(name, kind="shutdown")


def recover(source, name, port, *, raw=None):
    from . import lobby

    target = c.path(name)
    c.check(
        all(
            not d["enabled"] or d["port"] != port for d in map(lobby.values, c.names())
        ),
        "Port unavailable.",
    )
    c.check(not target.exists(), "Choose a new server name.")
    c.check(
        1024 <= port <= 65535 and all(c.config(n)["port"] != port for n in c.names()),
        "Port unavailable.",
    )
    c.SERVERS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=c.SERVERS.parent) as d:
        stage = Path(d) / "profile"
        stage.mkdir(mode=0o700)
        if raw is not None:
            c.check(
                raw.kind == "Modded server" and Path(source) == raw.unchanged(),
                "Invalid server archive.",
            )
            unpacked = Path(d) / "incoming"
            unpacked.mkdir()
            worlds.extract(source, unpacked)
            raw.unchanged()
            game = stage / "game"
            (unpacked / raw.base).rename(game)
            args = game / raw.loader
            c.check(args.stat().st_size <= 1024**2, "Invalid loader arguments.")
            text = args.read_text()
            match = re.search(r"(?m)^--fml\.mcVersion(?:=|\s+)([\w.+-]+)\s*$", text)
            c.check(match, "Could not read the Minecraft version from the loader.")
            software = "NeoForge" if "neoforged/" in raw.loader else "Forge"
            (stage / "java-args").write_text(raw.loader)
            (stage / "instance.json").write_text(
                json.dumps(dict(software=software, version=match[1], ram=6144))
            )
            c.check((game / "world/level.dat").is_file(), "Missing world.")
        else:
            worlds.extract(source, stage)
            verify(source)
            manifest = json.loads((stage / INDEX).read_bytes())
            for file in _files(stage):
                with file.open("rb") as src:
                    c.check(
                        hashlib.file_digest(src, "sha256").hexdigest()
                        == manifest["files"][file.relative_to(stage).as_posix()],
                        "Archive changed during restore.",
                    )
            (stage / INDEX).unlink()
        c.check(
            (stage / "instance.json").stat().st_size <= 65536, "Invalid server profile."
        )
        cfg = json.loads((stage / "instance.json").read_bytes())
        c.check(
            cfg["software"] in c.TYPES
            and re.fullmatch(r"[A-Za-z0-9._+-]{1,48}", cfg["version"])
            and 512 <= int(cfg["ram"]) <= 65536,
            "Invalid server settings.",
        )
        (stage / "instance.json").write_text(
            json.dumps(
                dict(
                    software=cfg["software"],
                    version=cfg["version"],
                    port=port,
                    ram=int(cfg["ram"]),
                )
            )
        )
        # Copies require fresh consent. Avoid opening an imported RCON or query listener.
        (stage / "game/eula.txt").unlink(missing_ok=True)
        props = stage / "game/server.properties"
        c.check(props.stat().st_size <= 16 * 1024**2, "Oversized server.properties.")
        text = props.read_text(encoding="latin1")
        props.write_text(
            text
            + f"\n\nserver-port={port}\nserver-ip=127.0.0.1\nonline-mode=true\nenable-rcon=false\nenable-query=false\n",
            encoding="latin1",
        )
        c.check(not target.exists(), "Destination already exists.")
        from .files_ops import unique_move

        unique_move(stage, target)
    return name


def clone(name, target, port):
    return recover(snapshot(name), target, port)


@events.record("backup")
@c.exclusive
def maintenance(name, keep=7):
    c.check(1 <= keep <= 365, "Invalid retention.")
    running = c.state(name) == "Running"
    if running:
        # Do not disconnect players if there is clearly no room. Recheck the
        # stopped world after the server has flushed its final writes.
        _preflight(c.path(name), c.BACKUPS / name / "full")
        c.stop_wait(name)
    try:
        file = _snapshot(name, kind="scheduled")
    finally:
        if running:
            c._start(name)
    files = sorted(
        p
        for p in file.parent.glob(f"{name}-scheduled-*.zip")
        if re.fullmatch(re.escape(name) + r"-scheduled-\d{8}T\d{12}Z\.zip", p.name)
        and not p.is_symlink()
    )
    for old in files[:-keep]:
        if old != file:
            old.unlink()
    return file
