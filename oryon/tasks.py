"""Separate short-lived archive operations from the Qt event loop."""

import json
import sys
from pathlib import Path


def command(module):
    # Start the exact package in use even if an update is staged mid-session.
    root = getattr(__loader__, "archive", None) or Path(__file__).resolve().parents[1]
    return [
        sys.executable,
        "-I",
        "-c",
        "import sys;sys.path.insert(0,sys.argv[1]);from oryon."
        + module
        + " import run;run()",
        str(Path(root).absolute()),
    ]


def run():
    from . import imports, worlds, vault

    try:
        op, source, stamp, name, port = json.load(sys.stdin)
        path = Path(source)
        if op == "review":
            from dataclasses import asdict

            result = asdict(imports.inspect(path))
        else:
            if tuple(stamp) != imports.identity(path):
                raise ValueError("Archive changed. Choose the backup again.")
            if op == "world":
                result = worlds.restore(name, path)
            elif op in ("full", "modded"):
                raw = imports.inspect(path) if op == "modded" else None
                result = vault.recover(path, name, port, raw=raw)
            else:
                raise ValueError("Unknown restore operation.")
        print(json.dumps({"value": result}, default=str))
    except Exception as exc:
        print(json.dumps({"error": str(exc)[:500] or type(exc).__name__}))


def start(owner, op, path, callback, stamp=(), name="", port=0):
    from PySide6.QtCore import QProcess
    from .imports import Backup

    if owner.job is not None:
        return
    proc = QProcess(owner)
    if owner.manager_only:
        from .manager_app import send

        send("busy", True)
    owner.job = proc
    owner.success = callback
    owner.window.setEnabled(False)
    owner.caption.setText(
        "Checking backup…" if op == "review" else "Restoring and verifying…"
    )
    owner.busy.setGeometry(0, 35, owner.window.width(), 4)
    owner.busy.raise_()
    owner.busy.show()

    def done(*_):
        if owner.job is not proc:
            return
        value = None
        error = ""
        try:
            msg = json.loads(bytes(proc.readAllStandardOutput()))
            error = msg.get("error", "")
            if not error:
                value = msg["value"]
                if op == "review":
                    value["source"] = Path(value["source"])
                    value["identity"] = tuple(value["identity"])
                    value = Backup(**value)
        except (ValueError, TypeError, KeyError, AttributeError):
            error = "Backup helper stopped unexpectedly. Check the server list before retrying. Your source archive has been kept."
        proc.deleteLater()
        owner.receive(value, error)
        owner.finish()

    proc.finished.connect(done)
    proc.errorOccurred.connect(
        lambda code: done() if code == QProcess.FailedToStart else None
    )
    program, *args = command("tasks")
    proc.start(program, args)
    proc.write(json.dumps([op, str(path), stamp, name, port]).encode())
    proc.closeWriteChannel()
