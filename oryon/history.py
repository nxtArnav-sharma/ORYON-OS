"""Content-addressed local snapshots. Export uses the existing verified recovery format."""

from datetime import datetime, UTC
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from . import core as c, vault, updates


def folder(name):
    c.path(name)
    return c.BACKUPS / name / "history"


def revisions(name):
    return sorted(folder(name).glob("*.json"), reverse=True)


@c.exclusive
def capture(name, mode, custom=""):
    c.stopped(name)
    c.check(
        mode in ("Incremental", "Configuration", "Custom"), "Invalid snapshot type."
    )
    root = c.path(name)
    store = folder(name)
    objects = store / "objects"
    objects.mkdir(mode=0o700, parents=True, exist_ok=True)
    selected = [x.strip().strip("/") for x in custom.split(",") if x.strip()]
    files = {}
    matched = set()
    for item in vault._files(root):
        key = item.relative_to(root).as_posix()
        if key not in ("instance.json", "game/server.properties"):
            if mode == "Configuration" and not (
                key.startswith(("game/config/", "game/defaultconfigs/"))
                or item.suffix.lower()
                in (
                    ".properties",
                    ".yml",
                    ".yaml",
                    ".toml",
                    ".json",
                    ".cfg",
                    ".conf",
                    ".ini",
                )
                and item.parent == root / "game"
            ):
                continue
            if mode == "Custom":
                matches = [
                    x
                    for x in selected
                    if key == "game/" + x or key.startswith("game/" + x + "/")
                ]
                if not matches:
                    continue
                matched.update(matches)
        with item.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        obj = objects / digest
        c.check(not obj.is_symlink(), "Invalid snapshot storage.")
        if not obj.exists():
            c.check(
                shutil.disk_usage(store).free > item.stat().st_size + 256 * 1024**2,
                "Insufficient space.",
            )
            with tempfile.NamedTemporaryFile(dir=store, delete=False) as tmp:
                path = Path(tmp.name)
                with item.open("rb") as f:
                    shutil.copyfileobj(f, tmp)
            try:
                with path.open("rb") as f:
                    c.check(
                        hashlib.file_digest(f, "sha256").hexdigest() == digest,
                        "Source changed.",
                    )
                os.replace(path, obj)
            finally:
                path.unlink(missing_ok=True)
        else:
            with obj.open("rb") as f:
                c.check(
                    hashlib.file_digest(f, "sha256").hexdigest() == digest,
                    "Damaged backup object.",
                )
        files[key] = digest
    if mode == "Custom":
        c.check(
            matched and matched == set(selected),
            "Choose existing paths relative to game, e.g. config, mods.",
        )
    c.stopped(name)
    file = store / (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + "-" + mode + ".json"
    )
    updates.atomic(file, json.dumps({"format": 1, "files": files}))
    return file


@c.exclusive
def export(name, file):
    c.check(file in revisions(name) and not file.is_symlink(), "Choose a revision.")
    data = json.loads(file.read_bytes())
    out = c.BACKUPS / name / "full" / (name + "-" + file.stem + ".zip")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        target = Path(tmp) / "snapshot.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            for key, digest in data["files"].items():
                c.check(re.fullmatch("[a-f0-9]{64}", digest), "Invalid object ID.")
                obj = file.parent / "objects" / digest
                c.check(not obj.is_symlink(), "Linked snapshot object.")
                z.write(obj, key)
            z.writestr(vault.INDEX, json.dumps(data))
        vault.verify(target)
        os.replace(target, out)
    return out


def panel(w, layout, n):
    from .desktop import btn, label, row, combo, QLineEdit

    layout.addWidget(label("Local snapshots", "section"))
    mode = combo(["Incremental", "Configuration", "Custom"])
    paths = QLineEdit()
    paths.setPlaceholderText("config, mods, world")
    paths.setEnabled(False)
    mode.currentTextChanged.connect(lambda k: paths.setEnabled(k == "Custom"))

    def save():
        args = (n, mode.currentText(), paths.text())
        w.work(lambda: capture(*args), lambda _: w.showpage("Backups"))

    layout.addLayout(row(mode, paths, btn("Save snapshot", save)))
    choices = revisions(n)
    if choices:
        revision = combo([p.stem for p in choices])

        def recover():
            file = choices[revision.currentIndex()]
            w.work(lambda: export(n, file), lambda p: w.review_backup(str(p)))

        layout.addLayout(row(revision, btn("Build ZIP and review restore…", recover)))
    layout.addWidget(
        label(
            "Stop Java first. Incremental saves all server content and reuses unchanged files. Configuration and Custom save partial profiles with properties, and may need software installed after recovery. Restore to a new profile.",
            "hint",
        )
    )
