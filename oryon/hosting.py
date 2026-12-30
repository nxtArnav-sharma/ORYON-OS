"""Local Java status and per-lock-session hosting safety. No GUI dependency."""

import json
import os
import socket
import stat
import subprocess
import time
from pathlib import Path

from . import core, events, updates

SYS = Path("/sys/class")


def _read(path):
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return ""


def temperatures():
    """Only trust known processor sensors, not arbitrary ACPI temperatures."""
    for directory in (SYS / "hwmon").glob("hwmon*"):
        if _read(directory / "name") not in {"coretemp", "k10temp", "zenpower"}:
            continue
        for path in directory.glob("temp*_input"):
            try:
                temp = int(_read(path)) / 1000
                limit = _read(path.with_name(path.name.replace("_input", "_crit")))
                if 0 < temp < 150:
                    yield temp, min(90, int(limit) / 1000 - 10) if limit else 90
            except ValueError:
                continue
    for directory in (SYS / "thermal").glob("thermal_zone*"):
        if _read(directory / "type") in {"x86_pkg_temp", "cpu-thermal", "cpu_thermal"}:
            try:
                temp = int(_read(directory / "temp")) / 1000
                if 0 < temp < 150:
                    yield temp, 90
            except ValueError:
                continue


def risk(starting=False):
    """Require AC, battery headroom, and a working CPU temperature sensor."""
    values = list(temperatures())
    if not values:
        return "guard", "No CPU temperature sensor available."
    if any(temp >= limit - (10 if starting else 0) for temp, limit in values):
        return "heat", "CPU temperature is too high for closed-lid hosting."
    supplies = list((SYS / "power_supply").glob("*"))
    if not any(
        _read(p / "type") in {"Mains", "USB", "USB_C", "USB_PD"}
        and _read(p / "online") == "1"
        for p in supplies
    ):
        return "guard", "Connect the laptop to AC power."
    for p in supplies:
        if not p.name.startswith("BAT") or _read(p / "present") == "0":
            continue
        try:
            if int(_read(p / "capacity")) < (20 if starting else 10):
                return "battery", "Battery charge is too low for closed-lid hosting."
        except ValueError:
            return "guard", "Battery charge is unknown."
        if _read(p / "status") not in {"Charging", "Full", "Not charging"}:
            return "guard", "The battery is discharging."
    return None


def _varint(read):
    value = 0
    for shift in range(0, 35, 7):
        byte = read(1)[0]
        value |= (byte & 127) << shift
        if byte < 128:
            return value
    raise ValueError("Invalid status packet")


def players(port):
    """Java Server List Ping over IPv4 loopback. Never store names or messages."""
    if type(port) is not int or not 1024 <= port <= 65535:
        return None
    until = time.monotonic() + 0.5
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5) as stream:
            # Status handshake (protocol -1), then empty status request.
            packet = (
                b"\0\xff\xff\xff\xff\x0f\x09localhost" + port.to_bytes(2, "big") + b"\1"
            )
            stream.sendall(bytes([len(packet)]) + packet + b"\1\0")

            def read(size):
                left = until - time.monotonic()
                if left <= 0:
                    raise TimeoutError()
                stream.settimeout(left)
                data = stream.recv(size)
                if not data:
                    raise EOFError()
                return data

            length = _varint(read)
            if not 3 <= length <= 131072:
                return None
            packet = bytearray()
            while len(packet) < length:
                packet.extend(read(length - len(packet)))
            from io import BytesIO

            response = BytesIO(packet)
            if _varint(response.read) != 0:
                return None
            size = _varint(response.read)
            if size != length - response.tell():
                return None
            count = json.loads(response.read())["players"]["online"]
            if type(count) is int and 0 <= count <= 1_000_000:
                return count
    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        EOFError,
        RecursionError,
    ):
        pass
    return None


def _counts(ports):
    """Ask for counts only. No addresses, MOTDs or player samples cross this boundary."""
    for start in range(0, len(ports), 8):
        batch = ports[start : start + 8]
        counts = core.server_plan("players", ports=batch)
        if (
            isinstance(counts, list)
            and len(counts) == len(batch)
            and all(
                count is None or type(count) is int and 0 <= count <= 1_000_000
                for count in counts
            )
        ):
            yield from counts
        else:
            yield from map(players, batch)


def status(*, batch=False):
    profiles = []
    for name in core.names():
        try:
            core.path(name)
        except ValueError:
            continue
        profiles.append(name)
    try:
        states = core.states(profiles)
    except (ValueError, OSError, subprocess.SubprocessError):
        states = {}
    rows = []
    for name in profiles:
        try:
            state = states.get(name, "Unavailable")
            cfg = core.config(name)
            port = cfg["port"]
            rows.append((name, state, port))
        except (KeyError, ValueError, OSError, subprocess.SubprocessError, TypeError):
            rows.append((name, "Unavailable", None))
    ports = [p for _, state, p in rows if state == "Running"]
    counts = _counts(ports) if batch else map(players, ports)
    for name, state, _ in rows:
        yield name, state, next(counts) if state == "Running" else None


def stop_servers():
    """Avoid force-stopping Java or waiting for one server before saving the others."""
    from concurrent.futures import ThreadPoolExecutor

    def stop(name):
        try:
            with core.server_lock(name):
                state = core.state(name)
                if state == "Running":
                    core.stop_wait(name)
                    return True
                return state in ("Stopped", "Failed")
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        return all(list(pool.map(stop, core.names())))


def watch():
    """Readiness handshake with the desktop. EOF releases logind's inhibitor."""
    import select

    if not stat.S_ISFIFO(os.fstat(0).st_mode):
        raise SystemExit("Start Lock & Host in System Settings.")
    problem = risk(starting=True)
    if problem:
        raise SystemExit(problem[1])
    if updates.flag("hosting-fault"):
        raise SystemExit("Resolve the last safety alert in Power first.")
    print("READY", flush=True)
    if not select.select([0], [], [], 15)[0] or os.read(0, 32) != b"LOCKED\n":
        raise SystemExit("Screen lock did not confirm readiness.")
    while not select.select([0], [], [], 3)[0]:
        problem = risk()
        if problem:
            # A concurrent scheduled backup may briefly own the operation lock.
            # Keep it from relaunching Java after a safety stop.
            try:
                updates.flag("hosting-fault", True)
            except OSError:
                pass  # Keep attempting to stop servers even on a full disk.
            events.post("guard")
            # Briefly retry when a concurrent operation holds a server lock.
            for retry in range(4):
                if stop_servers():
                    if problem[0] == "heat":
                        events.post("heat")
                    raise SystemExit(problem[1] + " Running servers were stopped.")
                if retry < 3:
                    time.sleep(2)
            raise SystemExit(problem[1] + " Check for servers still running.")
