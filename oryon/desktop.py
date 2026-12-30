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

from . import content, host, network, playit, profiles, system, updates, worlds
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
        finally:
            self.fn = None


class Window(ManagerTools, Shell):
    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.window.setAcceptDrops(True)
        self.job = self.log_proc = None
        self.view = self.current = ""
        self.busy = QProgressBar(self.window)
        self.busy.setRange(0, 0)
        self.busy.hide()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.setInterval(2000)
        self.initial_style()
        if self.standalone_manager:
            self.hide_app()
            # Opening General is independent of opening Server Manager.
            self.update_check = None
            self.check_at = 0
            if sys.platform == "linux" and not os.environ.get("ORYON_OFFLINE"):
                self.update_poll = QTimer(self)
                self.update_poll.timeout.connect(self.check_release)
                self.update_poll.start(30000)
                QTimer.singleShot(2500, self, self.check_release)
        else:
            self.reload()
            self.timer.start()
        self.select.currentTextChanged.connect(
            lambda _: self.showpage(self.view or "Overview")
        )

    def initial_style(self):
        from . import appearance, assist

        self.theme = appearance.Theme()
        app = QApplication.instance()
        app.setStyleSheet(self.theme.global_style(STYLE) + assist.colors(False))
        app.setProperty("oryonLight", self.theme.light)
        self.pages.setStyleSheet(self.theme.manager() + assist.colors(self.theme.light))
        name = appearance.display_name()
        self.account.setText(
            "  "
            + self.account.fontMetrics()
            .elidedText(name, Qt.ElideRight, 107)
            .replace("&", "&&")
        )
        self.account.setIcon(appearance.badge(self.theme.accent, name))

    def check_release(self):
        if (
            self._settings
            or self.update_check
            or self.job
            or time.monotonic() < self.check_at
        ):
            return
        try:
            if not any(
                p.read_text().strip() == "up"
                for p in Path("/sys/class/net").glob("*/operstate")
                if p.parent.name != "lo"
            ):
                return
        except OSError:
            return
        self.update_check = Job(updates.release)
        self.update_check.done.connect(self.checked_release)
        self.update_check.finished.connect(self.checked_finished)
        self.update_check.start()

    def checked_finished(self):
        self.update_check = None

    def checked_release(self, value, error):
        self.check_at = time.monotonic() + (600 if error else 86400)
        if value and not self._settings:
            self.settings.online = True
            self.settings.last_check = time.monotonic()
            self.settings.release_available(value, error)

    @property
    def settings(self):
        if self._settings is None:
            from .settings_window import SettingsWindow

            self._settings = SettingsWindow(self)
            self._settings.installEventFilter(self)
            if hasattr(self, "update_poll"):
                self.update_poll.stop()
        return self._settings

    @property
    def admin_task(self):
        return (self._settings and self._settings.busy_action()) or getattr(
            self, "update_check", None
        )

    def stop_log(self):
        if self.log_proc is not None:
            from . import native

            proc, self.log_proc = self.log_proc, None
            native.stop(proc)

    def watch_log(self):
        if not self.standalone_manager or not self.current:
            return
        from . import native

        self.stop_log()
        self.log_proc = native.watch_log(self, self.current, self.log_change)

    def log_change(self, text):
        if text is None:
            self.log_proc = None
            return
        if self.view == "Console" and self.log and self.log.toPlainText() != text:
            bar = self.log.verticalScrollBar()
            follow = bar.value() == bar.maximum()
            pos = bar.value()
            self.log.setPlainText(text)
            bar.setValue(bar.maximum() if follow else pos)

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
        self.window.setEnabled(False)
        self.caption.setText("Working…")
        self.busy.setGeometry(0, 35, self.window.width(), 4)
        self.busy.raise_()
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
        self.window.setEnabled(True)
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
                self.restore_app()
                self.reload(args[0])
                if hasattr(self, "server_indicator"):
                    self.server_indicator.refresh()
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
            if not self.stream_active():
                self.sync_controls()
        if (
            self.view in ("Overview", "Servers")
            and time.monotonic() - self.list_refresh > 6
        ):
            self.list_refresh = time.monotonic()
            if c.names() != list(self.card_states):
                self.reload()
            elif not self.stream_active() and self.card_states != c.states(
                list(self.card_states)
            ):
                self.showpage(self.view)
        if (
            self.view == "Console"
            and self.isEnabled()
            and self.current
            and self.isVisible()
        ):
            if not self.log_proc:
                self.log_change(c.tail(self.current))

    def stream_active(self):
        status = getattr(self, "server_indicator", None)
        return bool(status and status.streaming())

    def server_changes(self, states):
        if not self.window.isVisible() or self.job:
            return
        if self.view == "Server" and self.current:
            self.sync_controls(states.get(self.current, "Stopped"))
        elif self.view in ("Overview", "Servers") and self.card_states != states:
            if list(self.card_states) != list(states):
                self.reload()
            else:
                self.showpage(self.view)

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
        names = c.names()
        if self.stream_active() and set(self.server_indicator.states) == set(names):
            states = self.server_indicator.states
        else:
            states = c.states(names)
        for i, name in enumerate(names):
            cfg = c.config(name)
            state = states[name]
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
        from PySide6.QtWidgets import QButtonGroup, QListWidgetItem, QStackedWidget
        from .curseforge import LOADERS

        cfg = c.config(n)
        software, version = cfg["software"], cfg["version"]
        vanilla = software in ("Vanilla", "Snapshots")
        supports_mods = software in LOADERS
        kind = combo(
            ([] if vanilla else ["Mods" if supports_mods else "Plugins"])
            + ["Datapacks"]
        )
        kind.setAccessibleName("Content type")
        query = QLineEdit()
        query.setClearButtonEnabled(True)
        query.setAccessibleName("Find projects")
        results = QListWidget()
        results.setAccessibleName("Projects")
        results.setMinimumHeight(142)
        empty = label("", "hint")
        empty.setWordWrap(True)
        empty.setAlignment(Qt.AlignCenter)
        pages = QStackedWidget()
        pages.addWidget(empty)
        pages.addWidget(results)
        tabs = QButtonGroup(pages)
        choices = []
        for i, title in enumerate((*c.PROVIDERS, "Installed")):
            button = QPushButton(title)
            button.setObjectName("nav")
            button.setCheckable(True)
            tabs.addButton(button, i)
            choices.append(button)
        choices[0].setChecked(True)
        status = label("", "hint")
        library = {}

        def selected():
            item = results.currentItem()
            return item.data(Qt.UserRole) if item else None

        def selection():
            pid = selected()
            link.setEnabled(bool(pid))
            remove_button.setEnabled(pid in library)
            review_button.setEnabled(bool(pid))
            review_button.setText(
                "Review update" if pid in library else "Review install"
            )

        def display(rows):
            results.clear()
            local = tabs.checkedId() == 2
            for title, pid in rows:
                record = library.get(pid)
                text = title
                if record:
                    source = "CurseForge" if pid.startswith("cf-") else "Modrinth"
                    text += (
                        "    ·    "
                        + (source if local else "Installed")
                        + "  "
                        + str(record["version"])
                    )
                item = QListWidgetItem(icon("check" if record else "package"), text)
                item.setData(Qt.UserRole, pid)
                item.setToolTip(text)
                results.addItem(item)
            pages.setCurrentWidget(results if rows else empty)
            if rows:
                results.setCurrentRow(0)
            else:
                empty.setText(
                    "No managed projects yet. Choose a provider to find compatible releases."
                    if local and not library
                    else "No matches. Try a shorter search or a different content type."
                )
            selection()

        def search():
            text = query.text().strip()
            if tabs.checkedId() == 2:
                display(
                    [
                        (v["name"], pid)
                        for pid, v in library.items()
                        if text.casefold() in v["name"].casefold()
                    ]
                )
                return
            if not submit.isEnabled():
                return
            provider = c.PROVIDERS[tabs.checkedId()]
            content_type = "Mods" if provider == "CurseForge" else kind.currentText()
            self.work(lambda: network.search(n, text, provider, content_type), display)

        def reset():
            local = tabs.checkedId() == 2
            curse = tabs.checkedId() == 1
            blocked = curse and not supports_mods
            query.setPlaceholderText(
                "Filter installed projects"
                if local
                else "Search " + c.PROVIDERS[tabs.checkedId()]
            )
            query.setEnabled(not blocked)
            submit.setVisible(not local)
            submit.setEnabled(not blocked)
            kind.setVisible(not local and not curse and not vanilla)
            remove_button.setVisible(local)
            choices[2].setText(f"Installed  ({len(library)})")
            if local:
                status.setText(
                    "Managed projects only. Stop the server before updating or removing files."
                )
                search()
            else:
                display([])
                if blocked:
                    empty.setText(
                        "CurseForge mods require Forge, NeoForge, Fabric or Quilt."
                    )
                elif curse:
                    empty.setText(
                        "Search for mods with an approved CurseForge key. Check server support on the project page."
                    )
                else:
                    empty.setText(
                        f"Search Modrinth for {kind.currentText().lower()} compatible with {software} {version}."
                    )
                status.setText(
                    "Only files approved for distribution are listed."
                    if curse
                    else "Public search works without a token. Stop the server before installing."
                )
            query.setFocus()

        def reload_library():
            try:
                records = content.installed(n)
                c.check(
                    isinstance(records, dict)
                    and all(
                        isinstance(v, dict)
                        and isinstance(v.get("name"), str)
                        and "version" in v
                        and "folder" in v
                        for v in records.values()
                    ),
                    "Invalid content index.",
                )
            except (ValueError, OSError):
                empty.setText(
                    "Could not read the content index. Check modrinth.json in this server profile."
                )
                pages.setCurrentWidget(empty)
                for w in [
                    *choices,
                    kind,
                    query,
                    submit,
                    review_button,
                    remove_button,
                    link,
                ]:
                    w.setEnabled(False)
                return
            library.clear()
            library.update(records)
            reset()

        def remove():
            pid = selected()
            if pid not in library:
                return
            title = library[pid]["name"]
            if (
                QMessageBox.question(
                    self,
                    "Remove from " + n,
                    "Remove " + title + "? Back up your world before removing content.",
                )
                == QMessageBox.Yes
            ):
                self.work(lambda: content.remove(n, pid), lambda _: reload_library())

        def installed(count):
            choices[2].setChecked(True)
            query.clear()
            reload_library()
            status.setText(
                f"Installed {count} files. Start the server to load changes."
                if count
                else "The selected files are already installed."
            )

        def review(plan):
            if self.review_content(n, plan, library):
                self.work(lambda: content.apply(n, plan), installed)

        def install():
            pid = selected()
            if not pid:
                return
            if tabs.checkedId() == 2:
                content_type = (
                    "Datapacks"
                    if library[pid]["folder"] == "world/datapacks"
                    else "Automatic"
                )
            else:
                content_type = kind.currentText()
            self.work(lambda: content.plan(n, pid, content_type), review)

        def project():
            pid = selected()
            if pid:
                self.browser(
                    "https://www.curseforge.com/projects/" + pid[3:]
                    if pid.startswith("cf-")
                    else "https://modrinth.com/project/" + pid
                )

        def change_tab():
            query.clear()
            reset()

        submit = btn("Search", search)
        link = btn("Project page", project)
        remove_button = btn("Remove", remove)
        review_button = btn("Review install", install, "primary")
        query.returnPressed.connect(search)
        query.textChanged.connect(lambda _: search() if tabs.checkedId() == 2 else None)
        tabs.idClicked.connect(change_tab)
        kind.currentIndexChanged.connect(reset)
        results.currentRowChanged.connect(selection)
        results.itemDoubleClicked.connect(lambda _: install())
        layout.addLayout(
            row(*choices, None, label(f"{software}  ·  {version}", "caption"))
        )
        layout.addLayout(row(kind, query, submit))
        layout.addWidget(pages, 1)
        layout.addWidget(status)
        layout.addLayout(
            row(
                link,
                btn("Providers", lambda: self.navigate("Preferences")),
                None,
                remove_button,
                review_button,
            )
        )
        reload_library()

    def showpage(self, key):
        if key in system.SECTIONS:
            return self.open_settings(key)
        self.stop_log()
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

            def sync_controls(state=None):
                state = state or c.state(n)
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
            self.watch_log()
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
        app.setQuitOnLastWindowClosed(False)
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
