"""Bounded, local activity history. No passwords, console lines or exception text."""

import json
import os
import re
import time
from functools import wraps

from . import core, updates

# heading, destination, icon
KINDS = {
    "heat": ("Hosting stopped for temperature", "Power", "battery-full"),
    "guard": ("Check closed-lid hosting", "Power", "battery-full"),
    "update": ("Update available", "Updates", "circle-arrow-up"),
    "crash": ("Server exited unexpectedly", "Console", "server"),
    "backup": ("Backup completed", "Backups", "archive"),
    "backup-error": ("Backup failed", "Backups", "archive"),
    "disk": ("Low disk space", "Storage", "hard-drive"),
    "battery": ("Battery critically low", "Power", "battery-full"),
    "restore": ("World restored", "Worlds", "box"),
    "restore-error": ("Restore failed", "Backups", "box"),
}
URGENT = {"heat", "guard", "crash", "battery", "disk", "backup-error", "restore-error"}
LIMIT = 40


def history():
    return core.SERVERS.parent / "activity.json"


def valid(kind, subject):
    return (
        isinstance(kind, str)
        and kind in KINDS
        and isinstance(subject, str)
        and bool(re.fullmatch(r"[A-Za-z0-9._-]{0,48}", subject))
    )


def read():
    file = history()
    try:
        if file.stat().st_size > 65536:
            return []
        rows = json.loads(file.read_text(encoding="utf8"))
        return [
            r
            for r in rows[:LIMIT]
            if isinstance(r, list)
            and len(r) == 4
            and valid(*r[:2])
            and isinstance(r[2], int)
            and 0 < r[2] < 4102444800
            and isinstance(r[3], int)
            and 1 <= r[3] <= 999
        ]
    except (OSError, ValueError, TypeError):
        return []


def _write(change):
    # Scheduled backups can finish while the desktop is recording another event.
    file = history()
    try:
        file.parent.mkdir(exist_ok=True, parents=True)
        with file.with_suffix(".lock").open("a") as lock:
            if os.name == "posix":
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            rows = change(read())
            if rows is not None:
                updates.atomic(file, json.dumps(rows[:LIMIT]))
    except OSError:
        # Logging must never change the outcome of a backup or power action.
        pass


def post(kind, subject=""):
    if not valid(kind, subject):
        return

    def insert(rows):
        now = int(time.time())
        count = 1
        for old in rows:
            if old[:2] == [kind, subject]:
                if kind == "update" or (
                    kind in ("battery", "disk") and now - old[2] < 3600
                ):
                    return None
                if now - old[2] < 600:
                    rows.remove(old)
                    count = min(999, old[3] + 1)
                break
        return [[kind, subject, now, count], *rows]

    _write(insert)


def clear(seen):
    _write(lambda rows: [r for r in rows if r not in seen])


def record(kind):
    def decorate(fn):
        @wraps(fn)
        def wrapped(name, *args, **kwargs):
            try:
                result = fn(name, *args, **kwargs)
            except Exception:
                post(kind + "-error", name)
                raise
            post(kind, name)
            return result

        return wrapped

    return decorate


def unread():
    try:
        since = (updates.SETTINGS / "activity-seen").stat().st_mtime
        if history().stat().st_mtime <= since:
            return False
    except OSError:
        since = 0
    quiet = updates.flag("quiet")
    return any(
        stamp >= int(since) and (not quiet or kind in URGENT)
        for kind, _, stamp, _ in read()
    )
