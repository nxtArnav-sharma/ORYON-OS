"""Native server editor, scheduling and backup recovery controls."""

import json
import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFormLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
)

from . import core as c
from . import host, updates, vault


def editable(name, file):
    path = Path(file)
    game = c.path(name) / "game"
    c.check(
        not game.is_symlink()
        and path.is_relative_to(game)
        and path.resolve().is_relative_to(game.resolve())
        and not path.is_symlink(),
        "Select a file in this server.",
    )
    c.check(
        path.suffix.lower()
        in {
            ".properties",
            ".json",
            ".yml",
            ".yaml",
            ".txt",
            ".conf",
            ".toml",
            ".cfg",
            ".ini",
        }
        and path.name != "eula.txt",
        "Unsupported file type.",
    )
    c.check(
        path.is_file() and path.stat().st_size <= 1024**2,
        "Select a text file under 1 MiB.",
    )
    return path.read_text(encoding="utf8")


@c.exclusive
def save_text(name, file, old, new):
    c.stopped(name)
    c.check(editable(name, file) == old, "File changed. Reopen before saving.")
    if file.suffix == ".json":
        json.loads(new)
    if file.name == "server.properties":

        def protected(text):
            return [
                line
                for line in text.splitlines()
                if re.match(
                    r"^\s*(server-port|level-name|online-mode|server-ip)\b", line
                )
            ]

        c.check(
            protected(new) == protected(old),
            "Use profile controls to change network and world identity.",
        )
    updates.atomic(file.with_name(file.name + ".previous"), old)
    updates.atomic(file, new)


class ManagerTools:
    def review_content(self, name, plan, library):
        """Show every file and required dependency before applying a managed plan."""
        from .desktop import btn, label, row

        dialog = QDialog(self)
        dialog.setWindowTitle("Review changes to " + name)
        dialog.resize(min(600, self.width() - 40), min(460, self.height() - 40))
        box = QVBoxLayout(dialog)
        root = next(iter(plan))
        provider = "CurseForge" if root.startswith("cf-") else "Modrinth"
        count = len(plan) - 1
        box.addWidget(label(plan[root]["name"], "section"))
        box.addWidget(
            label(
                f"{provider}   ·   {count} required "
                + ("dependency" if count == 1 else "dependencies"),
                "hint",
            )
        )
        files = QListWidget()
        files.setAccessibleName("Selected project and required dependencies")
        for pid, item in plan.items():
            role = "Selected" if pid == root else "Required"
            version = str(item["version"])
            if pid in library and library[pid]["version"] != version:
                version = f"{library[pid]['version']}  →  {version}"
            files.addItem(
                f"{role}    ·    {item['name']}    ·    {version}\n{item['folder']}/{item['file']['filename']}"
            )
        box.addWidget(files)
        box.addWidget(
            label(
                "Only install projects you trust. Stop the server before making changes.",
                "hint",
            )
        )
        cancel = btn("Cancel", dialog.reject)
        box.addLayout(row(None, cancel, btn("Apply changes", dialog.accept, "primary")))
        cancel.setDefault(True)
        accepted = dialog.exec() == QDialog.Accepted
        dialog.deleteLater()
        return accepted

    def edit(self, n):
        from .desktop import btn, label, row

        file = QFileDialog.getOpenFileName(
            self,
            "Edit configuration",
            str(c.path(n) / "game"),
            "Configuration (*.properties *.json *.toml *.yml *.yaml *.txt *.cfg *.ini *.conf)",
        )[0]
        if not file:
            return
        path = Path(file)
        try:
            text = editable(n, path)
        except Exception as exc:
            return QMessageBox.warning(self, "Open file", str(exc))
        d = QDialog(self)
        d.setWindowTitle(path.name)
        d.resize(min(820, self.width() - 56), min(640, self.height() - 80))
        layout = QVBoxLayout(d)
        layout.addWidget(
            label(
                "Stop the server before saving. The previous file is saved alongside the original.",
                "hint",
            )
        )
        editor = QPlainTextEdit()
        editor.setPlainText(text)
        layout.addWidget(editor)

        def save():
            try:
                save_text(n, path, text, editor.toPlainText())
            except Exception as exc:
                return QMessageBox.warning(d, "Save", str(exc))
            d.accept()

        layout.addLayout(row(btn("Cancel", d.reject), btn("Save", save, "primary")))
        d.exec()
        d.deleteLater()

    def copy_server(self, source=None):
        from .desktop import btn, label, number, row

        if not source:
            return self.choose_backup()
        d = QDialog(self)
        d.setWindowTitle("Duplicate " + source)
        form = QFormLayout(d)
        d.setMinimumWidth(440)
        name = QLineEdit()
        ports = {c.config(n)["port"] for n in c.names()}
        port = number(
            next((p for p in range(25565, 65536) if p not in ports), 25565), 1024, 65535
        )
        form.addRow("New profile", name)
        form.addRow("Local port", port)
        form.addRow(
            label(
                "Only restore trusted code. The copy starts offline, bound to localhost. Review settings and EULA before starting.",
                "hint",
            )
        )
        form.addRow(
            row(btn("Cancel", d.reject), btn("Create copy", d.accept, "primary"))
        )
        if d.exec():
            target, p = name.text(), port.value()
            self.work(
                lambda: vault.clone(source, target, p),
                self.reload,
            )
        d.deleteLater()

    def restore_section(self, layout, n):
        from . import worlds
        from .desktop import btn, label, row

        layout.addWidget(label("Restore", "section"))
        layout.addWidget(
            label(
                "Choose a backup or drop it here. Review the contents and destination before making changes.",
                "hint",
            )
        )
        layout.addLayout(
            row(
                btn("Choose backup…", self.choose_backup, "primary"),
                btn("Browse USB drives", self.browse_drives),
                None,
            )
        )
        layout.addWidget(
            label(
                "ORYON full ZIP   ·   Forge / NeoForge server   ·   Java world   •   ZIP, TAR, RAR or 7z",
                "hint",
            )
        )
        from . import server_actions

        server_actions.deleted(self, layout)
        if not n:
            layout.addWidget(
                label(
                    "Full backups restore into a new server. For a world alone, create a destination server first.",
                    "hint",
                )
            )
            layout.addLayout(row(btn("New server", self.new), None))
            return
        from . import history

        history.panel(self, layout, n)
        self.full_backups(layout, n)

        def saved(path):
            self.showpage("Backups")
            QMessageBox.information(self, "World backup verified", str(path))

        layout.addLayout(
            row(
                btn(
                    "Create world ZIP",
                    lambda: self.work(lambda: worlds.backup(n), saved),
                ),
                btn("Open backup folder", lambda: self.files(c.BACKUPS / n)),
                None,
            )
        )
        layout.addWidget(
            label(
                "Stop the server before backing up. Use Full ZIP for split dimensions.",
                "hint",
            )
        )
        for file in sorted((c.BACKUPS / n).glob("*.zip"), reverse=True)[:8]:
            layout.addLayout(
                row(
                    label(file.name, "hint"),
                    None,
                    btn("Restore…", lambda p=file: self.review_backup(p)),
                )
            )

    def browse_drives(self):
        root = Path("/media") / Path.home().name
        if not root.is_dir():
            import getpass

            root = Path("/media") / getpass.getuser()
        try:
            mounted = root.is_dir() and any(root.iterdir())
        except OSError:
            mounted = False
        if mounted:
            self.choose_backup(root)
        else:
            QMessageBox.information(
                self.window,
                "USB drives",
                "Open the drive in Files first, then return to Backups to choose the archive.",
            )
            self.files()

    def choose_backup(self, folder=None):
        path = QFileDialog.getOpenFileName(
            self,
            "Restore a server or world",
            str(folder or Path.home()),
            "Backups (*.zip *.tar.gz *.tgz *.tar *.tar.xz *.tar.bz2 *.rar *.7z);;All files (*)",
        )[0]
        if path:
            self.review_backup(path)

    def review_backup(self, path):
        from . import tasks

        if self.job:
            return QMessageBox.information(
                self, "Restore", "Wait for the current task to finish."
            )
        tasks.start(self, "review", path, self.restore_dialog)

    def restore_dialog(self, backup):
        from . import tasks
        from .desktop import btn, combo, label, number, row

        d = QDialog(self.window)
        d.setWindowTitle("Restore backup")
        d.setMinimumWidth(min(520, self.screen().availableGeometry().width() - 50))
        form = QFormLayout(d)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setSpacing(12)
        form.addRow(label(backup.kind, "section"))
        form.addRow(label(backup.source.name))
        form.addRow(
            label(
                f"{backup.count:,} files    ·    {backup.size / 2**20:,.1f} MiB unpacked",
                "hint",
            )
        )
        world = backup.kind == "Java world"
        go = btn(
            "Restore world" if world else "Restore as new server", d.accept, "primary"
        )
        go.setAutoDefault(False)
        if world:
            servers = c.names()
            target = combo(servers)
            target.setCurrentText(self.current)
            form.addRow("Destination", target)
            form.addRow(
                label(
                    "Stop the destination server first. Its current default world will be backed up before replacement."
                    if servers
                    else "Create a server first, then select this world again.",
                    "hint",
                )
            )
            go.setEnabled(bool(servers))
        else:
            candidate = (
                re.sub(
                    r"[^A-Za-z0-9_-]+",
                    "-",
                    backup.source.name.split(".")[0].split("-full")[0],
                ).strip("-_")[:40]
                or "Restored"
            )
            name = QLineEdit(
                candidate if candidate not in c.names() else candidate + "-copy"
            )
            ports = {c.config(x)["port"] for x in c.names()}
            port = number(
                backup.port
                if backup.port and backup.port not in ports
                else next((v for v in range(25565, 65536) if v not in ports), 25565),
                1024,
                65535,
            )
            form.addRow("New server name", name)
            form.addRow("Local port", port)
            form.addRow(
                label(
                    "Creates a stopped, localhost-only copy with online authentication. Offline player inventories may need UUID migration. Review settings and the EULA before starting.",
                    "hint",
                )
            )
            trusted = QCheckBox("I trust the server code and mods in this backup")
            trusted.setStyleSheet(
                "QCheckBox::indicator {width:16px;height:16px;border:1px solid #9195aa;"
                "border-radius:4px;background:#252839;}"
                "QCheckBox::indicator:checked {background:#6055d9;border:2px solid #bdb8ff;}"
            )
            trusted.toggled.connect(go.setEnabled)
            go.setEnabled(False)
            form.addRow(trusted)
        cancel = btn("Cancel", d.reject)
        cancel.setDefault(True)
        form.addRow(row(cancel, None, go))
        if d.exec() and go.isEnabled():
            if world:
                n = target.currentText()

                def restored(previous):
                    self.showpage("Backups")
                    QMessageBox.information(
                        self,
                        "World restored",
                        f"Restored to {n}."
                        + (f"\nPrevious world saved to {previous}" if previous else ""),
                    )

                tasks.start(self, "world", backup.source, restored, backup.identity, n)
            else:
                n, p = name.text().strip(), port.value()
                op = "modded" if backup.kind == "Modded server" else "full"
                tasks.start(self, op, backup.source, self.reload, backup.identity, n, p)
        d.deleteLater()

    def full_backups(self, layout, n):
        from .desktop import btn, label, row

        def done(value):
            self.showpage("Backups")
            QMessageBox.information(self, "Backup verified", str(value))

        def export():
            folder = QFileDialog.getExistingDirectory(self, "Export full backup")
            if folder:
                self.work(lambda: vault.snapshot(n, folder), done)

        def verify():
            path = QFileDialog.getOpenFileName(
                self, "Verify full server ZIP", str(c.BACKUPS / n), "ZIP (*.zip)"
            )[0]
            if path:
                self.work(
                    lambda: vault.verify(path),
                    lambda count: done(f"{count} files verified"),
                )

        layout.addWidget(label("Complete server", "section"))
        layout.addWidget(
            label(
                "Includes mods, settings, player data and all dimensions. Store sensitive archives privately.",
                "hint",
            )
        )
        layout.addLayout(
            row(
                btn(
                    "Full ZIP",
                    lambda: self.work(lambda: vault.snapshot(n), done),
                    "primary",
                ),
                btn("Export…", export),
                btn("Verify…", verify),
                btn("Recover copy", self.copy_server),
            )
        )
        for p in sorted(
            (c.BACKUPS / n / "full").glob("*.zip"),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )[:3]:
            layout.addLayout(
                row(
                    label(
                        f"{p.name}    ·    {p.stat().st_size / 2**20:.1f} MiB", "hint"
                    ),
                    None,
                    btn("Restore…", lambda file=p: self.review_backup(file)),
                )
            )
        layout.addWidget(label("Single world", "section"))

    def hosting(self, layout, n):
        from .desktop import btn, combo, label, number, row

        cfg = c.config(n)
        form = QFormLayout()
        layout.addWidget(label("Runtime and recovery", "section"))
        target = host.major(cfg["version"])
        guidance = f"Minecraft {cfg['version']}"
        if target:
            guidance += f"   ·   Java {target} recommended"
        layout.addWidget(
            label(guidance + "   ·   Stop before changing resources.", "hint")
        )
        memory = label("", "hint")
        gauge = QProgressBar()
        gauge.setTextVisible(False)
        gauge.setFixedHeight(6)
        gauge.setAccessibleName("Memory needed to start the server")
        layout.addWidget(memory)
        layout.addWidget(gauge)
        layout.addLayout(form)
        ram = number(cfg["ram"], 512, 65536)

        def preview(heap):
            available = host.available_mb()
            needed = heap + 768  # Keep in sync with host.headroom.
            text = f"{needed:,} MiB needed at start, including 768 MiB spare"
            gauge.setVisible(available is not None)
            if available is not None:
                text += f"   ·   {available:,} MiB available"
                if needed > available:
                    text += f"   ·   Short by {needed - available:,} MiB"
                gauge.setRange(0, max(1, available))
                gauge.setValue(min(needed, available))
                gauge.setStyleSheet(
                    "QProgressBar::chunk {background:#ff967f;}"
                    if needed > available
                    else ""
                )
            gauge.setAccessibleDescription(text)
            memory.setText(text)

        ram.valueChanged.connect(preview)
        preview(ram.value())
        priority = combo(["Background", "Normal", "High"])
        weights = [25, 100, 250]
        priority.setCurrentIndex(weights.index(cfg.get("weight", 100)))
        java = combo(["Automatic"] + [str(v) for v in sorted(host.runtimes())])
        java.setCurrentText(str(cfg.get("java", 0)))
        recover = QCheckBox("Restart after failure, up to 3 starts in 5 minutes")
        recover.setChecked(cfg.get("recover", False))
        form.addRow("Maximum heap (MiB)", ram)
        form.addRow("CPU share", priority)
        form.addRow("Java runtime", java)
        form.addRow(recover)

        def tune():
            args = (
                ram.value(),
                weights[priority.currentIndex()],
                recover.isChecked(),
                int(java.currentText()) if java.currentIndex() else 0,
            )
            self.work(lambda: host.tune(n, *args))

        layout.addLayout(
            row(
                btn("Duplicate server", lambda: self.copy_server(n)),
                btn("Apply resources", tune, "primary"),
            )
        )
        layout.addWidget(label("Daily maintenance", "section"))
        plan = host.tasks(n)
        hour = combo(["Disabled"] + [f"{i:02}:00" for i in range(24)])
        hour.setCurrentIndex(plan["hour"] + 1)
        keep = number(plan["keep"], 1, 365)
        login = QCheckBox("Start this server at sign-in")
        login.setChecked(plan["login"])
        layout.addWidget(login)
        layout.addWidget(
            label(
                "At the selected local time, disconnect players, stop, verify a full backup and resume any running server. Retention affects scheduled ZIPs only.",
                "hint",
            )
        )

        def schedule():
            args = hour.currentIndex() - 1, keep.value(), login.isChecked()
            if (
                QMessageBox.question(
                    self,
                    "Apply schedule?",
                    "This can interrupt players and prune old scheduled backups. Continue?",
                )
                == QMessageBox.Yes
            ):
                self.work(
                    lambda: host.schedule(n, *args),
                    lambda _: QMessageBox.information(
                        self, "Hosting", "Schedule saved."
                    ),
                )

        layout.addLayout(row(hour, label("Keep"), keep, btn("Save schedule", schedule)))

    def console_history(self, n, line):
        if not hasattr(self, "history"):
            self.history = {}
        history = self.history.setdefault(n, [])
        choices = [
            "list",
            "save-all flush",
            "whitelist list",
            "time query daytime",
            "weather clear",
            "tick query",
            "help",
        ]
        completer = QCompleter(list(dict.fromkeys(history + choices)), line)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        line.setCompleter(completer)

        def sent(cmd):
            if cmd not in history and cmd.split(" ")[0] in (
                "list",
                "save-all",
                "gamerule",
                "time",
                "weather",
                "tick",
                "help",
                "whitelist",
            ):
                history.insert(0, cmd)
                del history[50:]
                completer.model().setStringList(list(dict.fromkeys(history + choices)))
            line.clear()
            line.setFocus()

        return sent
