"""Identify incoming backups before asking for a destination. No game code runs."""

import json
import re
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import core as c
from . import vault, worlds


@dataclass(frozen=True)
class Backup:
    source: Path
    identity: tuple
    kind: str
    count: int
    size: int
    level: str = ""
    base: str = ""
    loader: str = ""
    port: int = 0

    def unchanged(self):
        c.check(
            identity(self.source) == self.identity,
            "The archive changed. Select the backup again.",
        )
        return self.source


def identity(path):
    st = path.lstat()
    c.check(stat.S_ISREG(st.st_mode), "Select an ordinary archive file.")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def inspect(source):
    source = Path(source)
    stamp = identity(source)
    rows = []
    limit = 2**64 - 1
    try:
        for key, size, _ in worlds.entries(source):
            name = worlds._member(key).as_posix()
            c.check(
                len(rows) < worlds.MAX_FILES and type(size) is int and size >= 0,
                "Invalid archive size or file count.",
            )
            rows.append((name, size))
    except ImportError as e:
        raise ValueError("Install python3-libarchive-c for RAR and 7z backups.") from e
    c.check(rows, "Empty backup.")
    plan = worlds._request("inspect", {"files": rows, "limit": limit, "general": False})
    names = dict(rows)
    c.check(len(names) == len(rows), "Duplicate archive entry.")
    if not plan:
        levels = [k for k, v in rows if v and PurePosixPath(k).name == "level.dat"]
        if vault.INDEX not in names:
            c.check(
                levels, "No Java world found. Choose an archive containing level.dat."
            )
            c.check(
                len(levels) == 1
                and not any(
                    {"world_nether", "world_the_end"}.intersection(
                        PurePosixPath(k).parts
                    )
                    for k in names
                ),
                "Multiple worlds or split dimensions. Choose a single world or an ORYON full backup.",
            )
        plan = {
            "bytes": sum(names.values()),
            "full": vault.INDEX in names,
            "level": next(iter(levels), ""),
        }
    details = (source, stamp)
    if plan["full"]:
        c.check(zipfile.is_zipfile(source), "Select an ORYON full ZIP.")
        vault.verify(source)
        c.check(names.get("instance.json", 65537) <= 65536, "Invalid server profile.")
        with zipfile.ZipFile(source) as z:
            cfg = json.loads(z.read("instance.json"))
        c.check(isinstance(cfg, dict), "Invalid server profile.")
        port = cfg.get("port")
        result = Backup(
            *details,
            "ORYON full server",
            len(rows) - 1,
            plan["bytes"],
            port=port if type(port) is int and 1024 <= port <= 65535 else 0,
        )
    else:
        level = plan["level"]
        root = PurePosixPath(level).parent
        base = root.parent
        props = (base / "server.properties").as_posix()
        args = (
            [
                k
                for k in names
                if re.fullmatch(
                    r"libraries/net/(neoforged/neoforge|minecraftforge/forge)/[\w.+-]+/unix_args\.txt",
                    str(PurePosixPath(k).relative_to(base)),
                )
            ]
            if all(PurePosixPath(k).is_relative_to(base) for k in names)
            else []
        )
        if root.name == "world" and props in names and len(args) == 1:
            result = Backup(
                *details,
                "Modded server",
                len(rows),
                plan["bytes"],
                level,
                str(base),
                str(PurePosixPath(args[0]).relative_to(base)),
            )
        else:
            c.check(
                props not in names and "server.properties" not in names,
                "This server layout needs a full ORYON ZIP. To import only its world, archive the world folder separately.",
            )
            result = Backup(*details, "Java world", len(rows), plan["bytes"], level)
    result.unchanged()
    return result
