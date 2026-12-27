"""On-demand local hosting controls. No permanent desktop daemon."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import core as c
from . import updates


def major(version):
    parts = re.fullmatch(r"1\.(\d+)(?:\.(\d+))?", version)
    if parts:
        minor, patch = int(parts[1]), int(parts[2] or 0)
        if minor <= 16:
            return 8
        if minor == 17:
            return 16
        if (minor, patch) < (20, 5):
            return 17
        return 21
    if re.match(r"^2[6-9]\.", version):
        return 25
    return None


def runtimes():
    roots = list(Path("/usr/lib/jvm").glob("*"))
    default = shutil.which("java")
    if default:
        roots.append(Path(default).resolve().parent.parent)
    found = {}
    for root in roots:
        try:
            version = (root / "release").read_text()
            m = re.search(r'^JAVA_VERSION="(?:1\.)?(\d+)', version, re.M)
            binary = root / "bin/java"
            if m and os.access(binary, os.X_OK):
                found[int(m[1])] = str(binary.resolve())
        except OSError:
            continue
    return found


def java(cfg):
    available = runtimes()
    requested = cfg.get("java") or major(cfg["version"])
    if requested in available:
        return available[requested]
    if requested and (cfg.get("java") or not any(x >= requested for x in available)):
        raise ValueError(
            f"Install Java {requested} for this version or select a compatible runtime in Hosting."
        )
    binary = shutil.which("java")
    c.check(binary, "No working Java runtime found.")
    return binary


def available_mb():
    try:
        value = re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())
        return int(value[1]) // 1024 if value else None
    except OSError:
        return None


def headroom(name, cfg):
    free = available_mb()
    if free is not None:
        c.check(
            cfg["ram"] + 768 <= free,
            f"{name} needs {cfg['ram']} MiB heap plus 768 MiB free. {free} MiB available.",
        )


@c.exclusive
def tune(name, ram, weight, recover, runtime):
    c.stopped(name)
    c.check(512 <= ram <= 65536 and weight in (25, 100, 250), "Invalid resource limit.")
    c.check(not runtime or runtime in runtimes(), "Missing runtime.")
    cfg = c.config(name)
    cfg.update(ram=ram, weight=weight, recover=bool(recover), java=runtime)
    updates.atomic(c.path(name) / "instance.json", json.dumps(cfg))


def unit_dir():
    return Path.home() / ".config/systemd/user"


def schedule(name, hour, keep, login):
    c.config(name)
    c.check(hour in range(-1, 24) and 1 <= keep <= 365, "Invalid schedule.")
    c.check(
        (Path("/usr/local/bin/oryon")).is_file(), "Requires installed ORYON launcher."
    )
    folder = unit_dir()
    folder.mkdir(parents=True, exist_ok=True)
    timer = f"oryon-backup-{name}.timer"
    boot = f"oryon-login-{name}.service"
    service = timer.replace(".timer", ".service")

    def ctl(*args):
        p = subprocess.run(
            ["systemctl", "--user", *args], capture_output=True, text=True, timeout=30
        )
        c.check(p.returncode == 0, p.stderr.strip() or "Service operation failed.")

    if hour >= 0:
        updates.atomic(
            folder / service,
            f"[Service]\nType=oneshot\nTimeoutStartSec=infinity\nExecStart=/usr/local/bin/oryon maintenance {name} --keep {keep}\n",
        )
        updates.atomic(
            folder / timer,
            f"[Timer]\nOnCalendar=*-*-* {hour:02d}:00:00\nPersistent=false\n[Install]\nWantedBy=timers.target\n",
        )
    if login:
        updates.atomic(
            folder / boot,
            f"[Service]\nType=oneshot\nExecStart=/usr/local/bin/oryon start {name}\n[Install]\nWantedBy=default.target\n",
        )
    ctl("daemon-reload")
    if hour >= 0:
        ctl("enable", timer)
        ctl("restart", timer)
    elif (folder / timer).exists():
        ctl("disable", "--now", timer)
    if login:
        ctl("enable", boot)
    elif (folder / boot).exists():
        ctl("disable", boot)
    updates.atomic(
        c.path(name) / "schedule.json",
        json.dumps(dict(hour=hour, keep=keep, login=login)),
    )


def tasks(name):
    p = c.path(name) / "schedule.json"
    return (
        json.loads(p.read_text()) if p.is_file() else dict(hour=-1, keep=7, login=False)
    )


def dashboard():
    import select

    while True:
        print("\033[H\033[2J\033[1;36m  ORYON OS    /    HOSTING MODE\033[0m")
        print(
            f"\n  {time.strftime('%H:%M:%S')}    Available memory  {available_mb()} MiB\n"
        )
        for name in c.names():
            cfg = c.config(name)
            print(
                f"  {name:22} {c.state(name):12} {cfg['software']:12} {cfg['port']:6}   {cfg['ram']} MiB"
            )
        print("  " + "    ".join(health()))
        print("\n  Press Enter to return to the desktop.", flush=True)
        if select.select([sys.stdin], [], [], 10)[0]:
            return


def enter():
    c.check(
        os.environ.get("ORYON_SHELL") and shutil.which("foot"),
        "Requires the ORYON desktop.",
    )
    if os.getenv("ORYON_TTY") and os.getenv("LABWC_PID"):
        marker = Path(os.environ["XDG_RUNTIME_DIR"]) / "oryon-hosting"
        updates.atomic(marker, "1")
        try:
            subprocess.run(["labwc", "--exit"], check=True, timeout=10)
        except Exception:
            marker.unlink(missing_ok=True)
            raise
        return
    # Older images have no TTY supervisor. Release Qt and retain the compositor.
    os.execl(
        "/bin/sh",
        "sh",
        "-c",
        "foot --fullscreen /usr/local/bin/oryon dashboard; exec /usr/local/bin/oryon gui",
    )


def health():
    sensors = []
    for file in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            temp = float(file.read_text()) / 1000
            if 0 < temp < 150:
                sensors.append(
                    f"{(file.parent / 'type').read_text().strip()}  {temp:.0f} °C"
                )
        except (ValueError, OSError):
            pass
    for bat in Path("/sys/class/power_supply").glob("BAT*"):
        for prefix in ("energy", "charge"):
            try:
                full, design = [
                    int((bat / f"{prefix}_{k}").read_text())
                    for k in ("full", "full_design")
                ]
                if design:
                    sensors.append(f"{bat.name} capacity  {full / design:.0%}")
                break
            except (ValueError, OSError):
                pass
    return sensors


def critical():
    for battery in Path("/sys/class/power_supply").glob("BAT*"):
        try:
            if (battery / "status").read_text().strip() == "Discharging" and int(
                (battery / "capacity").read_text()
            ) <= 8:
                return True
        except (ValueError, OSError):
            continue
    return False


def protect():
    if not updates.flag("critical-stop") or not critical():
        return
    for n in c.names():
        if c.state(n) == "Running":
            try:
                c.exclusive(c.stop_wait)(n)
            except Exception as exc:
                print(f"{n} could not be stopped: {exc}", file=sys.stderr)


def guard(enabled):
    folder = unit_dir()
    folder.mkdir(parents=True, exist_ok=True)
    timer = "oryon-battery.timer"
    if enabled:
        updates.atomic(
            folder / "oryon-battery.service",
            "[Service]\nType=oneshot\nTimeoutStartSec=infinity\nExecStart=/usr/local/bin/oryon protect\n",
        )
        updates.atomic(
            folder / timer,
            "[Timer]\nOnStartupSec=60\nOnUnitInactiveSec=60\nAccuracySec=10\n[Install]\nWantedBy=timers.target\n",
        )
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, timeout=20)
    subprocess.run(
        ["systemctl", "--user", "enable" if enabled else "disable", "--now", timer],
        check=True,
        timeout=25,
    )
    updates.flag("critical-stop", enabled)
