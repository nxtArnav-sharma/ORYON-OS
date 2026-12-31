"""Optional loopback gateway. Server executables are only started by the existing service path."""

import base64
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from . import core as c, native, updates

MESSAGES = {
    "online": "Welcome to {name}",
    "offline": "&7{name} is sleeping\n&aJoin to wake the server",
    "starting": "&e{name} is starting\n&7Please reconnect in a moment",
    "maintenance": "&6Maintenance\n&7Please try again later",
}
COLORS = "000000 0000aa 00aa00 00aaaa aa0000 aa00aa ffaa00 aaaaaa 555555 5555ff 55ff55 55ffff ff5555 ff55ff ffff55 ffffff".split()


def rich(text):
    style = {}
    parts = []
    for token in re.split(r"([&§][0-9a-fklmnor])", text, flags=re.I):
        if not token:
            continue
        if re.fullmatch("[&§][0-9a-fklmnor]", token, re.I):
            key = token[1].lower()
            if key in "0123456789abcdef":
                style = {"color": "#" + COLORS[int(key, 16)]}
            elif key == "r":
                style = {}
            else:
                style[
                    dict(
                        k="obfuscated",
                        l="bold",
                        m="strikethrough",
                        n="underlined",
                        o="italic",
                    )[key]
                ] = True
        else:
            parts.append({"text": token, **style})
    return {"text": "", "extra": parts} if parts else {"text": ""}


def values(name):
    root = c.path(name)
    cfg = c.config(name)
    result = dict(
        enabled=False,
        port=next((i for i in range(25566, 65536) if i != cfg["port"]), 25564),
        wake=False,
        mode="normal",
        cooldown=90,
        idle=0,
        names=[],
        domain="",
        **{k + "_text": v.format(name=name) for k, v in MESSAGES.items()},
    )
    path = root / "gateway.json"
    if path.is_file():
        result.update(json.loads(path.read_text()))
    return result


def unit(name):
    c.path(name)
    return "oryon.lobby-" + name + ".service"


def running(name):
    return (
        subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", unit(name)], timeout=4
        ).returncode
        == 0
    )


def stop(name):
    if running(name):
        subprocess.run(
            ["systemctl", "--user", "stop", unit(name)], check=True, timeout=15
        )


def launch(name):
    exe = native.executable()
    package = getattr(__loader__, "archive", None)
    c.check(exe and package, "Install the signed Linux package to use the lobby.")
    root = c.path(name).resolve()
    subprocess.run(
        [
            "systemd-run",
            "--user",
            "--collect",
            "--quiet",
            "--expand-environment=no",
            "--unit=" + unit(name),
            "-p",
            "NoNewPrivileges=yes",
            "-p",
            "UMask=0077",
            "-p",
            "TasksMax=220",
            "-p",
            "MemoryMax=128M",
            str(exe),
            "gateway",
            str(root),
            sys.executable,
            str(Path(package).absolute()),
        ],
        check=True,
        timeout=8,
    )
    time.sleep(0.22)
    c.check(running(name), "Lobby failed to start. Check the port and user service.")


def restore():
    for name in c.names():
        try:
            if values(name)["enabled"] and not running(name):
                launch(name)
        except Exception as e:
            print("Lobby", name, e, file=sys.stderr)


def validate(name, data):
    cfg = c.config(name)
    c.check(data["mode"] in ("normal", "maintenance"), "Choose a lobby mode.")
    c.check(
        1024 <= data["port"] <= 65535
        and 10 <= data["cooldown"] <= 3600
        and 0 <= data["idle"] <= 1440,
        "Invalid port or timer.",
    )
    c.check(
        all(re.fullmatch(r"\w{1,16}", n, re.ASCII) for n in data["names"]),
        "Use comma-separated Java names.",
    )
    domain = data.get("domain", "")
    c.check(
        not domain
        or re.fullmatch(r"[a-zA-Z0-9._-]{1,253}(?::[0-9]{1,5})?", domain)
        and (":" not in domain or 1 <= int(domain.rsplit(":", 1)[1]) <= 65535),
        "Enter a hostname with an optional port.",
    )
    if data["enabled"]:
        for n in c.names():
            c.check(
                data["port"] != c.config(n)["port"],
                "That port belongs to a Minecraft server.",
            )
            if n != name:
                other = values(n)
                c.check(
                    not other["enabled"] or data["port"] != other["port"],
                    "That lobby port is in use.",
                )
        c.check(data["port"] != cfg["port"], "Choose a separate lobby port.")
    for key in MESSAGES:
        text = data[key + "_text"]
        c.check(
            0 < len(text) <= 512 and text.count("\n") <= 1,
            "Use one or two lines per message, up to 512 characters.",
        )
        data[key] = rich(text)
    data["version"] = cfg["version"]
    data["slots"] = int(c.options(name).get("max-players", 20))
    data.pop("icon", None)
    icon = c.path(name) / "game/server-icon.png"
    if icon.is_file() and not icon.is_symlink() and icon.stat().st_size <= 32768:
        data["icon"] = (
            "data:image/png;base64," + base64.b64encode(icon.read_bytes()).decode()
        )


def apply(name, data):
    validate(name, data)
    file = c.path(name) / "gateway.json"
    old = file.read_text() if file.is_file() else None
    previous = json.loads(old) if old else {}
    if not data["enabled"] and not previous.get("enabled"):
        updates.atomic(file, json.dumps(data))
        return
    stop(name)
    try:
        updates.atomic(file, json.dumps(data))
        if data["enabled"]:
            launch(name)
    except Exception:
        if old is not None:
            updates.atomic(file, old)
        else:
            file.unlink(missing_ok=True)
        if previous.get("enabled"):
            launch(name)
        raise


@c.exclusive
def wake(name):
    cfg = values(name)
    c.check(
        cfg["enabled"] and cfg["wake"] and cfg["mode"] == "normal", "Wake is disabled."
    )
    from .options import properties, read

    c.check(
        properties(read(name)).get("online-mode", "true") == "true",
        "Authentication must be enabled for automatic startup.",
    )
    if c.state(name) not in ("Running", "Starting"):
        c._start(name)


@c.exclusive
def hibernate(name):
    cfg = values(name)
    c.check(cfg["enabled"] and cfg["idle"] > 0, "Idle stop disabled.")
    if c.state(name) != "Running":
        return
    log = c.path(name) / "console.log"
    pos = log.stat().st_size
    c.command(name, "list")
    for _ in range(10):
        time.sleep(0.3)
        with log.open("rb") as f:
            f.seek(pos)
            data = f.read(65536).decode(errors="replace")
        # Never stop on unknown/localised output or a chat message containing this text.
        if re.search(
            r"(?m)Server thread/INFO\](?: \[[^\n]*?\])?: There are 0 of a max of \d+ players online",
            data,
        ):
            if " joined the game" not in data:
                c.stop_wait(name)
            return


def target(name):
    d = values(name)
    return "127.0.0.1:" + str(d["port"] if d["enabled"] else c.config(name)["port"])
