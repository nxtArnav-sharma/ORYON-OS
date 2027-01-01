"""Main-menu shortcuts and recoverable removal of a single stopped profile."""

import os
import shutil
import tempfile
import time
from pathlib import Path

from . import core as c
from . import host, lobby, vault


@c.exclusive
def delete(name, typed):
    c.check(typed == name and name in c.names(), "Enter the exact profile name.")
    c.stopped(name)
    root = c.path(name)
    c.check(
        root.resolve().parent == c.SERVERS.resolve() and not root.is_mount(),
        "Unexpected server directory.",
    )
    c.check(
        not c.BACKUPS.resolve().is_relative_to(root.resolve()),
        "Move backups outside the profile.",
    )
    for parent, dirs, files in os.walk(root):
        for component in dirs:
            sub = Path(parent) / component
            c.check(
                not sub.is_mount() and not sub.is_symlink(),
                "Unmount linked folders first.",
            )
    backup = vault._snapshot(name, kind="deleted-server")
    c.check(vault.verify(backup) >= 2, "Backup verification failed.")
    c.stopped(name)
    tasks = host.tasks(name)
    scheduled = tasks["hour"] >= 0 or tasks["login"]
    listening = lobby.needed(lobby.values(name))
    # A failed precondition must leave the active profile in place.
    temp = Path(tempfile.mkdtemp(dir=c.SERVERS.parent, prefix=".remove-"))
    try:
        if listening:
            lobby.stop(name)
        if scheduled:
            host.schedule(name, -1, tasks["keep"], False)
        c.stopped(name)
        root.rename(temp / "profile")
    except Exception:
        temp.rmdir()
        if scheduled:
            host.schedule(name, **tasks)
        if listening and not lobby.running(name):
            lobby.launch(name)
        raise
    try:
        shutil.rmtree(temp)
    except OSError as e:
        raise OSError(
            f"Profile removed. Backup at {backup}. Could not clear {temp}."
        ) from e
    return backup


def remove(w, name):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    if c.state(name) not in ("Stopped", "Failed"):
        return QMessageBox.information(
            w.window,
            "Delete server",
            "Stop the server and wait for it to finish saving first.",
        )
    typed, ok = QInputDialog.getText(
        w.window,
        "Delete server…",
        f"Delete {name} and its local worlds, mods, logs and configuration?\n\nA verified server ZIP will be kept in Backups. Existing backups stay intact. Lobby and schedules will be disabled.\n\nType {name} to delete this server.",
    )
    if not ok:
        return
    if typed != name:
        return QMessageBox.warning(
            w.window, "Nothing deleted", "The profile name did not match."
        )

    def done(path):
        w.reload()
        QMessageBox.information(
            w.window,
            "Server deleted",
            f"Restore from Backups → Deleted servers.\n\n{path}",
        )

    w.work(lambda: delete(name, typed), done)


def phase(name, state, pending):
    """systemd reports active before the mod loader finishes starting Java."""
    now = time.monotonic()
    if name not in pending:
        return state
    transition, since, offset = pending[name]
    if transition == "Starting" and state in ("Starting", "Running"):
        log = c.path(name) / "console.log"
        try:
            with log.open("rb") as stream:
                end = stream.seek(0, 2)
                stream.seek(max(offset if offset <= end else 0, end - 131072))
                ready = b"Done (" in stream.read(131072)
        except OSError:
            ready = False
        if not ready and now - since < 300:
            return "Starting"
        if state == "Running":
            pending[name] = ("Running", now, 0)
            return "Running"
    elif (
        transition == "Stopping"
        and state in ("Running", "Stopping")
        and now - since < 120
    ):
        return "Stopping"
    elif transition == "Running" and state == "Running" and now - since < 2:
        return "Running"
    pending.pop(name, None)
    return state


def power(w, name, raw, status):
    from .desktop import btn

    def click():
        if w.job:
            return
        starting = button.text() == "Start"
        transition = "Starting" if starting else "Stopping"
        button.setEnabled(False)
        button.setText(transition + "…")
        status.setText("●  " + transition)

        def run():
            if starting:
                log = c.path(name) / "console.log"
                size = log.stat().st_size if log.is_file() else 0
                c.start(name)
                return size if size <= 8 * 1024**2 else 0
            c.command(name, "stop")
            return 0

        def done(offset):
            w.transitions[name] = (transition, time.monotonic(), offset)
            w.showpage(w.view)

        w.work(run, done)

    button = btn("", click)
    button.setMinimumWidth(112)

    def update(state):
        current = phase(name, state, w.transitions)
        status.setText("●  " + current)
        status.setStyleSheet(
            "color:"
            + {
                "Running": "#60efaf",
                "Failed": "#ff9096",
                "Starting": "#f8ca72",
                "Stopping": "#f8ca72",
            }.get(current, "#bec8e2")
        )
        text = {
            "Stopped": "Start",
            "Failed": "Start",
            "Running": "Stop",
            "Starting": "Starting…",
            "Stopping": "Stopping…",
        }.get(current, "Unavailable")
        if current == "Running" and name in w.transitions:
            text = "Running"
        button.setText(text)
        button.setAccessibleName(text + " · " + name)
        button.setEnabled(text in ("Start", "Stop"))
        button.setStyleSheet(
            {
                "Start": "background:#12483c;color:#82f3c6;border:1px solid #256553",
                "Stop": "background:#502934;color:#ffbdc0;border:1px solid #75404c",
            }.get(text, "")
        )

    update(raw)
    w.power_controls[name] = update
    return button


def shortcuts(w, name, card):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMenu

    from . import maintenance

    menu = QMenu(card)
    card.setContextMenuPolicy(Qt.CustomContextMenu)
    card.customContextMenuRequested.connect(
        lambda pos: menu.popup(card.mapToGlobal(pos))
    )

    def show(page):
        w.select.blockSignals(True)
        w.select.setCurrentText(name)
        w.select.blockSignals(False)
        w.showpage(page)

    for page in (
        "Server",
        "Console",
        "Options",
        "Players",
        "Worlds",
        "Content",
        "Files",
        "Hosting",
        "Backups",
        "Playit.gg",
    ):
        menu.addAction(page, lambda checked=False, k=page: show(k))
    menu.addAction("View logs…", lambda: maintenance.logs(w, name))
    menu.addAction("Duplicate…", lambda: w.copy_server(name))
    menu.addSeparator()
    menu.addAction("Delete server…", lambda: remove(w, name))


def deleted(w, layout):
    from .desktop import btn, label, row

    items = sorted(
        c.BACKUPS.glob("*/full/*-deleted-server-*.zip"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if items:
        layout.addWidget(label("Deleted servers", "section"))
        for file in items[:6]:
            layout.addLayout(
                row(
                    label(file.name, "hint"),
                    None,
                    btn("Review restore…", lambda f=file: w.review_backup(str(f))),
                )
            )
        if len(items) > 6:
            layout.addWidget(
                btn("Browse all backups…", lambda: w.choose_backup(c.BACKUPS))
            )
