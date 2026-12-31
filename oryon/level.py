"""Read Java level.dat metadata and patch only recognised single-byte fields."""

import gzip
import hashlib
import io
import os
import tempfile
import zlib
from pathlib import Path

from . import core as c
from . import vault

MAX_RAW = 32 * 1024**2
MAX_GZIP = 16 * 1024**2
FIELDS = {
    ("Data", "hardcore"): "Hardcore",
    ("Data", "Difficulty"): "Difficulty",
    ("Data", "WorldGenSettings", "generate_features"): "Generate structures",
    ("Data", "MapFeatures"): "Generate structures",
}
LISTS = {
    ("Data", "enabled_features"): "Enabled features",
    ("Data", "DataPacks", "Enabled"): "Enabled packs",
    ("Data", "DataPacks", "Disabled"): "Disabled packs",
}
SEEDS = {("Data", "RandomSeed"), ("Data", "WorldGenSettings", "seed")}
DIFFICULTIES = ["Peaceful", "Easy", "Normal", "Hard"]


def parse(raw):
    """Record byte offsets without deserialising and reserialising mod data."""
    view = memoryview(raw)
    pos = 0
    remaining = 300000
    values, offsets = {}, {}

    def take(n):
        nonlocal pos
        c.check(0 <= n <= len(view) - pos, "Truncated or invalid level.dat.")
        pos += n
        return view[pos - n : pos]

    def integer(size, signed=False):
        return int.from_bytes(take(size), "big", signed=signed)

    def string():
        return bytes(take(integer(2))).decode("utf8", "replace")

    def record(key, value):
        c.check(key not in values, "Ambiguous world metadata.")
        values[key] = value

    def visit(kind, path):
        nonlocal remaining
        remaining -= 1
        c.check(
            remaining >= 0 and len(path) <= 64,
            "World metadata exceeds safe complexity.",
        )
        if path in FIELDS and kind == 1:
            key = FIELDS[path]
            offsets[key] = pos
            value = integer(1)
            c.check(
                value <= (3 if key == "Difficulty" else 1), "Unsupported world setting."
            )
            record(key, value)
        elif path in SEEDS and kind == 4:
            record("Seed", integer(8, True))
        elif kind in (1, 2, 3, 4, 5, 6):
            take((0, 1, 2, 4, 8, 4, 8)[kind])
        elif kind in (7, 11, 12):
            take(integer(4, signed=True) * {7: 1, 11: 4, 12: 8}[kind])
        elif kind == 8:
            take(integer(2))
        elif kind == 9:
            item = integer(1)
            count = integer(4, True)
            c.check(
                0 <= count <= remaining and item <= 12 and (item or not count),
                "Invalid level.dat list.",
            )
            if path in LISTS and (not count or item == 8):
                c.check(count <= 4096, "Too many packs.")
                remaining -= count
                record(LISTS[path], [string() for _ in range(count)])
            else:
                for _ in range(count):
                    visit(item, path + (None,))
        elif kind == 10:
            keys = set()
            while tag := integer(1):
                k = string()
                if path in (
                    (),
                    ("Data",),
                    ("Data", "WorldGenSettings"),
                    ("Data", "DataPacks"),
                ):
                    c.check(k not in keys, "Duplicate world metadata key.")
                    keys.add(k)
                visit(tag, path + (k,))
        else:
            raise ValueError("Unknown level.dat tag.")

    c.check(integer(1) == 10, "Expected Java level.dat.")
    string()
    visit(10, ())
    c.check(pos == len(raw) and values, "Unsupported world metadata.")
    return values, offsets


def source(name):
    game = c.path(name) / "game"
    file = game / "world/level.dat"
    c.check(
        not any(p.is_symlink() for p in (game, file.parent, file)) and file.is_file(),
        "No regular world/level.dat found. Generate or import a world first.",
    )
    with file.open("rb") as stream:
        encoded = stream.read(MAX_GZIP + 1)
    c.check(len(encoded) <= MAX_GZIP, "Compressed world metadata exceeds 16 MiB.")
    return file, encoded, hashlib.sha256(encoded).digest()


def decode(encoded):
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(encoded)) as f:
            raw = f.read(MAX_RAW + 1)
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError("Expected a valid gzip Java level.dat.") from exc
    c.check(len(raw) <= MAX_RAW, "World metadata exceeds 32 MiB.")
    return raw


def inspect(name):
    _, encoded, stamp = source(name)
    return parse(decode(encoded))[0], stamp


@c.exclusive
def apply(name, stamp, changes):
    c.stopped(name)
    file, encoded, current = source(name)
    c.check(stamp == current, "World changed. Reopen saved world details.")
    raw = bytearray(decode(encoded))
    values, offsets = parse(raw)
    c.check(
        changes and changes.keys() <= offsets.keys(),
        "Unknown or missing world setting.",
    )
    for key, value in changes.items():
        c.check(
            type(value) is int and 0 <= value <= (3 if key == "Difficulty" else 1),
            "Invalid setting.",
        )
        raw[offsets[key]] = value
    candidate = gzip.compress(raw, mtime=0)
    c.check(
        len(candidate) <= MAX_GZIP and parse(decode(candidate))[0] == values | changes,
        "World metadata verification failed.",
    )
    backup = vault._snapshot(name, kind="before-world-edit")
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        with tmp.open("wb") as f:
            f.write(candidate)
            f.flush()
            os.fsync(f.fileno())
        c.stopped(name)
        c.check(
            source(name)[2] == stamp, "World changed during backup. Reopen its details."
        )
        os.replace(tmp, file)
    finally:
        tmp.unlink(missing_ok=True)
    return backup


def details(w, name, info, confirm):
    from PySide6.QtWidgets import QDialog, QFormLayout, QPlainTextEdit, QVBoxLayout

    from .desktop import btn, combo, label, row

    def show(result):
        values, stamp = result
        d = QDialog(w.window)
        d.setWindowTitle("Saved world · " + name)
        d.resize(540, 450)
        box = QVBoxLayout(d)
        box.addWidget(label("Saved world settings", "section"))
        summary = QPlainTextEdit()
        summary.setReadOnly(True)
        summary.setAccessibleName("World seed, features and datapacks")
        lines = ["Seed    " + str(values.get("Seed", "Unavailable"))]
        for key in LISTS.values():
            items = values.get(key)
            lines.append(
                key
                + "    "
                + ("Unavailable" if items is None else ", ".join(items) or "None")
            )
        summary.setPlainText("\n".join(lines))
        box.addWidget(summary)
        form = QFormLayout()
        box.addLayout(form)
        controls = {}
        for key in dict.fromkeys(FIELDS.values()):
            if key in values:
                control = combo(DIFFICULTIES if key == "Difficulty" else ["Off", "On"])
                control.setCurrentIndex(values[key])
                controls[key] = control
                form.addRow(key, control)
        box.addWidget(
            label(
                "Stop Java before saving. These settings affect the saved world. Server properties can override them at launch. Structure changes affect new terrain only.",
                "hint",
            )
        )

        def save():
            changes = {
                key: b.currentIndex()
                for key, b in controls.items()
                if b.currentIndex() != values[key]
            }
            if not changes:
                return info("No changes to save.")
            if confirm("Create a verified full backup, then update the saved world?"):
                d.accept()
                w.work(
                    lambda: apply(name, stamp, changes),
                    lambda backup: info(
                        "Saved world settings. Backup saved to " + str(backup)
                    ),
                )

        button = btn("Save world", save, "primary")
        button.setEnabled(bool(controls))
        box.addLayout(row(None, btn("Close", d.reject), button))
        d.exec()
        d.deleteLater()

    w.work(lambda: inspect(name), show)
