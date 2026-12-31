"""Local single-owner storage. The GUI is optional and never owns the Java process."""

import json
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

HOME = Path(os.environ.get("ORYON_HOME", Path.home() / ".local/share/oryon"))
SERVERS = HOME / "servers"
BACKUPS = HOME / "backups"
TYPES = (
    "Forge",
    "NeoForge",
    "Fabric",
    "Quilt",
    "CraftBukkit",
    "Spigot",
    "Paper",
    "Purpur",
    "Folia",
    "Vanilla",
    "Snapshots",
)
PROVIDERS = ("Modrinth", "CurseForge")
OPTIONS = {
    "gamemode": ("survival", "creative", "adventure", "spectator"),
    "difficulty": ("easy", "normal", "hard", "peaceful"),
    "max-players": (20, 1, 1000),
    "view-distance": (10, 2, 32),
    "simulation-distance": (10, 3, 32),
    "white-list": ("false", "true"),
    "allow-flight": ("false", "true"),
    "spawn-protection": (16, 0, 1024),
    "force-gamemode": ("false", "true"),
    "hardcore": ("false", "true"),
    "generate-structures": ("true", "false"),
    "pvp": ("true", "false"),
    "allow-nether": ("true", "false"),
    "spawn-animals": ("true", "false"),
    "spawn-monsters": ("true", "false"),
    "spawn-npcs": ("true", "false"),
    "enable-command-block": ("false", "true"),
    "require-resource-pack": ("false", "true"),
    "enforce-whitelist": ("false", "true"),
    "player-idle-timeout": (0, 0, 1440),
    "max-world-size": (29999984, 1, 29999984),
    "max-tick-time": (60000, 0, 3600000),
    "network-compression-threshold": (256, 0, 65535),
}


def server_plan(operation, **payload):
    """The engine reports rejected plans explicitly. Only unavailable work falls back."""
    from . import native

    result = native.request("server", operation, payload)
    if isinstance(result, dict) and "error" in result:
        raise ValueError(result["error"])
    return result


def options(name):
    fields = (
        (path(name) / "game/server.properties")
        .read_text(encoding="latin1")
        .splitlines()
    )
    return {
        k.strip(): v.strip()
        for k, sep, v in (s.partition("=") for s in fields)
        if sep and k.strip() in OPTIONS
    }


def moderate(name, action, player):
    line = server_plan("moderate", action=action, player=player)
    if line is None:
        check(
            action
            in (
                "kick",
                "ban",
                "pardon",
                "op",
                "deop",
                "whitelist add",
                "whitelist remove",
            ),
            "Unknown action.",
        )
        check(
            re.fullmatch(r"[A-Za-z0-9_]{1,16}", player),
            "Enter a valid Java player name.",
        )
        line = action + " " + player
    command(name, line)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def path(name):
    check(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name),
        "Use 1–48 letters, digits, hyphens or underscores.",
    )
    p = SERVERS / name
    check(not p.is_symlink(), "Linked server directories are unsupported.")
    return p


def config(name):
    return json.loads((path(name) / "instance.json").read_text(encoding="utf8"))


def names():
    return sorted(p.parent.name for p in SERVERS.glob("*/instance.json"))


def create(name, software, version, port, ram, jar=None):
    p = path(name)
    from . import lobby

    assigned = [config(n)["port"] for n in names()]
    assigned += [d["port"] for n in names() if (d := lobby.values(n))["enabled"]]
    instance = {"software": software, "version": version, "port": port, "ram": ram}
    plan = server_plan("profile", name=name, assigned=assigned, **instance)
    if plan is None:
        check(software in TYPES, "Unknown server software.")
        check(
            re.fullmatch(r"[A-Za-z0-9._+-]{1,48}", version)
            and version not in (".", ".."),
            "Enter a valid version.",
        )
        check(
            type(port) is int
            and type(ram) is int
            and 1024 <= port <= 65535
            and 512 <= ram <= 65536,
            "Invalid port or RAM.",
        )
        check(port not in assigned, "Port already assigned.")
        properties = (
            f"server-port={port}\nonline-mode=true\nlevel-name=world\nmotd={name}\n"
        )
    else:
        instance, properties = plan["instance"], plan["properties"]
    p.mkdir(parents=True, mode=0o700)
    try:
        game = p / "game"
        game.mkdir()
        if jar:
            check(Path(jar).suffix.lower() == ".jar", "Choose a trusted server JAR.")
            shutil.copyfile(jar, game / "server.jar")
        (game / "server.properties").write_text(properties)
        (p / "instance.json").write_text(
            json.dumps(instance),
            encoding="utf8",
        )
    except Exception:
        shutil.rmtree(p)
        raise


def unit(name):
    path(name)
    return "oryon-" + name + ".service"


def state(name):
    from .native import ACTIVE

    if os.name != "posix" or not shutil.which("systemctl"):
        return "Unavailable"
    r = subprocess.run(
        ["systemctl", "--user", "is-active", unit(name)],
        capture_output=True,
        text=True,
        timeout=4,
    )
    return ACTIVE.get(r.stdout.strip(), "Unavailable")


def states(profiles=None):
    """One read-only D-Bus query for the whole list, with a portable fallback."""
    from . import native

    profiles = list(names() if profiles is None else profiles)
    if not profiles:
        return {}
    for name in profiles:
        path(name)
    snapshot = native.states()
    if snapshot is None:
        return {name: state(name) for name in profiles}
    return {name: snapshot.get(name, "Stopped") for name in profiles}


def stopped(name):
    check(
        state(name) in ("Stopped", "Failed"), "An idle Linux user service is required."
    )


@contextmanager
def server_lock(name):
    root = path(name)
    if os.name != "posix":
        # The Windows preview has no Linux user services or flock.
        check(root.is_dir(), "Server does not exist.")
        yield
        return
    import fcntl

    with (root / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Server already has an operation in progress.") from exc
        yield


def exclusive(fn):
    """Serialize starts, installs and restore operations across GUI and CLI."""

    @wraps(fn)
    def guarded(name, *args, **kwargs):
        with server_lock(name):
            return fn(name, *args, **kwargs)

    return guarded


def _option_lines(changes):
    check(changes.keys() <= OPTIONS.keys(), "Invalid option.")
    lines = server_plan("options", changes=list(changes.items()), schema=OPTIONS)
    if lines is not None:
        return lines
    for key, value in changes.items():
        spec = OPTIONS[key]
        if isinstance(spec[0], int):
            check(
                isinstance(value, str)
                and value.isascii()
                and value.isdecimal()
                and spec[1] <= int(value) <= spec[2],
                "Invalid number.",
            )
        else:
            check(value in spec, "Invalid option.")
    return [k + "=" + v for k, v in changes.items()]


@exclusive
def save_options(name, changes):
    stopped(name)
    target = path(name) / "game/server.properties"
    check(not target.is_symlink(), "Linked properties are unsupported.")
    edits = _option_lines(changes)
    lines = target.read_text(encoding="latin1").splitlines()
    keep = [s for s in lines if s.partition("=")[0].strip() not in changes]
    keep.extend(edits)
    temp = target.with_suffix(".oryon-tmp")
    with temp.open("x", encoding="latin1") as file:
        file.write("\n".join(keep) + "\n")
    temp.replace(target)


def launcher(name):
    root = path(name)
    if (root / "java-args").is_file():
        arg = (root / "java-args").read_text().strip()
        check(
            re.fullmatch(
                r"libraries/net/(minecraftforge/forge|neoforged/neoforge)/[\w.+-]+/unix_args.txt",
                arg,
            ),
            "Unknown loader launch file.",
        )
        check((root / "game" / arg).is_file(), "Missing loader arguments.")
        return ["@" + arg]
    if (root / "game/quilt-server-launch.jar").is_file():
        return ["-jar", "quilt-server-launch.jar"]
    if (root / "game/server.jar").is_file():
        return ["-jar", "server.jar"]
    return []


@exclusive
def start(name):
    _start(name)


@exclusive
def restart(name):
    stop_wait(name)
    _start(name)


def stop_wait(name):
    command(name, "stop")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if state(name) == "Stopped":
            return
        time.sleep(0.5)
    raise RuntimeError(
        "Shutdown did not complete cleanly. Check Console before starting again."
    )


def _start(name):
    stopped(name)
    game = path(name) / "game"
    cfg = config(name)
    from .host import headroom, java

    from .options import flags

    extra = flags(cfg.get("jvm", ""))
    if not any(
        x in extra for x in ("-XX:+UseG1GC", "-XX:+UseParallelGC", "-XX:+UseZGC")
    ):
        extra.append("-XX:+UseG1GC")
    if cfg.get("timezone"):
        extra.append("-Duser.timezone=" + cfg["timezone"])
    runtime = java(cfg)
    headroom(name, cfg)
    args = launcher(name)
    check(args, "Install server software first.")
    check(
        (game / "eula.txt").is_file()
        and "eula=true" in (game / "eula.txt").read_text().splitlines(),
        "Review and accept the Minecraft EULA first.",
    )
    log = path(name) / "console.log"
    check(not log.is_symlink(), "Invalid log file.")
    if log.exists() and log.stat().st_size > 8 * 1024**2:
        log.replace(path(name) / "console.previous.log")
    fifo = path(name) / "stdin"
    fifo.unlink(missing_ok=True)
    os.mkfifo(fifo, 0o600)
    subprocess.run(
        [
            "systemd-run",
            "--user",
            "--collect",
            "--expand-environment=no",
            "--unit=" + unit(name),
            "--working-directory=" + str(game),
            "-p",
            "TimeoutStopSec=120",
            "-p",
            "NoNewPrivileges=yes",
            "-p",
            "UMask=0077",
            "-p",
            "CPUWeight=" + str(int(cfg.get("weight", 100))),
            "-p",
            "Restart=" + ("on-failure" if cfg.get("recover") else "no"),
            "-p",
            "RestartSec=10",
            "-p",
            "StartLimitIntervalSec=300",
            "-p",
            "StartLimitBurst=3",
            *(
                ["-p", f"ExecStopPost=-/usr/local/bin/oryon server-exit {name}"]
                if Path("/usr/local/bin/oryon").is_file()
                and "ORYON_HOME" not in os.environ
                else []
            ),
            "/bin/sh",
            "-c",
            'exec "$@" nogui <>../stdin >>../console.log 2>&1',
            "oryon",
            runtime,
            "-Xms256M",
            f"-Xmx{cfg['ram']}M",
            "-XX:+ExitOnOutOfMemoryError",
            *extra,
            *args,
            *(["--forceUpgrade"] if (path(name) / "optimize").exists() else []),
            *(["--bonusChest"] if (path(name) / "bonus").exists() else []),
        ],
        check=True,
        timeout=10,
    )
    for marker in ("optimize", "bonus"):
        (path(name) / marker).unlink(missing_ok=True)


def command(name, line):
    check(state(name) == "Running", "Server is not running.")
    check(
        line.strip()
        and "\n" not in line
        and "\r" not in line
        and len(line.encode()) < 4096,
        "Enter one short command.",
    )
    fd = os.open(path(name) / "stdin", os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        os.write(fd, (line + "\n").encode())
    finally:
        os.close(fd)


def tail(name):
    p = path(name) / "console.log"
    if not p.is_file() or p.is_symlink():
        return ""
    with p.open("rb") as f:
        f.seek(max(0, p.stat().st_size - 32768))
        return f.read().decode("utf8", errors="replace")
