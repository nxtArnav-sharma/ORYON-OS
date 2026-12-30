"""CurseForge mod catalog. Use an approved key and only API-provided public downloads."""

import re
from urllib.parse import urlencode, urlsplit

from . import core as c
from . import network as net

LOADERS = {"Forge": 1, "Fabric": 4, "Quilt": 5, "NeoForge": 6}


def request(path, **params):
    token = net.credential("CurseForge")
    c.check(token, "Add an approved CurseForge API key in Server preferences.")
    return net.get(
        net.CURSE + path + ("?" + urlencode(params) if params else ""), token
    )["data"]


def filters(name):
    cfg = c.config(name)
    loader = LOADERS.get(cfg["software"])
    c.check(loader, "CurseForge mods require a supported mod loader.")
    return dict(gameVersion=cfg["version"], modLoaderType=loader)


def search(name, query):
    rows = request(
        "/mods/search",
        gameId=432,
        classId=6,
        searchFilter=query,
        pageSize=20,
        **filters(name),
    )
    return [
        (r["name"], f"cf-{int(r['id'])}")
        for r in rows
        if r.get("allowModDistribution") is True
    ]


def _select(rows, version, title):
    keys = ("isAvailable", "releaseType", "gameVersions", "hashes", "dependencies")
    candidates = [{k: r.get(k) for k in keys} for r in rows]
    plan = c.server_plan("curseforge", rows=candidates, game=version)
    if plan is not None:
        return rows[plan["row"]], plan["sha1"], plan["required"], plan["conflicts"]
    f = next(
        (
            row
            for row in rows
            if row.get("isAvailable") is True
            and row["releaseType"] == 1
            and version in row["gameVersions"]
        ),
        None,
    )
    c.check(f, "No compatible release for " + title)
    digest = next((h["value"] for h in f["hashes"] if h["algo"] == 1), "")
    c.check(re.fullmatch("[a-fA-F0-9]{40}", digest), "No provider checksum.")
    required = [
        f"cf-{int(d['modId'])}" for d in f["dependencies"] if d["relationType"] == 3
    ]
    conflicts = [
        f"cf-{int(d['modId'])}" for d in f["dependencies"] if d["relationType"] == 5
    ]
    return f, digest, required, conflicts


def plan(name, project, existing):
    args = filters(name)
    staged = {}
    conflicts = set()

    def add(pid):
        if pid in staged:
            return
        c.check(
            len(staged) < 64 and re.fullmatch(r"cf-[0-9]+", pid),
            "Invalid dependency or too many files.",
        )
        endpoint = "/mods/" + pid[3:]
        mod = request(endpoint)
        c.check(
            mod["gameId"] == 432
            and mod["classId"] == 6
            and mod.get("allowModDistribution") is True,
            "Distribution unavailable for " + pid,
        )
        rows = request(endpoint + "/files", pageSize=50, **args)
        f, digest, req, blocked = _select(rows, args["gameVersion"], mod["name"])
        conflicts.update(blocked)
        url = f.get("downloadUrl") or ""
        host = urlsplit(url).hostname or ""
        c.check(
            url.startswith("https://")
            and host.endswith(".forgecdn.net")
            and re.fullmatch(r"[\w.+() \[\]-]+\.jar", f["fileName"]),
            "Provider download unavailable.",
        )
        staged[pid] = {
            "name": mod["name"],
            "version": f["displayName"],
            "id": str(f["id"]),
            "folder": "mods",
            "requires": req,
            "file": {"filename": f["fileName"], "url": url, "hashes": {"sha1": digest}},
        }
        for dep in req:
            add(dep)

    add(project)
    c.check(
        not conflicts.intersection(set(existing) | set(staged)),
        "Incompatible CurseForge project.",
    )
    return staged
