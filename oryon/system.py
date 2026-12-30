"""Linux settings and package management, independent of Minecraft profiles."""

import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

SECTIONS = {
    "System": "settings",
    "Network": "network",
    "Sound": "volume-2",
    "Display": "monitor",
    "Appearance": "sliders-horizontal",
    "Accessibility": "users",
    "Power": "battery-full",
    "Storage": "hard-drive",
    "Updates": "circle-arrow-up",
}
APT = "/usr/bin/apt-get"
REFRESH = [
    APT,
    "-o",
    "Acquire::Languages=none",
    "-o",
    "Acquire::Retries=1",
    "--error-on=any",
    "update",
]
UPGRADE = [APT, "--no-remove", "upgrade"]


def live():
    return Path("/run/live/medium").is_dir() or Path("/lib/live/mount/medium").is_dir()


def persistent():
    # Check the active overlay, even when its configuration is readable only by root.
    if not live():
        return False
    try:
        mounts = Path("/proc/self/mounts").read_text().splitlines()
    except OSError:
        return False
    for line in mounts:
        dev, mount, fs, opts, *_ = line.split()
        if mount == "/" and fs == "overlay":
            return any(
                s.startswith(
                    (
                        "upperdir=/run/live/persistence/",
                        "upperdir=/lib/live/mount/persistence/",
                    )
                )
                for s in opts.split(",")
            )
    return False


def output(*cmd, timeout=3):
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        errors="replace",
        env={**os.environ, "LC_ALL": "C"},
        timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(
            (result.stderr.strip() or result.stdout.strip() or f"{cmd[0]} failed")[
                -900:
            ]
        )
    return result.stdout.strip()


def read(*cmd):
    try:
        return output(*cmd, timeout=2)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return ""


def parse_plan(text):
    lines = text.splitlines()
    packages = [line.split()[1] for line in lines if line.startswith("Inst ")]
    summary = next((line for line in lines if re.match(r"^\d+ upgraded,", line)), None)
    if not summary or any(line.startswith("Remv ") for line in lines):
        raise RuntimeError("Unable to verify the upgrade plan. Review APT in Terminal.")
    return datetime.now().strftime("%H:%M"), summary, packages


def check_packages():
    if not Path(APT).is_file():
        raise RuntimeError("Debian's APT service is unavailable.")
    output("/usr/bin/sudo", "-n", *REFRESH, timeout=240)
    return package_plan()


def package_plan():
    return parse_plan(output(APT, "--simulate", "--no-remove", "upgrade", timeout=60))


def sound():
    data = read("amixer", "get", "Master")
    level = re.search(r"\[(\d+)%\]", data)
    return (int(level.group(1)), "[off]" in data) if level else (None, False)


def network():
    from ipaddress import IPv4Address

    from . import native

    devices = read("nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device", "status")
    addresses = read("nmcli", "-g", "IP4.ADDRESS", "device", "show")
    result = native.request("device", "network", [devices, addresses], timeout=0.25)
    if (
        isinstance(result, list)
        and len(result) == 3
        and all(
            isinstance(lines, list) and all(isinstance(s, str) for s in lines)
            for lines in result[:2]
        )
        and type(result[2]) is bool
    ):
        return tuple(result)
    active = []
    wifi = False
    for line in devices.splitlines():
        fields = line.split(":")
        if len(fields) == 3 and fields[1] != "loopback":
            wifi |= fields[1] == "wifi"
            active.append("    ·    ".join(fields))
    ips = []
    for line in addresses.splitlines():
        try:
            address = IPv4Address(line.partition("/")[0])
        except ValueError:
            continue
        if not address.is_loopback:
            ips.append(str(address))
    return active, ips, wifi


def wifi_scan():
    """Keep network names display-only. Use validated BSSIDs for connections."""
    from . import native

    raw = output(
        "nmcli",
        "-t",
        "-e",
        "no",
        "-f",
        "IN-USE,SIGNAL,BSSID,SECURITY,SSID",
        "device",
        "wifi",
        "list",
        "--rescan",
        "yes",
        timeout=25,
    )
    rows = native.request("device", "wifi-scan", raw)
    if not isinstance(rows, list):
        rows = []
        for line in raw.split("\n"):
            fields = line.split(":", 9)
            if len(fields) != 10:
                continue
            marker, strength, *octets, security, ssid = fields
            if marker not in ("", "*") or not re.fullmatch("[0-9]{1,3}", strength):
                continue
            rows.append(
                [
                    marker == "*",
                    int(strength),
                    ssid,
                    security or "Open",
                    ":".join(octets),
                ]
            )
        rows.sort(reverse=True)
    return [
        tuple(row)
        for row in rows
        if isinstance(row, list)
        and len(row) == 5
        and type(row[0]) is bool
        and type(row[1]) is int
        and 0 <= row[1] <= 100
        and all(
            isinstance(field, str) and field and field.isprintable()
            for field in row[2:]
        )
        and re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", row[4])
    ]


def start_page():
    from importlib.resources import files

    from .updates import atomic

    root = Path.home() / ".local/share/oryon/browser"
    root.mkdir(parents=True, exist_ok=True)
    image = root / "afterglow.png"
    if not image.is_file():
        image.write_bytes(files("oryon").joinpath("assets", image.name).read_bytes())
    page = root / "index.html"
    atomic(
        page, files("oryon").joinpath("assets", "start.html").read_text(encoding="utf8")
    )
    return page.as_uri()


def launch_browser(url=None):
    if url is None:
        url = start_page()
    elif not url.startswith(("https://", "http://")):
        raise ValueError("Only web addresses can be opened here.")
    env = os.environ.copy()
    if shutil.which("falkon"):
        env.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
        cmd = ["falkon", url]
    elif shutil.which("firefox-esr"):
        cmd = ["firefox-esr", url]
    else:
        cmd = ["xdg-open", url]
    return subprocess.Popen(cmd, env=env, start_new_session=True)
