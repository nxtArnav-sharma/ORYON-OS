"""Read-only, unprivileged bridges to the optional Linux engine.

The UI subscribes to snapshots. Operations that change a server always use
a fresh check in core.state instead of trusting an earlier notification.
"""

import json
import re
import subprocess

from .native_payload import executable

ACTIVE = {
    "active": "Running",
    "reloading": "Running",
    "refreshing": "Running",
    "activating": "Starting",
    "deactivating": "Stopping",
    "inactive": "Stopped",
    "failed": "Failed",
    "unknown": "Stopped",
}
MAX_FRAME = 1024 * 1024


def _states(data):
    if not isinstance(data, dict):
        raise ValueError("Expected profile state map")
    result = {}
    for name, value in data.items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name) or not isinstance(
            value, str
        ):
            raise ValueError("Invalid profile state")
        result[name] = ACTIVE.get(value, "Unavailable")
    return result


def _console(data):
    if not isinstance(data, str) or len(data) > 32768:
        raise ValueError("Invalid console frame")
    return data


def _query(*args, timeout):
    cmd = executable()
    if cmd:
        try:
            result = subprocess.run(
                [cmd, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=True,
            )
            if len(result.stdout) <= MAX_FRAME:
                return json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def request(area, action, payload, *, timeout=4.0):
    """Single bounded request for read-only work. Never retry a mutation."""
    cmd = executable()
    if not cmd or area not in ("desktop", "device", "files", "server", "activity"):
        return None
    try:
        data = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
        limit = 16 * 1024 * 1024
        if len(data) > limit:
            return None
        proc = subprocess.run(
            [cmd, area, action],
            input=data,
            capture_output=True,
            timeout=timeout,
            check=True,
        )
        if len(proc.stdout) <= limit:
            return json.loads(proc.stdout)
    except (OSError, TypeError, ValueError, RecursionError, subprocess.SubprocessError):
        pass
    return None


def states():
    try:
        return _states(_query("states", timeout=2))
    except ValueError:
        return None


def estimate(root):
    """An incompatible engine or unsupported layout defers to vault._files."""
    result = _query("estimate", root, timeout=30)
    return result if type(result) is int and 256 * 1024**2 <= result < 2**64 else None


def stop(proc):
    """Suppress the fallback callback for intentional view changes."""
    if proc is not None:
        proc.setProperty("oryonFinished", True)
        proc.blockSignals(True)
        proc.kill()
        proc.waitForFinished(500)
        proc.deleteLater()


def _watch(parent, callback, decoder, *args):
    cmd = executable()
    if not cmd:
        return None
    from PySide6.QtCore import QProcess, QTimer

    proc = QProcess(parent)
    proc.setStandardInputFile(QProcess.nullDevice())
    proc.setStandardErrorFile(QProcess.nullDevice())
    deadline = QTimer(proc)
    deadline.setSingleShot(True)
    pending = bytearray()

    def failed(*_):
        # Qt may emit finished while tearing down the owning window.
        from shiboken6 import isValid

        if not isValid(proc) or not isValid(parent):
            return
        if not proc.property("oryonFinished"):
            stop(proc)
            callback(None)
            return
        if proc.state() == QProcess.NotRunning:
            proc.deleteLater()

    def receive():
        if proc.property("oryonFinished"):
            return
        pending.extend(bytes(proc.readAllStandardOutput()))
        last = pending.rfind(b"\n")
        if last != -1:
            # Each line is a complete snapshot. Discard older frames that
            # accumulated while the desktop was painting a previous one.
            start = pending.rfind(b"\n", 0, last) + 1
            try:
                if last - start > MAX_FRAME:
                    raise ValueError("Oversized frame")
                value = decoder(json.loads(pending[start:last]))
            except (ValueError, RecursionError):
                failed()
                return
            del pending[: last + 1]
            deadline.stop()
            callback(value)
        if len(pending) > MAX_FRAME:
            failed()

    proc.readyReadStandardOutput.connect(receive)
    proc.finished.connect(failed)
    proc.errorOccurred.connect(failed)
    deadline.timeout.connect(failed)
    deadline.start(5000)
    proc.start(str(cmd), list(args))
    return proc


def watch(parent, callback):
    """Deliver normalized loaded units. Missing profiles are stopped, None means lost connection."""
    return _watch(parent, callback, _states, "watch")


def watch_log(parent, name, callback):
    """Follow a single console including moves, rotation and creation."""
    from . import core

    return _watch(parent, callback, _console, "log", str(core.path(name)))


def _processes(data):
    import math

    if not isinstance(data, list) or len(data) > 300:
        raise ValueError("Invalid monitor snapshot")
    for row in data:
        if (
            not isinstance(row, list)
            or len(row) != 4
            or not isinstance(row[0], str)
            or len(row[0]) > 256
            or not isinstance(row[1], str)
            or not row[1].isdigit()
            or not all(
                type(n) in (int, float) and 0 <= n < 2**64 and math.isfinite(n)
                for n in row[2:]
            )
        ):
            raise ValueError("Invalid process data")
    return data


def watch_monitor(parent, callback):
    return _watch(parent, callback, _processes, "monitor")


def inventory(path):
    data = _query("inventory", path, timeout=30)
    if (
        isinstance(data, list)
        and len(data) == 3
        and all(type(x) is int and 0 <= x < 2**64 for x in data)
    ):
        return tuple(data)
