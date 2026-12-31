"""Replace server runtimes in isolation and review local diagnostics."""

import gzip
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from . import core as c
from . import lobby, network, vault


@c.exclusive
def replace(name, software, version, jar=None):
    c.stopped(name)
    cfg = c.config(name)
    root = c.path(name)
    c.check(
        software in c.TYPES
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,47}", version),
        "Choose software and a version.",
    )
    c.check(
        not lobby.values(name)["enabled"],
        "Disable the lobby before switching software, then enable it again to update the advertised version.",
    )
    cfg.update(software=software, version=version)
    snapshot = vault._snapshot(name, kind="before-reinstall")
    with tempfile.TemporaryDirectory(dir=root.parent.parent) as d:
        stage = Path(d) / "stage"
        game = stage / "game"
        game.mkdir(parents=True)
        if jar:
            jar = Path(jar)
            c.check(
                jar.suffix.lower() == ".jar" and zipfile.is_zipfile(jar),
                "Select a trusted Java archive.",
            )
            shutil.copyfile(jar, game / "server.jar")
        else:
            network.install_into(stage, cfg)
        c.stopped(name)
        (stage / "instance.json").write_text(json.dumps(cfg))
        keys = {
            "java-args",
            "game/server.jar",
            "game/quilt-server-launch.jar",
            "instance.json",
            "installer.log",
        }
        # A runtime may share libraries with unrelated plugins. Merge only
        # individual installer files so unrelated entries survive a switch.
        created = []
        for item in game.iterdir():
            key = "game/" + item.name
            if item.name == "libraries":
                c.check(
                    item.is_dir() and not item.is_symlink(), "Invalid libraries folder."
                )
                for lib in item.rglob("*"):
                    c.check(not lib.is_symlink(), "Linked library.")
                    if lib.is_file():
                        keys.add(lib.relative_to(stage).as_posix())
                continue
            if (
                item.name in ("run.sh", "run.bat", "user_jvm_args.txt")
                and (root / key).exists()
            ):
                continue
            c.check(
                not item.is_symlink()
                and (
                    key in keys
                    or not (root / key).exists()
                    and item.name
                    not in ("eula.txt", "server.properties", "world", "mods", "config")
                ),
                "Installer output conflicts with " + key,
            )
            keys.add(key)
        moves = []
        try:
            for key in sorted(keys):
                src, dst, old = stage / key, root / key, Path(d) / "old" / key
                for parent in reversed(Path(key).parents):
                    folder = root / parent
                    c.check(not folder.is_symlink(), "Linked runtime destination.")
                    if not folder.exists():
                        folder.mkdir()
                        created.append(folder)
                c.check(not dst.is_symlink(), "Linked runtime file.")
                if dst.exists():
                    c.check(dst.is_file(), "Runtime path conflicts with a folder.")
                    old.parent.mkdir(parents=True, exist_ok=True)
                    dst.rename(old)
                    moves.append((old, dst))
                if src.exists():
                    src.rename(dst)
                    moves.append((dst, src))
            c.check(c.launcher(name), "Installer produced no launcher.")
        except Exception:
            for src, dst in reversed(moves):
                src.rename(dst)
            for folder in reversed(created):
                folder.rmdir()
            raise
    return snapshot


def log_text(file):
    limit = 512 * 1024
    c.check(not file.is_symlink() and file.is_file(), "Missing log.")
    if file.suffix == ".gz":
        with gzip.open(file, "rb") as f:
            raw = f.read(8 * 1024**2 + 1)
        c.check(len(raw) <= 8 * 1024**2, "Compressed log too large for preview.")
        raw = raw[-limit:]
    else:
        with file.open("rb") as f:
            f.seek(max(0, file.stat().st_size - limit))
            raw = f.read(limit)
    return raw.decode("utf8", "replace").splitlines()[-4000:]


def logs(w, n):
    from PySide6.QtGui import QColor, QSyntaxHighlighter

    from .desktop import (
        QApplication,
        QDialog,
        QFileDialog,
        QLineEdit,
        QMessageBox,
        QPlainTextEdit,
        QVBoxLayout,
        btn,
        combo,
        label,
        row,
    )

    class Highlight(QSyntaxHighlighter):
        def highlightBlock(self, text):
            if "ERROR" in text or "FATAL" in text:
                self.setFormat(0, len(text), QColor("#ef6464"))
            elif "WARN" in text:
                self.setFormat(0, len(text), QColor("#df9532"))

    root = c.path(n)
    files = [root / x for x in ["console.log", "console.previous.log", "installer.log"]]
    for pattern in ("game/logs/*.log*", "game/crash-reports/*.txt"):
        files.extend(sorted(root.glob(pattern), reverse=True)[:60])
    paths = [
        p for p in files if p.is_file() and p.resolve().is_relative_to(root.resolve())
    ]
    if not paths:
        return QMessageBox.information(w.window, "Logs", "No logs recorded yet.")
    d = QDialog(w.window)
    d.resize(800, 540)
    d.setWindowTitle("Logs · " + n)
    layout = QVBoxLayout(d)
    source = combo([str(p.relative_to(root)) for p in paths])
    level = combo(["All", "INFO", "WARN", "ERROR", "FATAL", "DEBUG"])
    query = QLineEdit()
    query.setPlaceholderText("Search log")
    text = QPlainTextEdit()
    text.setReadOnly(True)
    text.colors = Highlight(text.document())
    lines = []

    def filter_lines(*_):
        key = query.text().casefold()
        text.setPlainText(
            "\n".join(
                x
                for x in lines
                if (not level.currentIndex() or level.currentText() in x)
                and key in x.casefold()
            )
        )

    def load(*_):
        try:
            lines[:] = log_text(paths[source.currentIndex()])
        except (OSError, EOFError, ValueError) as e:
            lines[:] = [str(e)]
        filter_lines()
        text.verticalScrollBar().setValue(text.verticalScrollBar().maximum())

    def export():
        file = QFileDialog.getSaveFileName(d, "Export filtered log", "filtered.log")[0]
        if file:
            try:
                Path(file).write_text(text.toPlainText(), encoding="utf8")
            except OSError as e:
                QMessageBox.warning(d, "Export", str(e))

    source.currentIndexChanged.connect(load)
    query.textChanged.connect(filter_lines)
    level.currentIndexChanged.connect(filter_lines)
    layout.addLayout(row(source, level, btn("Refresh", load)))
    layout.addWidget(query)
    layout.addWidget(text)
    layout.addWidget(
        label(
            "Last 4,000 lines or 512 KiB. Review addresses and private information before sharing.",
            "hint",
        )
    )
    layout.addLayout(
        row(
            None,
            btn(
                "Copy filtered",
                lambda: QApplication.clipboard().setText(text.toPlainText()),
            ),
            btn("Export…", export),
        )
    )
    load()
    d.exec()
    d.deleteLater()


def panel(w, layout, n, info, confirm):
    from .desktop import QFileDialog, QLineEdit, btn, combo, label, row

    cfg = c.config(n)

    def force():
        if confirm(
            "Ask the service manager to terminate Java? Unsaved world changes may be lost. Use Stop first."
        ):
            w.work(
                lambda: subprocess.run(
                    ["systemctl", "--user", "stop", "--no-block", c.unit(n)],
                    check=True,
                    timeout=6,
                )
            )

    layout.addLayout(
        row(
            btn("Logs…", lambda: logs(w, n)),
            btn("Worlds", lambda: w.showpage("Worlds")),
            btn("Backups", lambda: w.showpage("Backups")),
            btn("Terminate", force),
        )
    )
    layout.addWidget(label("Software", "section"))
    software = combo(c.TYPES)
    software.setCurrentText(cfg["software"])
    ver = QLineEdit(cfg["version"])
    ver.setPlaceholderText("Minecraft version")

    def install(local):
        jar = (
            QFileDialog.getOpenFileName(
                w.window, "Select trusted launcher", "", "Java (*.jar)"
            )[0]
            if local
            else None
        )
        if local and not jar:
            return
        args = (n, software.currentText(), ver.text().strip(), jar)
        if confirm(
            "Create a verified backup, then replace this server runtime? Only run trusted installers and JARs. Mods and worlds may be incompatible with your selection."
        ):
            w.work(
                lambda: replace(*args),
                lambda p: (
                    w.showpage("Server"),
                    info("Software replaced. Backup saved to " + str(p)),
                ),
            )

    layout.addLayout(
        row(
            software,
            ver,
            btn("Reinstall / switch", lambda: install(False)),
            btn("Local JAR…", lambda: install(True)),
        )
    )
    layout.addWidget(
        label(
            "Stop the server and disable the lobby before reinstalling. Choose the matching server family for a custom JAR.",
            "hint",
        )
    )

    def import_pack():
        from . import modpacks

        path = QFileDialog.getOpenFileName(
            w.window, "Select trusted server pack", "", "Modrinth (*.mrpack)"
        )[0]
        if not path:
            return

        def review(pack):
            include = bool(
                pack.optional
                and confirm(f"Include {pack.optional} optional server files?")
            )
            count = pack.required + (pack.optional if include else 0)
            if not count:
                return info("No server files selected.")
            if confirm(
                f"Install {count} files for {pack.loader} on {n}? {pack.skipped} client-only downloads skipped. "
                f"Allow up to {pack.size / 1024**2:.1f} MiB plus a verified backup.\n\n"
                "Use only trusted packs. Mods can run code. Check the installed loader build before proceeding. Existing files will be preserved."
            ):
                w.work(
                    lambda: modpacks.install(n, pack, include),
                    lambda backup: info(
                        "Server pack installed. Backup saved to " + str(backup)
                    ),
                )

        w.work(lambda: modpacks.inspect(n, path), review)

    layout.addLayout(row(btn("Import Modrinth pack…", import_pack), None))
    layout.addWidget(
        label(
            "Use a stopped profile with matching Minecraft and loader versions. Downloads use the Modrinth CDN. Existing path conflicts cancel the import.",
            "hint",
        )
    )
