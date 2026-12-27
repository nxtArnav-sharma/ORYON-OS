"""Stopped-server world slots, copy-on-write edits and on-demand Java statistics."""

import os
import re
import tempfile
import time
import zipfile
from pathlib import Path

from . import core as c
from . import vault


def slots(name):
    base = c.path(name) / "worlds"
    return sorted(
        p.name
        for p in base.glob("*")
        if p.is_dir() and not p.is_symlink() and (p / "world/level.dat").is_file()
    )


@c.exclusive
def switch(name, save_as, load="", seed=""):
    c.stopped(name)
    root = c.path(name)
    game = root / "game"
    store = root / "worlds"
    c.check(
        not store.is_symlink() and not game.is_symlink(),
        "Linked directories are unsupported.",
    )
    c.check(
        re.fullmatch(r"[A-Za-z0-9_-]{1,40}", save_as),
        "Choose a slot name using letters, numbers, hyphens or underscores.",
    )
    c.check(not load or load in slots(name), "Unknown world slot.")
    c.check(re.fullmatch("[A-Za-z0-9 _-]{0,64}", seed), "Use a numeric or plain seed.")
    dest = store / save_as
    c.check(not dest.exists() and not dest.is_symlink(), "Choose a new slot name.")
    props = game / "server.properties"
    text = props.read_text(encoding="latin1")
    c.check(
        "level-name=world" in text.splitlines(),
        "World switching requires the default world directory.",
    )
    c.check((game / "world/level.dat").is_file(), "Generate a world first.")
    backup = vault._snapshot(name, kind="before-switch")
    dest.mkdir(parents=True)
    moved = []
    try:
        for part in ("world", "world_nether", "world_the_end"):
            old = game / part
            if old.exists():
                old.rename(dest / part)
                moved.append((dest / part, old))
            if load:
                src = store / load / part
                c.check(not src.is_symlink(), "Linked dimension.")
                if src.exists():
                    src.rename(old)
                    moved.append((old, src))
        if not load:
            lines = [s for s in text.splitlines() if not s.startswith("level-seed=")]
            lines.append("level-seed=" + seed)
            with tempfile.NamedTemporaryFile(dir=game, delete=False) as f:
                f.write(("\n".join(lines) + "\n").encode("latin1"))
            os.replace(f.name, props)
    except Exception:
        for src, dst in reversed(moved):
            src.rename(dst)
        dest.rmdir()
        raise
    if load:
        try:
            (store / load).rmdir()
        except OSError:
            pass
    return backup


def metric(name):
    root = c.path(name)
    log = root / "console.log"
    offset = log.stat().st_size if log.exists() else 0
    c.command(name, "tick query")
    c.command(name, "list")
    for _ in range(12):
        time.sleep(0.25)
        with log.open("rb") as f:
            f.seek(offset)
            data = f.read(65536).decode(errors="replace")
        if "Average time per tick:" in data and "players online" in data:
            break
    tick = re.search(r"Target tick rate: ([\d.]+)", data)
    ms = re.search(r"Average time per tick: ([\d.]+)ms", data)
    players = re.search(r"There are (\d+) of a max of (\d+) players online", data)
    info = []
    if tick:
        info.append(f"Target {tick[1]} TPS")
    if ms:
        info.append(f"{ms[1]} ms/tick")
        if float(ms[1]) > 50:
            info.append("Over 50 ms. Reduce simulation distance.")
    if players:
        info.append(f"{players[1]}/{players[2]} online")
    return (
        "    ·    ".join(info)
        or "No recognized response. Check the Console for version support."
    )


@c.exclusive
def upload(name, paths):
    c.stopped(name)
    kind = c.config(name)["software"]
    c.check(kind not in ("Vanilla", "Snapshots"), "Choose a mod or plugin loader.")
    folder = (
        c.path(name)
        / "game"
        / ("mods" if kind in ("Forge", "NeoForge", "Fabric", "Quilt") else "plugins")
    )
    c.check(
        not folder.is_symlink() and not folder.parent.is_symlink(), "Linked folder."
    )
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as td:
        pending = []
        for file in paths:
            source = Path(file)
            c.check(
                source.is_file()
                and source.suffix.lower() == ".jar"
                and zipfile.is_zipfile(source),
                "Expected trusted JAR archives.",
            )
            target = folder / source.name
            c.check(
                not target.exists() and not target.is_symlink(),
                "File exists. No changes made.",
            )
            stage = Path(td) / source.name
            with stage.open("xb") as out, source.open("rb") as inp:
                import shutil

                shutil.copyfileobj(inp, out)
            pending.append((stage, target))
        added = []
        try:
            for src, dst in pending:
                os.link(src, dst)
                added.append(dst)
        except Exception:
            for dst in added:
                dst.unlink()
            raise
    return len(added)
