"""Resolve a server-specific Modrinth installation before touching live files."""

import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from . import core as c
from . import network as net


def loader(name):
    s = c.config(name)["software"].lower()
    return {"craftbukkit": "bukkit"}.get(s, s)


def _select(rows, pid, vid, game, modloader):
    keys = (
        "id",
        "project_id",
        "version_type",
        "game_versions",
        "loaders",
        "dependencies",
    )
    candidates = [
        {
            **{k: r.get(k) for k in keys},
            "files": [{"primary": f.get("primary")} for f in r.get("files", [])],
        }
        for r in rows
    ]
    plan = c.server_plan(
        "modrinth",
        rows=candidates,
        project=pid,
        version=vid,
        game=game,
        loader=modloader,
    )
    if plan is not None:
        item = rows[plan["row"]]
        return item, item["files"][plan["file"]], plan["required"], plan["conflicts"]
    item = next(
        (
            r
            for r in rows
            if (r["id"] == vid if vid else r["version_type"] == "release")
            and (pid is None or r["project_id"] == pid)
            and game in r["game_versions"]
            and modloader in r["loaders"]
        ),
        None,
    )
    c.check(item, "No compatible release for " + str(pid))
    c.check(item["files"], "No provider file.")
    file = next((f for f in item["files"] if f["primary"]), item["files"][0])
    required, conflicts = [], []
    for dep in item["dependencies"]:
        if dep["dependency_type"] == "incompatible":
            conflicts.append(dep["project_id"])
        elif dep["dependency_type"] == "required":
            c.check(
                dep["project_id"] or dep["version_id"], "Manual dependency required."
            )
            required.append((dep["project_id"], dep["version_id"]))
    return item, file, required, conflicts


def plan(name, project, kind="Automatic"):
    if project.startswith("cf-"):
        from . import curseforge

        return curseforge.plan(name, project, installed(name))
    game = c.config(name)["version"]
    modloader = loader(name)
    if kind == "Datapacks":
        modloader = "datapack"
    folder = (
        "world/datapacks"
        if modloader == "datapack"
        else (
            "mods"
            if modloader in ("forge", "neoforge", "fabric", "quilt")
            else "plugins"
        )
    )
    todo = {}
    incompatible = set()

    def add(pid, vid=None):
        c.check(len(todo) < 64, "Too many dependencies.")
        if pid in todo:
            c.check(
                not vid or todo[pid]["id"] == vid, "Conflicting dependency versions."
            )
            return pid
        if vid:
            items = [net.get(net.MOD + "/version/" + vid)]
        else:
            params = urlencode(
                {
                    "loaders": json.dumps([modloader]),
                    "game_versions": json.dumps([game]),
                }
            )
            items = net.get(net.MOD + "/project/" + pid + "/version?" + params)
        item, f, required, conflicts = _select(items, pid, vid, game, modloader)
        pid = item["project_id"]
        if pid in todo:
            c.check(todo[pid]["id"] == item["id"], "Conflicting dependencies.")
            return pid
        details = net.get(net.MOD + "/project/" + pid)
        c.check(
            details["server_side"] != "unsupported", "Client only: " + details["title"]
        )
        ext = "zip" if modloader == "datapack" else "jar"
        c.check(
            re.fullmatch(r"[\w.+() \[\]-]+\." + ext, f["filename"])
            and f["url"].startswith("https://")
            and urlsplit(f["url"]).hostname == "cdn.modrinth.com",
            "Unsupported download.",
        )
        todo[pid] = {
            "id": item["id"],
            "name": details["title"],
            "file": f,
            "folder": folder,
            "version": item["version_number"],
            "requires": [],
        }
        incompatible.update(conflicts)
        for dep_id, dep_version in required:
            todo[pid]["requires"].append(add(dep_id, dep_version))
        return pid

    add(project)
    c.check(
        not incompatible.intersection(set(todo) | set(installed(name))),
        "An incompatible project is installed or required.",
    )
    return todo


def installed(name):
    db = c.path(name) / "modrinth.json"
    return json.loads(db.read_text()) if db.exists() else {}


def target(name, item):
    parent = c.path(name) / "game"
    folder = item["folder"]
    c.check(folder in ("mods", "plugins", "world/datapacks"), "Invalid destination.")
    for d in folder.split("/"):
        parent = parent / d
        c.check(not parent.is_symlink(), "Linked folder.")
    file = item["file"]["filename"]
    c.check(
        Path(file).name == file and file.endswith((".jar", ".zip")), "Invalid filename."
    )
    return parent / file


@c.exclusive
def remove(name, pid):
    """Remove a managed file only if it still matches the last verified download."""
    c.stopped(name)
    records = installed(name)
    item = records.pop(pid)
    dependents = [v["name"] for v in records.values() if pid in v.get("requires", [])]
    c.check(not dependents, "Required by " + ", ".join(dependents))
    path = target(name, item)
    c.check(not path.is_symlink(), "Linked file.")
    if path.exists():
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha512").hexdigest()
        c.check(
            digest == item["file"]["hashes"]["sha512"], "Existing file was modified."
        )
    root = c.path(name)
    with tempfile.TemporaryDirectory(dir=root) as td:
        db = Path(td) / "index.json"
        db.write_text(json.dumps(records))
        backup = Path(td) / "original"
        if path.exists():
            path.rename(backup)
        try:
            db.replace(root / "modrinth.json")
        except Exception:
            if backup.exists():
                backup.rename(path)
            raise


@c.exclusive
def apply(name, items):
    c.stopped(name)
    root = c.path(name)
    records = installed(name)
    new = []
    old = []
    with tempfile.TemporaryDirectory(dir=root) as td:
        for pid, item in items.items():
            dest = target(name, item)
            file = item["file"]
            olditem = records.get(pid)
            if olditem:
                previous = target(name, olditem)
                if previous.exists():
                    c.check(not previous.is_symlink(), "Linked file.")
                    with previous.open("rb") as stream:
                        digest = hashlib.file_digest(stream, "sha512").hexdigest()
                    c.check(
                        digest == olditem["file"]["hashes"]["sha512"],
                        "Existing file was modified.",
                    )
                    if previous == dest and (
                        digest == file["hashes"].get("sha512")
                        or (pid.startswith("cf-") and item["id"] == olditem["id"])
                    ):
                        file["hashes"]["sha512"] = digest
                        records[pid] = item
                        continue
                    old.append(previous)
            c.check(
                not dest.is_symlink() and (not dest.exists() or dest in old),
                "Filename already in use.",
            )
            tmp = Path(td) / file["filename"]
            if pid.startswith("cf-"):
                net.download(file["url"], tmp, "sha1", file["hashes"]["sha1"])
                with tmp.open("rb") as stream:
                    file["hashes"]["sha512"] = hashlib.file_digest(
                        stream, "sha512"
                    ).hexdigest()
            else:
                net.download(file["url"], tmp, "sha512", file["hashes"]["sha512"])
            c.check(zipfile.is_zipfile(tmp), "Invalid content archive.")
            new.append((tmp, dest))
            records[pid] = item
        c.stopped(name)
        if old:
            from .vault import _snapshot

            _snapshot(name, kind="before-update")
        moved = []
        added = []
        try:
            for i, f in enumerate(old):
                backup = Path(td) / str(i)
                f.rename(backup)
                moved.append((backup, f))
            for src, dst in new:
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.link(src, dst)
                added.append(dst)
            db = Path(td) / "index.json"
            db.write_text(json.dumps(records))
            db.replace(root / "modrinth.json")
        except Exception:
            for dst in added:
                dst.unlink(missing_ok=True)
            for src, dst in moved:
                src.rename(dst)
            raise
    return len(new)
