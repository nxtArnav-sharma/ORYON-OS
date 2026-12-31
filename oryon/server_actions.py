"""Main-menu shortcuts and recoverable removal of a single stopped profile."""

import os
from pathlib import Path
import shutil
import tempfile

from . import core as c, host, lobby, vault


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
    listening = lobby.values(name)["enabled"]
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


def shortcuts(w, name):
    from PySide6.QtWidgets import QMenu, QPushButton
    from . import maintenance

    button = QPushButton("Actions")
    button.setAccessibleName("Actions for " + name)
    menu = QMenu(button)
    button.setMenu(menu)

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
    return button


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
