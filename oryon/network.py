"""Small on-demand HTTPS client. No telemetry, accounts or resident update process."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request as http
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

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


def _plan(software, version, data=None, experimental=False):
    """Send only public build metadata. Downloads and execution stay here."""
    return c.server_plan(
        "install",
        software=software,
        version=version,
        data=data,
        experimental=experimental,
    )


def resolve(software, version, experimental=False):
    v = quote(version, safe="")
    if software in ("Vanilla", "Snapshots"):
        manifest = get(
            "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
        )
        url = _plan(software, version, manifest["versions"])
        if url is None:
            kind = "release" if software == "Vanilla" else "snapshot"
            url = next(
                (
                    x["url"]
                    for x in manifest["versions"]
                    if x["id"] == version and x["type"] == kind
                ),
                None,
            )
        c.check(url, "No matching Mojang version.")
        f = get(url)["downloads"]["server"]
        return f["url"], "sha1", f["sha1"]
    if software in ("Paper", "Folia"):
        items = get(
            f"https://fill.papermc.io/v3/projects/{software.lower()}/versions/{v}/builds"
        )
        plan = _plan(software, version, items, experimental)
        if plan is not None:
            return tuple(plan)
        item = next((x for x in items if x["channel"] == "STABLE"), None)
        if not item and items and experimental:
            item = max(items, key=lambda x: x["id"])
        c.check(
            item,
            "No stable build. You can allow experimental builds or supply a trusted JAR.",
        )
        f = item["downloads"]["server:default"]
        return f["url"], "sha256", f["checksums"]["sha256"]
    if software == "Fabric":
        loaders = get(f"{FAB}/loader/{v}")
        installers = get(FAB + "/installer")
        plan = _plan(software, version, {"loaders": loaders, "installers": installers})
        if plan is not None:
            return tuple(plan)
        loader = next(
            (i["loader"]["version"] for i in loaders if i["loader"]["stable"]), None
        )
        tool = next((i["version"] for i in installers if i["stable"]), None)
        c.check(
            all(
                x and x not in (".", "..") and re.fullmatch(r"[A-Za-z0-9._+-]+", x)
                for x in (loader, tool)
            ),
            "No stable Fabric loader or installer.",
        )
        return f"{FAB}/loader/{v}/{loader}/{tool}/server/jar", None, None
    if software == "Purpur":
        base = "https://api.purpurmc.org/v2/purpur/" + v
        info = get(base + "/latest")
        plan = _plan(software, version, info)
        if plan is not None:
            return tuple(plan)
        build = str(info["build"])
        c.check(re.fullmatch("[0-9]+", build), "Unknown Purpur build.")
        return base + "/" + build + "/download", "md5", info["md5"]
    raise ValueError("Supply a runnable server JAR. Installer JARs are not launchers.")


def loader_url(software, v):
    if software == "Forge":
        promos = get(
            "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
        )["promos"]
        plan = _plan(software, v, promos)
        if plan is not None:
            return tuple(plan)
        release = promos.get(v + "-recommended") or promos.get(v + "-latest")
        c.check(
            release and re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", release),
            "Unknown Forge build.",
        )
        build = v + "-" + release
        base = "https://maven.minecraftforge.net/net/minecraftforge/forge/"
        return f"{base}{build}/forge-{build}-installer.jar", "sha1"
    match = re.fullmatch(r"1\.(\d+)\.(\d+)", v)
    c.check(match, "Use a supported NeoForge 1.x.y release.")
    versions = get(
        "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"
    )["versions"]
    plan = _plan(software, v, versions)
    if plan is not None:
        return tuple(plan)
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
def install(name, experimental=False):
    cfg = c.config(name)
    c.check(not c.launcher(name), "A launcher is already installed.")
    c.stopped(name)
    install_into(c.path(name), cfg, experimental)
    c.check(c.launcher(name), "Missing launcher.")


def install_into(root, cfg, experimental=False):
    if cfg["software"] in ("Quilt", "Spigot", "CraftBukkit"):
        return build_server(root, cfg)
    if cfg["software"] in ("Forge", "NeoForge"):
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
        return
    url, alg, digest = resolve(cfg["software"], cfg["version"], experimental)
    download(url, root / "game/server.jar", alg, digest)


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


def search(name, query, provider, kind="Automatic"):
    cfg = c.config(name)
    loader = cfg["software"].lower()
    version = cfg["version"]
    if loader == "craftbukkit":
        loader = "bukkit"
    if kind == "Datapacks":
        loader = "datapack"
    c.check(
        loader not in ("vanilla", "snapshots"),
        "Choose a server with mod or plugin support.",
    )
    if provider == "CurseForge":
        from . import curseforge

        return curseforge.search(name, query)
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


def build_server(root, cfg):
    root = root.resolve()
    kind = cfg["software"]
    version = cfg["version"]
    args = _plan(kind, version)
    if args is None:
        c.check(
            re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}", version),
            "Select a release version.",
        )
        args = (
            ["install", "server", version, "--download-server"]
            if kind == "Quilt"
            else ["--rev", version, "--compile", kind.upper(), "--nogui"]
        )
    game = root / "game"
    with tempfile.TemporaryDirectory(dir=root) as folder:
        work = c.Path(folder)
        tool = work / "installer.jar"
        if kind == "Quilt":
            installer = get("https://meta.quiltmc.org/v3/versions/installer")[0]
            download(installer["url"], tool, "sha256", installer["hashes"]["sha256"])
        else:
            c.check(
                shutil.which("git") and shutil.which("javac"),
                "BuildTools requires Git and a compatible JDK.",
            )
            c.check(
                shutil.disk_usage(root).free > 3 * 1024**3,
                "BuildTools needs 3 GiB of free staging space.",
            )
            download(
                "https://hub.spigotmc.org/jenkins/job/BuildTools/lastSuccessfulBuild/artifact/target/BuildTools.jar",
                tool,
                "sha256",
                "6b3bf3238be93f5fbb34312cf3451e749247689aa1936d705c4531b5533e5a5f",
            )
        with (root / "installer.log").open("w") as log:
            result = subprocess.run(
                ["java", "-jar", str(tool), *args],
                cwd=work,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=3600,
                check=False,
            )
        c.check(
            result.returncode == 0,
            "Installer failed. See " + str(root / "installer.log"),
        )
        if kind == "Quilt":
            server = work / "server"
            c.check(
                (server / "quilt-server-launch.jar").is_file(),
                "Missing Quilt launcher.",
            )
            files = sorted(
                server.iterdir(), key=lambda f: f.name == "quilt-server-launch.jar"
            )
            c.check(
                all(not (game / f.name).exists() for f in files),
                "Conflicting Quilt files.",
            )
            for f in files:
                f.rename(game / f.name)
        else:
            jar = work / (kind.lower() + "-" + version + ".jar")
            c.check(jar.is_file(), "BuildTools produced no compatible server.")
            jar.rename(game / "server.jar")
