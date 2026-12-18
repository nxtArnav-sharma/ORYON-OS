"""Small on-demand HTTPS client. No telemetry, accounts or resident update process."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
import urllib.request as http
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit

from . import VERSION
from . import core as c

REPO = "nxtArnav-sharma/ORYON-OS"
AGENT = f"oryon/{VERSION} (https://github.com/{REPO})"
MOD = "https://api.modrinth.com/v2"
CURSE = "https://api.curseforge.com/v1"
FAB = "https://meta.fabricmc.net/v2/versions"


class HTTPSRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        c.check(newurl.startswith("https://"), "Refusing an insecure redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, token=None):
    c.check(url.startswith("https://"), "HTTPS required.")
    req = http.Request(url, headers={"User-Agent": AGENT})
    if token:
        c.check(
            url.startswith((MOD + "/", CURSE + "/")), "Invalid credential destination."
        )
        req.add_unredirected_header(
            "Authorization" if url.startswith(MOD) else "x-api-key", token
        )
    return http.build_opener(HTTPSRedirect).open(req, timeout=25)


def get(url, token=None):
    with fetch(url, token) as response:
        return json.load(response)


def download(url, output, algorithm=None, digest=None):
    c.check(not output.exists(), "File already exists.")
    h = hashlib.new(algorithm or "sha256")
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        f = c.Path(temp) / "download"
        with fetch(url) as r, f.open("wb") as w:
            while chunk := r.read(256 * 1024):
                h.update(chunk)
                w.write(chunk)
            c.check(
                w.tell() and w.tell() == int(r.headers.get("Content-Length", w.tell())),
                "Incomplete file.",
            )
        if algorithm:
            c.check(h.hexdigest() == digest.lower(), "Download checksum mismatch.")
        os.link(f, output)


def resolve(software, version):
    v = quote(version, safe="")
    if software in ("Vanilla", "Snapshots"):
        manifest = get(
            "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
        )
        kind = "release" if software == "Vanilla" else "snapshot"
        item = next(
            (
                x
                for x in manifest["versions"]
                if x["id"] == version and x["type"] == kind
            ),
            None,
        )
        c.check(item, "No matching Mojang version.")
        f = get(item["url"])["downloads"]["server"]
        return f["url"], "sha1", f["sha1"]
    if software in ("Paper", "Folia"):
        items = get(
            f"https://fill.papermc.io/v3/projects/{software.lower()}/versions/{v}/builds"
        )
        item = next((x for x in items if x["channel"] == "STABLE"), None)
        c.check(item, "No stable build. Supply a trusted executable JAR.")
        f = item["downloads"]["server:default"]
        return f["url"], "sha256", f["checksums"]["sha256"]
    if software == "Fabric":
        loader = next(
            i["loader"]["version"]
            for i in get(f"{FAB}/loader/{v}")
            if i["loader"]["stable"]
        )
        tool = next(i["version"] for i in get(FAB + "/installer") if i["stable"])
        return f"{FAB}/loader/{v}/{loader}/{tool}/server/jar", None, None
    if software == "Purpur":
        base = "https://api.purpurmc.org/v2/purpur/" + v
        info = get(base + "/latest")
        return base + "/" + info["build"] + "/download", "md5", info["md5"]
    raise ValueError("Supply a runnable server JAR. Installer JARs are not launchers.")


def loader_url(software, v):
    if software == "Forge":
        promos = get(
            "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
        )["promos"]
        release = promos.get(v + "-recommended") or promos.get(v + "-latest")
        c.check(release and re.fullmatch(r"[\d.]+", release), "Unknown Forge build.")
        build = v + "-" + release
        base = "https://maven.minecraftforge.net/net/minecraftforge/forge/"
        return f"{base}{build}/forge-{build}-installer.jar", "sha1"
    match = re.fullmatch(r"1\.(\d+)\.(\d+)", v)
    c.check(match, "Use a supported NeoForge 1.x.y release.")
    versions = get(
        "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"
    )["versions"]
    prefix = ".".join(match.groups()) + "."
    options = [
        i for i in versions if i.startswith(prefix) and i[len(prefix) :].isdigit()
    ]
    c.check(options, "No stable NeoForge build for this version.")
    build = max(options, key=lambda i: int(i[len(prefix) :]))
    return (
        f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{build}/neoforge-{build}-installer.jar",
        "sha256",
    )


@c.exclusive
def install(name):
    cfg = c.config(name)
    c.check(not c.launcher(name), "A launcher is already installed.")
    if cfg["software"] in ("Forge", "NeoForge"):
        c.stopped(name)
        root = c.path(name)
        game = root / "game"
        url, alg = loader_url(cfg["software"], cfg["version"])
        digest = fetch(url + "." + alg).read(128).decode().split()[0]
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            installer = c.Path(tmp).resolve() / "installer.jar"
            download(url, installer, alg, digest)
            with (root / "installer.log").open("w") as log:
                subprocess.run(
                    ["java", "-jar", str(installer), "--installServer"],
                    cwd=game,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                    timeout=1200,
                )
        files = list(game.glob("libraries/net/*/*/*/unix_args.txt"))
        c.check(len(files) == 1, "Expected a modern loader. See installer.log.")
        (root / "java-args").write_text(files[0].relative_to(game).as_posix())
        c.launcher(name)
        return
    url, alg, digest = resolve(cfg["software"], cfg["version"])
    download(url, c.path(name) / "game/server.jar", alg, digest)


def update():
    try:
        latest = get(f"https://api.github.com/repos/{REPO}/releases/latest")
    except HTTPError as exc:
        if exc.code == 404:
            return ""
        raise
    tag = latest["tag_name"].removeprefix("v")
    c.check(re.fullmatch(r"\d+\.\d+\.\d+", tag), "Unknown release format.")
    if tuple(map(int, tag.split("."))) > tuple(map(int, VERSION.split("."))):
        return f"https://github.com/{REPO}/releases/latest"
    return ""


def credential(provider, value=None):
    import keyring

    c.check(provider in c.PROVIDERS, "Unknown provider.")
    if value is None:
        return keyring.get_password("oryon", provider)
    if value:
        if provider == "Modrinth":
            get(MOD + "/user", value)
        else:
            get(CURSE + "/games/432", value)
        keyring.set_password("oryon", provider, value)
    elif keyring.get_password("oryon", provider):
        keyring.delete_password("oryon", provider)


def search(name, query, provider):
    cfg = c.config(name)
    loader = cfg["software"].lower()
    version = cfg["version"]
    if loader == "craftbukkit":
        loader = "bukkit"
    c.check(
        loader not in ("vanilla", "snapshots"),
        "Choose a server with mod or plugin support.",
    )
    if provider == "CurseForge":
        raise ValueError("CurseForge downloads are pending provider approval.")
    facets = [
        ["versions:" + version],
        ["categories:" + loader],
        ["server_side:required", "server_side:optional"],
    ]
    url = (
        MOD
        + "/search?"
        + urlencode(dict(query=query, facets=json.dumps(facets), limit=12))
    )
    return [(i["title"], i["project_id"]) for i in get(url)["hits"]]


@c.exclusive
def mod(name, project):
    cfg = c.config(name)
    loader = cfg["software"].lower()
    if loader == "craftbukkit":
        loader = "bukkit"
    query = urlencode(
        dict(loaders=json.dumps([loader]), game_versions=json.dumps([cfg["version"]]))
    )
    items = get(MOD + "/project/" + quote(project, safe="") + "/version?" + query)
    item = next((x for x in items if x["version_type"] == "release"), None)
    c.check(item, "No matching stable release.")
    c.check(
        not any(d["dependency_type"] == "required" for d in item["dependencies"]),
        "Required dependencies detected. Automatic resolution is pending.",
    )
    file = next((f for f in item["files"] if f["primary"]), item["files"][0])
    filename = file["filename"]
    c.check(
        re.fullmatch(r"[\w.+ -]+\.jar", filename)
        and urlsplit(file["url"]).hostname == "cdn.modrinth.com",
        "Only Modrinth-hosted JAR files are supported.",
    )
    folder = "mods" if loader in ("fabric", "forge", "neoforge", "quilt") else "plugins"
    dest = c.path(name) / "game" / folder
    c.check(not dest.is_symlink(), "Linked folders are unsupported.")
    dest.mkdir(exist_ok=True)
    c.stopped(name)
    download(file["url"], dest / filename, "sha512", file["hashes"]["sha512"])
    return filename
