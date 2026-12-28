"""Native widgets, loaded only for interactive desktop sessions."""

import os
import re
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import content, host, network, playit, profiles, system, worlds
from . import core as c
from .manager_tools import ManagerTools
from .shell import Shell
from .visual import STYLE, Landscape, Monitor, frame, icon


def label(text, kind=""):
    w = QLabel(str(text))
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(kind)
    w.setWordWrap(True)
    return w


def btn(text, fn, kind=""):
    w = QPushButton(text)
    w.setObjectName(kind)
    w.clicked.connect(lambda: fn())
    return w


def row(*items):
    box = QHBoxLayout()
    box.setSpacing(10)
    for item in items:
        if item is None:
            box.addStretch()
        else:
            box.addWidget(item)
    return box


def combo(items):
    x = QComboBox()
    x.addItems(items)
    return x


def number(start, low, high):
    x = QSpinBox()
    x.setRange(low, high)
    x.setValue(start)
    return x


class Job(QThread):
    done = Signal(object, str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(), "")
        except Exception as exc:
            self.done.emit(None, str(exc) or type(exc).__name__)


class Window(ManagerTools, Shell):
    def __init__(self):
        super().__init__()
        from .settings_window import SettingsWindow

        self.setAcceptDrops(True)
        self.job = None
        self.view = self.current = ""
        self.settings = SettingsWindow(self)
        self.busy = QProgressBar(self)
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        self.busy.hide()
        self.reload()
        self.select.currentTextChanged.connect(lambda _: self.showpage(self.view))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)

    @property
    def admin_task(self):
        return self.settings.busy_action()

    def open_settings(self, key="System"):
        self.settings.open_section(key)

    def closeEvent(self, e):
        if self.admin_task or (self.job and self.job.isRunning()):
            e.ignore()
        elif os.environ.get("ORYON_SHELL"):
            e.ignore()
            self.hide_app()
        else:
            e.accept()

    def work(self, fn, success=None):
        if self.job is not None:
            return
        self.setEnabled(False)
        self.caption.setText("Working…")
        self.busy.setGeometry(0, 29, self.width(), 4)
        self.busy.show()
        self.job = Job(fn)
        self.success = success
        self.job.done.connect(self.receive)
        self.job.finished.connect(self.finish)
        self.job.start()

    def receive(self, value, error):
        self.result = value, error

    def finish(self):
        self.setEnabled(True)
        self.busy.hide()
        self.caption.setText("Server Manager")
        value, error = self.result
        callback = self.success
        self.success = None
        self.job = None
        if error:
            QMessageBox.warning(self, "ORYON", error)
        elif callback:
            callback(value)
        else:
            self.showpage(self.view)

    def reload(self, n=""):
        self.select.blockSignals(True)
        self.select.clear()
        self.select.addItems(c.names())
        self.select.setCurrentIndex(0)
        if n:
            self.select.setCurrentText(n)
        self.select.blockSignals(False)
        self.showpage("Server" if n else "Overview")

    def new(self):
        d = QDialog(self)
        d.finished.connect(d.deleteLater)
        d.setWindowTitle("New Java server")
        d.setMinimumWidth(520)
        f = QFormLayout(d)
        compact = self.height() < 690
        f.setSpacing(8 if compact else 13)
        if not compact:
            f.addRow(Landscape(height=76))
        template = combo(["Survival", "Creative", "Small laptop", "Hardcore"])
        f.addRow("Template", template)
        name = QLineEdit()
        name.setPlaceholderText("My-Survival")
        software = combo(c.TYPES)
        software.setMaxVisibleItems(11)
        software.setCurrentText("Vanilla")
        version = QLineEdit("1.21.4")
        ram = number(2048, 512, 65536)
        template.currentTextChanged.connect(
            lambda t: ram.setValue(1536 if t == "Small laptop" else 2048)
        )
        used = {c.config(n)["port"] for n in c.names()}
        port = number(
            next((p for p in range(25565, 65536) if p not in used), 25565), 1024, 65535
        )
        jar = QLineEdit()
        for title, w in zip(
            ["Name", "Software", "Game version", "Memory (MiB)", "Port"],
            [name, software, version, ram, port],
        ):
            f.addRow(title, w)
        f.addRow(
            "Optional JAR",
            row(
                jar,
                btn(
                    "Browse",
                    lambda: jar.setText(
                        QFileDialog.getOpenFileName(
                            d, "Trusted executable JAR", "", "JAR (*.jar)"
                        )[0]
                    ),
                ),
            ),
        )
        guidance = label("", "hint")
        f.addRow(guidance)
        auto = QCheckBox("Install server software after creation")
        auto.setChecked(True)
        f.addRow(auto)
        experimental = QCheckBox("Allow experimental builds when stable is unavailable")
        f.addRow(experimental)
        create_button = btn("Create server", d.accept, "primary")
        create_button.setDefault(True)
        f.addRow(row(btn("Cancel", d.reject), create_button))

        def validate():
            kind = software.currentText()
            auto.setEnabled(not jar.text())
            download = auto.isEnabled() and auto.isChecked()
            experimental.setVisible(download and kind in ("Folia", "Paper"))
            create_button.setText("Create and install" if download else "Create server")
            error = ""
            if name.text() and not re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name.text()
            ):
                error = "Use letters, numbers, underscores or hyphens. Start with a letter or number."
            elif name.text() in c.names():
                error = "A server already uses this name."
            elif port.value() in used:
                error = "This port belongs to another server."
            elif not re.fullmatch(r"[A-Za-z0-9._+-]{1,48}", version.text()):
                error = "Enter a valid Minecraft version."
            elif (
                download
                and kind == "Snapshots"
                and re.fullmatch(r"[0-9.]+", version.text())
            ):
                error = "Enter a snapshot ID instead of a release number."
            guide = "Java 21 included. Choose a compatible game version."
            if jar.text():
                guide = "The custom JAR replaces automatic installation. Only use trusted files."
            elif download and kind in ("Spigot", "CraftBukkit"):
                guide = "BuildTools will compile locally. Allow at least 3 GiB of free storage and several minutes."
            elif download and kind in ("Forge", "NeoForge", "Quilt"):
                guide = "The official installer will run with your account permissions."
            guidance.setText(error or guide)
            guidance.setStyleSheet("color:#ff9a9f" if error else "")
            create_button.setEnabled(bool(name.text()) and not error)

        for entry in (name, version, jar):
            entry.textChanged.connect(validate)
        software.currentTextChanged.connect(validate)
        auto.toggled.connect(validate)
        port.valueChanged.connect(validate)
        validate()
        name.setFocus()
        if d.exec():
            args = (
                name.text(),
                software.currentText(),
                version.text(),
                port.value(),
                ram.value(),
                jar.text(),
            )

            preset = {
                "Creative": {"gamemode": "creative", "allow-flight": "true"},
                "Small laptop": {
                    "max-players": "6",
                    "view-distance": "6",
                    "simulation-distance": "4",
                },
                "Hardcore": {"difficulty": "hard", "hardcore": "true"},
            }.get(template.currentText())

            def provision():
                c.create(*args)
                if preset:
                    c.save_options(args[0], preset)
                if download:
                    try:
                        network.install(args[0], allow_preview)
                    except Exception as e:
                        return str(e)

            def created(error):
                self.reload(args[0])
                if error:
                    QMessageBox.warning(self, "Installation incomplete", error)

            download = auto.isChecked() and not args[-1]
            allow_preview = experimental.isChecked() and args[1] in ("Folia", "Paper")
            self.work(provision, created)

    def dragEnterEvent(self, event):
        if (
            self.current
            and self.view in ("Files", "Content")
            and event.mimeData().hasUrls()
            and all(
                x.isLocalFile() and x.toLocalFile().lower().endswith(".jar")
                for x in event.mimeData().urls()
            )
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        n = self.current
        if not n or self.view not in ("Files", "Content"):
            return
        files = [x.toLocalFile() for x in event.mimeData().urls() if x.isLocalFile()]
        if (
            files
            and QMessageBox.question(
                self,
                "Install local files",
                f"Copy {len(files)} executable JARs to {n}? Only install files you trust.",
            )
            == QMessageBox.Yes
        ):
            event.acceptProposedAction()
            self.work(
                lambda: profiles.upload(n, files),
                lambda count: QMessageBox.information(
                    self, "Local content", f"Installed {count} files."
                ),
            )

    def refresh(self):
        if not self.window.isVisible() or not self.isEnabled():
            return
        if self.view == "Server" and self.current:
            self.sync_controls()
        if (
            self.view in ("Overview", "Servers")
            and time.monotonic() - self.list_refresh > 6
        ):
            self.list_refresh = time.monotonic()
            if c.names() != list(self.card_states):
                self.reload()
            elif any(c.state(k) != state for k, state in self.card_states.items()):
                self.showpage(self.view)
        if (
            self.view == "Console"
            and self.isEnabled()
            and self.current
            and self.isVisible()
        ):
            text = c.tail(self.current)
            if self.log.toPlainText() != text:
                self.log.setPlainText(text)
                bar = self.log.verticalScrollBar()
                bar.setValue(bar.maximum())

    def server_list(self, layout):
        self.list_refresh = time.monotonic()
        self.card_states = {}
        if not c.names():
            card, box = frame(vertical=True, pad=14, gap=11)
            box.addWidget(Landscape(height=114))
            box.addWidget(label("Your first world starts here.", "section"))
            box.addWidget(
                label(
                    "Create a Java server or import a trusted launcher. You choose the version, memory limit and port.",
                    "hint",
                )
            )
            layout.addWidget(card)
            return
        for i, name in enumerate(c.names()):
            cfg = c.config(name)
            state = c.state(name)
            self.card_states[name] = state
            card, box = frame(pad=10, gap=16)
            box.addWidget(Landscape(i % 2, 76, 220 if self.width() > 1120 else 134))
            col = QVBoxLayout()
            col.setSpacing(3)
            col.addWidget(label(name, "value"))
            col.addWidget(
                label(
                    f"{cfg['software']}  ·  {cfg['version']}  ·  {cfg['ram']} MiB",
                    "hint",
                )
            )
            col.addWidget(label("●  " + state, "ok" if state == "Running" else "muted"))
            box.addLayout(col, 1)
            box.addWidget(btn("Manage", lambda s=name: self.reload(s), "primary"))
            layout.addWidget(card)

    def activities(self, layout):
        events = []
        for n in c.names():
            for key, path in [
                ("Profile created", c.path(n) / "instance.json"),
                ("Server activity", c.path(n) / "console.log"),
                ("Content updated", c.path(n) / "modrinth.json"),
            ]:
                if path.exists():
                    events.append((path.stat().st_mtime, key, n))
            for path in (c.BACKUPS / n).glob("*.zip"):
                events.append((path.stat().st_mtime, "Backup completed", n))
        if events:
            layout.addWidget(label("Recent activity", "section"))
            for stamp, title, name in sorted(events, reverse=True)[:3]:
                layout.addLayout(
                    row(
                        label(title),
                        label(name, "hint"),
                        None,
                        label(
                            time.strftime("%d %b   %H:%M", time.localtime(stamp)),
                            "muted",
                        ),
                    )
                )
        else:
            layout.addWidget(label("Quick access", "section"))
            links = []
            for title, symbol, key in [
                ("System monitor", "activity", "Monitor"),
                ("Playit.gg", "network", "Playit.gg"),
                ("Updates", "circle-arrow-up", "Updates"),
            ]:
                link = btn("  " + title, lambda k=key: self.navigate(k))
                link.setIcon(icon(symbol, "#73eafb"))
                link.setMinimumHeight(50)
                links.append(link)
            layout.addLayout(row(*links))
            if os.getenv("ORYON_SHELL"):
                layout.addWidget(
                    label(
                        "Persistent storage   ·   Changes saved on the data disk. Keep independent backups."
                        if system.persistent()
                        else "Installed system   ·   Keep independent backups."
                        if not system.live()
                        else "Live preview   ·   Export backups before shutdown. This session is temporary.",
                        "hint",
                    )
                )

    def content_view(self, layout, n):
        source = combo(["Mods & plugins", "Datapacks", "CurseForge"])
        if c.config(n)["software"] in ("Vanilla", "Snapshots"):
            source.setCurrentIndex(1)
        query = QLineEdit()
        query.setPlaceholderText("Search compatible Modrinth projects")
        results = QListWidget()
        results.setMinimumHeight(158)
        results.items = []
        mode = combo(["Discover", "Installed"])
        status = label("Search Modrinth to find compatible releases.", "hint")

        def remove():
            if results.currentRow() < 0:
                return
            title, pid = results.items[results.currentRow()]
            if (
                QMessageBox.question(
                    self,
                    "Remove from " + n,
                    "Remove " + title + "? Back up your world before removing content.",
                )
                == QMessageBox.Yes
            ):
                self.work(lambda: content.remove(n, pid), lambda _: search())

        remove_button = btn("Remove", remove)
        remove_button.hide()

        def display(rows):
            results.clear()
            results.items = rows
            results.addItems([title for title, _ in rows])
            status.setText(
                f"{len(rows)} results   ·   "
                + (
                    "Installed"
                    if mode.currentIndex()
                    else "CurseForge"
                    if source.currentIndex() == 2
                    else "Modrinth"
                )
                + "   ·   "
                + c.config(n)["version"]
            )
            if rows:
                results.setCurrentRow(0)

        def search():
            if mode.currentIndex():
                display(
                    [
                        (item["name"] + "    ·    " + item["version"], pid)
                        for pid, item in content.installed(n).items()
                    ]
                )
            else:
                text = query.text()
                k = source.currentText()
                self.work(
                    lambda: network.search(
                        n, text, "CurseForge" if k == "CurseForge" else "Modrinth", k
                    ),
                    display,
                )

        def review(plan):
            details = "\n".join(
                i["name"] + "   ·   " + i["version"] for i in plan.values()
            )
            if (
                QMessageBox.question(
                    self,
                    "Install on " + n,
                    "Install these files? Only install trusted projects.\n\n" + details,
                )
                == QMessageBox.Yes
            ):
                self.work(
                    lambda: content.apply(n, plan),
                    lambda count: (
                        status.setText(
                            f"{count} files installed. Start the server to load changes."
                        ),
                        results.clear(),
                    ),
                )

        def install():
            if results.currentRow() < 0:
                return
            pid = results.items[results.currentRow()][1]
            k = source.currentText()
            if mode.currentIndex():
                k = (
                    "Datapacks"
                    if content.installed(n)[pid]["folder"] == "world/datapacks"
                    else "Automatic"
                )
            self.work(lambda: content.plan(n, pid, k), review)

        def reset():
            results.clear()
            remove_button.setVisible(bool(mode.currentIndex()))
            source.setVisible(not mode.currentIndex())
            query.setVisible(not mode.currentIndex())
            provider = "CurseForge" if source.currentIndex() == 2 else "Modrinth"
            query.setPlaceholderText("Search " + provider)
            status.setText(
                "Check server support before installing CurseForge mods."
                if provider == "CurseForge"
                else "Search Modrinth to find compatible releases."
            )
            if mode.currentIndex():
                search()

        def project():
            if results.currentRow() >= 0:
                pid = results.items[results.currentRow()][1]
                self.browser(
                    "https://www.curseforge.com/projects/" + pid[3:]
                    if pid.startswith("cf-")
                    else "https://modrinth.com/project/" + pid
                )

        query.returnPressed.connect(search)
        mode.currentIndexChanged.connect(reset)
        source.currentIndexChanged.connect(reset)
        results.itemDoubleClicked.connect(lambda _: install())
        layout.addLayout(row(mode, source, query, btn("Search", search)))
        layout.addWidget(results, 1)
        layout.addWidget(status)
        layout.addLayout(
            row(
                btn(
                    "Project page",
                    project,
                ),
                None,
                remove_button,
                btn("Review install or update", install, "primary"),
            )
        )

    def showpage(self, key):
        if key in system.SECTIONS:
            return self.open_settings(key)
        self.view = key
        n = self.current = self.select.currentText()
        detail = key in ("Server", "Console", "Options", "Players", "Files", "Hosting")
        self.select.setVisible(
            bool(c.names()) and (detail or key in ("Worlds", "Content", "Backups"))
        )
        self.app_title.setText("Server Manager")
        for k, b in self.nav.items():
            b.setChecked(k == ("Servers" if detail else key))
        old = self.pages.currentWidget()
        if old:
            self.pages.removeWidget(old)
            old.deleteLater()
        page = QWidget()
        self.pages.addWidget(page)
        self.pages.setCurrentWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 21, 26, 22)
        layout.setSpacing(14)
        self.caption.setText("System Monitor" if key == "Monitor" else "Server Manager")
        head = row(
            label(
                n
                if detail
                else {
                    "Monitor": "System monitor",
                    "Preferences": "Server preferences",
                }.get(key, key),
                "heading",
            ),
            None,
        )
        if key in ("Overview", "Servers"):
            head.addWidget(btn("Recover", self.copy_server))
            head.addWidget(btn("+  New server", self.new, "primary"))
        if detail or key in ("Backups", "Playit.gg", "Monitor"):
            head.addWidget(btn("Refresh", lambda: self.showpage(key)))
        layout.addLayout(head)
        if detail:
            tabs = QHBoxLayout()
            for title in (
                "Server",
                "Console",
                "Options",
                "Players",
                "Files",
                "Hosting",
            ):
                tab = btn(title, lambda k=title: self.showpage(k))
                tab.setCheckable(True)
                tab.setChecked(title == key)
                tabs.addWidget(tab)
            layout.addLayout(tabs)

        def hint(text):
            layout.addWidget(label(text, "hint"))

        def info(text):
            QMessageBox.information(self, "ORYON", str(text))

        def confirm(text):
            return QMessageBox.question(self, "ORYON", text) == QMessageBox.Yes

        if key in ("Overview", "Servers"):
            if key == "Overview":
                layout.addWidget(Monitor())
            layout.addWidget(label("Your servers", "section"))
            self.server_list(layout)
            if key == "Overview":
                self.activities(layout)
        elif key == "Monitor":
            layout.addWidget(Monitor())
            for sensor in host.health():
                hint(sensor)
            if os.environ.get("ORYON_SHELL"):
                layout.addWidget(
                    btn(
                        "Hosting Mode    ·    Ctrl+Shift+H",
                        self.hosting_mode,
                        "primary",
                    )
                )
            hint("Samples every two seconds while this page is open.")
            layout.addWidget(label("Java services", "section"))
            for name in c.names():
                cfg = c.config(name)
                layout.addLayout(
                    row(
                        label(name),
                        None,
                        label(c.state(name)),
                        label(str(cfg["ram"]) + " MiB heap limit", "hint"),
                    )
                )
            if not c.names():
                hint("No configured servers.")
            layout.addLayout(
                row(
                    btn("Processes", lambda: self.spawn("foot", "top")),
                    btn("Storage", lambda: self.files(c.HOME)),
                )
            )
        elif key == "Playit.gg":
            try:
                state, enabled = playit.status()
            except Exception as e:
                state, enabled = str(e), False
            card, body = frame(vertical=True)
            body.addWidget(label("Playit agent   ·   " + state, "section"))
            body.addWidget(
                label(
                    "The agent connects local game ports to your Playit account. Configure public addresses in the console.",
                    "hint",
                )
            )
            layout.addWidget(card)
            if not playit.UNIT.exists():
                layout.addWidget(
                    btn(
                        "Install verified Linux agent",
                        lambda: self.work(playit.install),
                        "primary",
                    )
                )
            else:
                layout.addLayout(
                    row(
                        *[
                            btn(
                                a.capitalize(),
                                lambda op=a: self.work(lambda: playit.ctl(op)),
                            )
                            for a in ("start", "restart", "stop")
                        ]
                    )
                )
                layout.addLayout(
                    row(
                        btn("Link account", lambda: self.work(playit.setup), "primary"),
                        btn(
                            "Disable login startup" if enabled else "Start at login",
                            lambda: self.work(
                                lambda: playit.ctl("disable" if enabled else "enable")
                            ),
                        ),
                    )
                )
                hint(
                    "Complete account linking using the private URL shown in Terminal. Never share that URL."
                )
            layout.addWidget(
                btn(
                    "Open Playit console",
                    lambda: self.browser("https://playit.gg/account/tunnels"),
                )
            )
            for name in c.names():
                addr = "127.0.0.1:" + str(c.config(name)["port"])
                layout.addLayout(
                    row(
                        label(name),
                        None,
                        label("Java TCP    " + addr),
                        btn(
                            "Copy local target",
                            lambda v=addr: QApplication.clipboard().setText(v),
                        ),
                    )
                )
        elif key == "Preferences":
            layout.addWidget(
                btn("Open System Settings", lambda: self.navigate("System"))
            )
            layout.addWidget(label("Content providers", "section"))

            hint(
                "Content providers   /   Credentials stay in your system keyring. Public Modrinth downloads work without a token."
            )
            for provider in c.PROVIDERS:
                field = QLineEdit()
                field.setEchoMode(QLineEdit.Password)
                field.setPlaceholderText(
                    "Personal access token"
                    if provider == "Modrinth"
                    else "Approved API key"
                )

                def save(p=provider, x=field, remove=False):
                    token = "" if remove else x.text().strip()
                    if not token and not remove:
                        return info("Enter a credential first.")
                    x.clear()
                    self.work(
                        lambda: network.credential(p, token),
                        lambda _: info(
                            "Disconnected" if remove else "Verified and saved"
                        ),
                    )

                layout.addWidget(label(provider))
                layout.addLayout(
                    row(
                        field,
                        btn("Test && save", save),
                        btn("Disconnect", lambda f=save: f(remove=True)),
                    )
                )
            hint(
                "CurseForge requires an approved key. Only projects permitting distribution are offered."
            )

        elif not n:
            layout.addWidget(Landscape(height=142))
            hint("Create a server before accessing " + key.lower() + ".")
            layout.addWidget(btn("New server", self.new, "primary"))
        elif key == "Hosting":
            self.hosting(layout, n)
        elif key == "Files":
            hint("Drop trusted mod or plugin JARs here while the server is stopped.")
            layout.addWidget(label("Server directory", "section"))
            hint(str(c.path(n) / "game"))
            layout.addLayout(
                row(
                    btn(
                        "Open file manager",
                        lambda: self.files(c.path(n) / "game"),
                        "primary",
                    ),
                    btn("Edit configuration…", lambda: self.edit(n)),
                )
            )
            layout.addWidget(label("Latest console output", "section"))
            out = QPlainTextEdit()
            out.setReadOnly(True)
            out.setPlainText(c.tail(n))
            out.moveCursor(out.textCursor().MoveOperation.End)
            layout.addWidget(out, 1)
            return
        elif key == "Worlds":
            layout.addWidget(Landscape(c.names().index(n) % 2, 126))
            game = c.path(n) / "game"
            layout.addWidget(label(n + "   ·   Default world", "section"))
            hint(
                "Ready"
                if (game / "world/level.dat").exists()
                else "Start the server to generate a world or import a world archive."
            )
            layout.addLayout(
                row(
                    btn("World files", lambda: self.files(game / "world")),
                    btn(
                        "Import or back up", lambda: self.showpage("Backups"), "primary"
                    ),
                )
            )
            layout.addWidget(label("World slots", "section"))
            slot = combo(["Generate new", *profiles.slots(n)])
            save = QLineEdit()
            save.setPlaceholderText("Save current as")
            seed = QLineEdit()
            seed.setPlaceholderText("Optional seed")
            slot.currentIndexChanged.connect(lambda i: seed.setEnabled(i == 0))

            def swap():
                values = (
                    save.text(),
                    slot.currentText() if slot.currentIndex() else "",
                    seed.text(),
                )
                if confirm(
                    "Stop the server first. Create a full safety ZIP and switch worlds?"
                ):
                    self.work(
                        lambda: profiles.switch(n, *values),
                        lambda path: (
                            self.showpage("Worlds"),
                            info("World switched. Safety ZIP saved to " + str(path)),
                        ),
                    )

            layout.addLayout(row(save, slot, seed, btn("Switch", swap)))
            layout.addWidget(label("Live game rules", "section"))
            rule = combo(
                [
                    "keepInventory",
                    "mobGriefing",
                    "doDaylightCycle",
                    "doFireTick",
                    "fallDamage",
                    "doMobSpawning",
                ]
            )
            state = combo(["true", "false"])
            rule.setEditable(True)
            state.setEditable(True)

            def change():
                if not re.fullmatch(
                    r"[a-zA-Z0-9_:.-]{1,100}", rule.currentText()
                ) or not re.fullmatch(r"true|false|-?\d{1,10}", state.currentText()):
                    return info("Enter a game rule and a boolean or integer.")
                line = "gamerule " + rule.currentText() + " " + state.currentText()
                self.work(
                    lambda: c.command(n, line), lambda _: self.showpage("Console")
                )

            layout.addLayout(row(rule, state, btn("Apply", change)))
            hint("For Java 1.21.4. Check Console for version-specific rule support.")
        elif key == "Content":
            self.content_view(layout, n)
            return
        elif key == "Server":
            cfg = c.config(n)
            game = c.path(n) / "game"
            layout.addWidget(Landscape(c.names().index(n) % 2, 104))
            service = label("", "section")
            layout.addLayout(
                row(
                    service,
                    None,
                    btn(
                        "Copy address",
                        lambda: QApplication.clipboard().setText(
                            f"127.0.0.1:{cfg['port']}"
                        ),
                    ),
                )
            )
            hint(
                f"{cfg['software']}  {cfg['version']}     ·     Port {cfg['port']}     ·     {cfg['ram']} MiB max heap"
            )
            installed = bool(c.launcher(n))
            if not installed:

                def install_server():
                    if cfg["software"] in (
                        "Forge",
                        "NeoForge",
                        "Quilt",
                        "CraftBukkit",
                        "Spigot",
                    ) and not confirm(
                        "Download and execute the official installer with your user permissions? This may take several minutes."
                    ):
                        return
                    allow_preview = cfg["software"] in ("Paper", "Folia") and confirm(
                        "Allow experimental builds if no stable build exists? Choose No to require stable builds."
                    )
                    self.work(lambda: network.install(n, allow_preview))

                layout.addWidget(
                    btn("Install server software", install_server, "primary")
                )

            def agree():
                if confirm("Have you read and do you agree to the Minecraft EULA?"):
                    self.work(lambda: (game / "eula.txt").write_text("eula=true\n"))

            accepted = (game / "eula.txt").is_file() and "eula=true" in (
                game / "eula.txt"
            ).read_text().splitlines()
            if not accepted:
                layout.addLayout(
                    row(
                        btn(
                            "Read Minecraft EULA",
                            lambda: self.browser("https://aka.ms/MinecraftEULA"),
                        ),
                        btn("Accept EULA", agree),
                    )
                )
            start = btn("Start", lambda: self.work(lambda: c.start(n)), "primary")
            stop = btn("Stop", lambda: self.work(lambda: c.command(n, "stop")))
            restart = btn(
                "Restart",
                lambda: (
                    self.work(lambda: c.restart(n))
                    if confirm("Save the world, disconnect players and restart?")
                    else None
                ),
            )

            def sync_controls():
                state = c.state(n)
                service.setText("●   " + state)
                service.setStyleSheet(
                    "color:"
                    + {"Running": "#60efaf", "Failed": "#ff9096"}.get(state, "#bec8e2")
                )
                start.setEnabled(
                    installed and accepted and state in ("Stopped", "Failed")
                )
                stop.setEnabled(state == "Running")
                restart.setEnabled(state == "Running" and installed and accepted)

            self.sync_controls = sync_controls
            sync_controls()
            sample = btn(
                "Query tick time and players",
                lambda: self.work(lambda: profiles.metric(n), info),
            )
            layout.addWidget(sample)
            layout.addLayout(
                row(
                    start,
                    stop,
                    restart,
                    btn("Console", lambda: self.showpage("Console")),
                    btn(
                        "Open files",
                        lambda: self.files(c.path(n) / "game"),
                    ),
                )
            )
        elif key == "Options":
            hint("Edits apply at the next start. Stop the server before saving.")
            form = QFormLayout()
            layout.addLayout(form)
            values = c.options(n)
            fields = {}
            for k, spec in c.OPTIONS.items():
                val = values.get(k, str(spec[0]))
                if isinstance(spec[0], int):
                    field = number(
                        int(val) if val.isdecimal() else spec[0], spec[1], spec[2]
                    )
                else:
                    field = combo(spec)
                    field.setCurrentText(val)
                form.addRow(k.replace("-", " ").capitalize(), field)
                fields[k] = field

            def save_options():
                changes = {
                    k: str(w.value()) if isinstance(w, QSpinBox) else w.currentText()
                    for k, w in fields.items()
                }
                self.work(
                    lambda: c.save_options(n, changes),
                    lambda _: info("Server properties saved"),
                )

            layout.addWidget(btn("Save changes", save_options, "primary"))
        elif key == "Players":
            hint("Use a running Java server. Results appear in Console.")
            player = QLineEdit()
            player.setPlaceholderText("Player name")
            action = combo(
                [
                    "whitelist add",
                    "whitelist remove",
                    "kick",
                    "ban",
                    "pardon",
                    "op",
                    "deop",
                ]
            )

            def apply():
                who, what = player.text(), action.currentText()
                if confirm(f"Send {what} {who} to {n}?"):
                    self.work(
                        lambda: c.moderate(n, what, who),
                        lambda _: self.showpage("Console"),
                    )

            layout.addLayout(row(player, action, btn("Apply", apply, "primary")))
            layout.addLayout(
                row(
                    *[
                        btn(
                            s,
                            lambda cmd=cmd: self.work(
                                lambda: c.command(n, cmd),
                                lambda _: self.showpage("Console"),
                            ),
                        )
                        for s, cmd in [
                            ("List online", "list"),
                            ("Whitelist", "whitelist list"),
                            ("Bans", "banlist"),
                        ]
                    ]
                )
            )
        elif key == "Console":
            self.log = QPlainTextEdit()
            self.log.setReadOnly(True)
            layout.addWidget(self.log, 1)
            line = QLineEdit()
            line.setPlaceholderText("Server command")
            sent = self.console_history(n, line)

            def send():
                cmd = line.text()
                self.work(lambda: c.command(n, cmd), lambda _: sent(cmd))

            line.returnPressed.connect(send)
            layout.addLayout(row(line, btn("Send", send, "primary")))
            self.refresh()
            return
        elif key == "Backups":
            self.full_backups(layout, n)
            hint(
                "Stop the server first. Use a full ZIP for split dimensions. Only restore trusted archives."
            )

            def restore():
                f = QFileDialog.getOpenFileName(
                    self, "Restore world", "", "World (*.tar.gz *.tgz *.zip *.rar *.7z)"
                )[0]
                if f and confirm(
                    "Replace the default world? A safety ZIP will be created first."
                ):
                    self.work(lambda: worlds.restore(n, f), lambda _: info("Restored"))

            layout.addLayout(
                row(
                    btn(
                        "Create ZIP",
                        lambda: self.work(lambda: worlds.backup(n), info),
                        "primary",
                    ),
                    btn("Restore archive…", restore),
                )
            )
            hint(str(c.BACKUPS / n))
            layout.addWidget(
                btn("Open backup folder", lambda: self.files(c.BACKUPS / n))
            )
            for f in sorted((c.BACKUPS / n).glob("*.zip"), reverse=True)[:8]:
                layout.addWidget(label(f.name))

        layout.addStretch()
        self.scroll.verticalScrollBar().setValue(0)


def run(settings_only=False):
    from .identity import configure

    app = QApplication(["oryon", *sys.argv[1:]])
    configure(app, settings_only)
    app.setStyleSheet(STYLE)
    if settings_only:
        from . import assist

        assist.start(None)
        from .settings_window import SettingsWindow

        settings = SettingsWindow()
        settings.open_section("System")
        return app.exec()
    w = Window()
    if os.getenv("ORYON_SHELL") == "1":
        from . import hotkeys, lockscreen, laptop, recovery

        hotkeys.activate(w)
        lockscreen.start(w)
        laptop.start(w)
        app.aboutToQuit.connect(w.end_helpers)
        QTimer.singleShot(6500, w, lambda: recovery.healthy(w))
    w.showFullScreen() if os.environ.get("ORYON_SHELL") else w.showMaximized()
    if system.live() and not system.persistent() and os.getenv("ORYON_SHELL"):
        from .setup_ui import setup

        QTimer.singleShot(350, lambda: setup(w))
    app.exec()


def smoke():
    from unittest.mock import patch

    os.environ["ORYON_OFFLINE"] = "1"
    os.environ.pop("ORYON_SHELL", None)
    app = QApplication([])
    app.setStyleSheet(STYLE)
    with (
        tempfile.TemporaryDirectory() as d,
        patch.object(c, "SERVERS", Path(d) / "servers"),
    ):
        c.create("Verdant", "Paper", "1.21.4", 25565, 4096)
        c.create("Ember", "Fabric", "1.21.4", 25566, 3072)
        win = Window()
        win.show()
        for key in [
            *win.nav,
            "Server",
            "Console",
            "Options",
            "Players",
            "Files",
            "Hosting",
            "Monitor",
            *system.SECTIONS,
        ]:
            win.showpage(key)
            app.processEvents()
            if key == "Overview" and sys.platform == "linux":
                print(
                    "Offscreen overview:",
                    next(
                        line
                        for line in Path("/proc/self/status").read_text().splitlines()
                        if line.startswith("VmRSS:")
                    ),
                )
            if key == "Overview" and os.getenv("ORYON_SCREENSHOT"):
                win.grab().save(os.environ["ORYON_SCREENSHOT"])
        win.settings.close()
        win.close()
