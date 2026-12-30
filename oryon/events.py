"""Bounded, local activity history. No passwords, console lines or exception text."""

import json
import os
import re
import time
from contextlib import contextmanager
from functools import wraps

from . import core, native, updates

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
FILTERS = ("All", "Critical", "Servers", "System")


def history():
    return core.SERVERS.parent / "activity.json"


def valid(kind, subject):
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(subject, str):
        return False
    if kind == "update":
        return len(subject) <= 48 and bool(
            re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", subject)
        )
    if kind in ("heat", "guard", "disk", "battery"):
        return not subject
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", subject))


def _valid_row(row):
    return (
        isinstance(row, list)
        and len(row) == 4
        and valid(*row[:2])
        and type(row[2]) is int
        and 0 < row[2] < 4102444800
        and type(row[3]) is int
        and 1 <= row[3] <= 999
    )


def read():
    file = history()
    try:
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 65536:
            return []
        rows = json.loads(file.read_text(encoding="utf8"))
        return (
            [r for r in rows[:LIMIT] if _valid_row(r)] if isinstance(rows, list) else []
        )
    except (OSError, ValueError, RecursionError):
        return []


@contextmanager
def _locked():
    # Scheduled backups can finish while the desktop is recording another event.
    file = history()
    file.parent.mkdir(exist_ok=True, parents=True)
    with file.with_suffix(".lock").open("a") as lock:
        if os.name == "posix":
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield file


def _write(change, *, clearing=False):
    try:
        with _locked() as file:
            seen = updates.SETTINGS / "activity-seen"
            was_seen = (
                clearing
                and seen.exists()
                and file.exists()
                and file.stat().st_mtime_ns <= seen.stat().st_mtime_ns
            )
            rows = change(read())
            if rows is not None:
                updates.atomic(file, json.dumps(rows[:LIMIT]))
                if was_seen:
                    updates.atomic(seen, "1")
    except OSError:
        # Logging must never change the outcome of a backup or power action.
        pass


def post(kind, subject=""):
    if not valid(kind, subject):
        return

    def insert(rows):
        now = int(time.time())
        result = native.request(
            "activity",
            "merge",
            {"rows": rows, "event": [kind, subject, now, 1]},
            timeout=0.25,
        )
        if result == "skip":
            return None
        if (
            isinstance(result, list)
            and 0 < len(result) <= LIMIT
            and all(_valid_row(row) for row in result)
            and result[0][:3] == [kind, subject, now]
        ):
            return result
        count = 1
        for old in rows:
            if old[:2] == [kind, subject]:
                if kind == "update" or (
                    kind in ("battery", "disk") and 0 <= now - old[2] < 3600
                ):
                    return None
                if 0 <= now - old[2] < 600:
                    rows.remove(old)
                    count = min(999, old[3] + 1)
                break
        return [[kind, subject, now, count], *rows]

    _write(insert)


def clear(seen):
    _write(lambda rows: [r for r in rows if r not in seen], clearing=True)


def snapshot():
    """Mark exactly the displayed batch as seen while writers are excluded."""
    try:
        with _locked():
            rows = read()
            updates.atomic(updates.SETTINGS / "activity-seen", "1")
            return rows
    except OSError:
        return read()


def groups(rows):
    """One request per panel, no subprocess per filter change or clock tick."""
    indices = list(range(len(rows)))
    result = (
        native.request("activity", "view", {"rows": rows}, timeout=0.25)
        if rows
        else None
    )
    if (
        isinstance(result, dict)
        and result.get("All") == indices
        and all(
            isinstance(result.get(k), list)
            and len(result[k]) <= len(rows)
            and all(type(i) is int and 0 <= i < len(rows) for i in result[k])
            for k in FILTERS
        )
    ):
        return result
    buckets = {k: [] for k in FILTERS}
    buckets["All"] = indices
    for i, (kind, *_) in enumerate(rows):
        if kind in URGENT:
            buckets["Critical"].append(i)
        target = KINDS[kind][1]
        key = "Servers" if target in ("Backups", "Worlds", "Console") else "System"
        buckets[key].append(i)
    return buckets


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
