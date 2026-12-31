"""Install the dedicated-server subset of a trusted Modrinth pack into a stopped profile."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.request import Request, build_opener

from . import core as c
from . import network, vault, worlds

LOADER = {
    "NeoForge": "neoforge",
    "Forge": "forge",
    "Fabric": "fabric-loader",
    "Quilt": "quilt-loader",
}
LIMIT = 4 * 1024**3
ALLOWED = {
    "mods",
    "config",
    "defaultconfigs",
    "scripts",
    "kubejs",
    "resources",
    "global_packs",
    "resourcepacks",
    "datapacks",
    "openloader",
    "patchouli_books",
}


@dataclass(frozen=True)
class Review:
    source: Path
    digest: str
    loader: str
    required: int
    optional: int
    skipped: int
    size: int


def _cdn(url):
    return (
        isinstance(url, str)
        and len(url) <= 2048
        and re.fullmatch(
            r"https://cdn\.modrinth\.com/data/[A-Za-z0-9_-]+/versions/[A-Za-z0-9_-]+/[-A-Za-z0-9.+_%!~()@\[\],]+",
            url,
        )
        and not url.endswith(("/.", "/.."))
    )


class _Redirect(network.HTTPSRedirect):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        c.check(_cdn(newurl), "Pack download redirected away from the Modrinth CDN.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url, path, size, digest):
    request = Request(url, headers={"User-Agent": network.AGENT})
    with build_opener(_Redirect).open(request, timeout=25) as r, path.open("xb") as out:
        h = hashlib.sha512()
        while chunk := r.read(256 * 1024):
            c.check(out.tell() + len(chunk) <= size, "Mod exceeds declared size.")
            h.update(chunk)
            out.write(chunk)
        c.check(
            out.tell() == size and h.hexdigest() == digest,
            "Mod checksum or size mismatch.",
        )


def _relative(key):
    c.check(isinstance(key, str), "Invalid pack path.")
    path = worlds._member(key, True)
    c.check(
        path.as_posix() == key
        and all(len(p.encode()) <= 255 and p == p.rstrip(" .") for p in path.parts),
        "Invalid pack path.",
    )
    return path


def _plan(name, z):
    members, _ = worlds.zip_index(z, LIMIT, True)
    index = "modrinth.index.json"
    c.check(
        index in z.namelist() and z.getinfo(index).file_size <= 8 * 1024**2,
        "Missing or oversized Modrinth manifest.",
    )
    doc = json.loads(z.read(index))
    cfg = c.config(name)
    c.check(
        isinstance(doc, dict)
        and doc.get("formatVersion") == 1
        and doc.get("game") == "minecraft",
        "Choose a Minecraft .mrpack v1.",
    )
    deps = doc.get("dependencies")
    c.check(
        isinstance(deps, dict) and deps.get("minecraft") == cfg["version"],
        "The pack needs a different Minecraft version.",
    )
    loader = LOADER.get(cfg["software"])
    c.check(
        set(deps) == ({"minecraft", loader} if loader else {"minecraft"}),
        "Server loader does not match the pack.",
    )
    build = deps.get(loader, "")
    if loader:
        c.check(
            isinstance(build, str) and re.fullmatch(r"[\w.+-]{1,80}", build),
            "Invalid loader version.",
        )
        if (c.path(name) / "java-args").is_file():
            args = c.launcher(name)
            current = Path(args[0]).parent.name.removeprefix(cfg["version"] + "-")
            c.check(
                current == build,
                "This pack requires " + cfg["software"] + " " + build + ".",
            )
    records = doc.get("files")
    c.check(isinstance(records, list) and len(records) <= 3000, "Invalid file list.")
    plan = {}
    skipped = 0
    for entry in records:
        c.check(isinstance(entry, dict), "Invalid pack entry.")
        path = _relative(entry.get("path"))
        env = entry.get("env", {})
        c.check(isinstance(env, dict), "Invalid server support.")
        support = env.get("server", "required")
        c.check(
            support in ("required", "optional", "unsupported"),
            "Unknown server support.",
        )
        if support == "unsupported":
            skipped += 1
            continue
        downloads = entry.get("downloads")
        hashes = entry.get("hashes")
        c.check(
            isinstance(downloads, list) and isinstance(hashes, dict),
            "Missing download information.",
        )
        url = next((u for u in downloads if _cdn(u)), None)
        digest = hashes.get("sha512")
        size = entry.get("fileSize")
        c.check(
            url
            and isinstance(digest, str)
            and re.fullmatch("[a-fA-F0-9]{128}", digest),
            "Require a Modrinth CDN download with SHA-512 for " + str(path),
        )
        c.check(type(size) is int and 0 < size <= 512 * 1024**2, "Invalid mod size.")
        c.check(path not in plan, "Duplicate pack file.")
        plan[path] = (url, size, digest.lower(), support == "optional")
    # The server layer takes precedence over the common layer.
    for prefix in ("overrides/", "server-overrides/"):
        for member in members:
            if member.filename.startswith(prefix):
                path = _relative(member.filename[len(prefix) :])
                plan[path] = (member, member.file_size, None, False)
    seen = set()
    for path in sorted(plan):
        c.check(
            len(path.parts) > 1 and path.parts[0] in ALLOWED,
            "Pack targets a protected or unsupported path: " + str(path),
        )
        c.check(
            path.parts[0] != "mods" or path.suffix.lower() == ".jar",
            "Expected JAR in mods.",
        )
        c.check(
            all(p.as_posix().casefold() not in seen for p in (path, *path.parents)),
            "Conflicting pack paths.",
        )
        seen.add(path.as_posix().casefold())
    size = sum(v[1] for v in plan.values())
    c.check(plan and size <= LIMIT, "Pack is empty or exceeds 4 GiB.")
    optional = sum(v[3] for v in plan.values())
    return (
        plan,
        f"{cfg['software']} {build}".strip(),
        len(plan) - optional,
        optional,
        skipped,
        size,
    )


def _source(name, source):
    c.stopped(name)
    c.check(
        not source.is_symlink()
        and source.is_file()
        and source.suffix.lower() == ".mrpack"
        and source.stat().st_size <= LIMIT,
        "Select a regular .mrpack under 4 GiB.",
    )
    return source.open("rb")


def _validate(name, source, stream, z):
    plan, *details = _plan(name, z)
    stream.seek(0)
    return Review(
        source, hashlib.file_digest(stream, "sha256").hexdigest(), *details
    ), plan


def inspect(name, source):
    source = Path(source)
    with _source(name, source) as stream, zipfile.ZipFile(stream) as z:
        return _validate(name, source, stream, z)[0]


@c.exclusive
def install(name, review, optional=False):
    root = c.path(name)
    source = review.source
    with (
        _source(name, source) as stream,
        zipfile.ZipFile(stream) as z,
        tempfile.TemporaryDirectory(dir=root) as tmp,
    ):
        current, plan = _validate(name, source, stream, z)
        c.check(current == review, "Pack changed. Review it again.")
        game = root / "game"
        selected = [p for p, v in plan.items() if optional or not v[3]]
        c.check(selected, "No server files selected.")
        c.check(
            shutil.disk_usage(root).free > worlds.RESERVE + current.size,
            "Not enough space for this pack.",
        )
        for p in selected:
            dest = game / p
            c.check(
                all(not d.is_symlink() for d in [dest, *dest.parents])
                and not dest.exists(),
                "Pack conflicts with an existing file: " + str(p),
            )
        for p in selected:
            item, size, digest, _ = plan[p]
            out = Path(tmp) / p
            out.parent.mkdir(parents=True, exist_ok=True)
            if digest:
                _download(item, out, size, digest)
            else:
                with z.open(item) as src, out.open("xb") as target:
                    shutil.copyfileobj(src, target)
            if p.parts[0] == "mods":
                c.check(zipfile.is_zipfile(out), "Invalid mod JAR.")
        backup = vault._snapshot(name, kind="before-modpack")
        c.stopped(name)
        linked = []
        made = []
        try:
            for p in selected:
                dest = game / p
                for parent in reversed(p.parents):
                    folder = game / parent
                    c.check(not folder.is_symlink(), "Linked pack destination.")
                    if not folder.exists():
                        folder.mkdir()
                        made.append(folder)
                os.link(Path(tmp) / p, dest)
                linked.append(dest)
        except Exception:
            for dest in reversed(linked):
                if dest.exists() and dest.samefile(Path(tmp) / dest.relative_to(game)):
                    dest.unlink()
            for folder in reversed(made):
                try:
                    folder.rmdir()
                except OSError:
                    pass
            raise
    return backup
