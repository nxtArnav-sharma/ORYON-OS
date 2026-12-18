"""Native widgets, loaded only for interactive desktop sessions."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import VERSION, network, worlds
from . import core as c

STYLE = """
QWidget {background:#121620;color:#eaf1ff;font:14px 'DejaVu Sans';}
QLabel {background:transparent;}
QLabel#heading {font-size:27px;font-weight:bold;}
QLabel#brand {font-size:21px;font-weight:bold;color:#79f3fb;}
QLabel#hint {color:#abbad1;font-size:13px;}
QFrame#sidebar {background:#181e2c;border-right:1px solid #2e384c;}
QFrame#card {background:#1c2331;border:1px solid #354055;border-radius:11px;}
QPushButton,QComboBox,QLineEdit,QSpinBox,QListWidget,QPlainTextEdit {
 background:#222a3a;border:1px solid #3a455b;border-radius:7px;padding:9px;}
QPushButton:hover {background:#354560;}
QPushButton#primary {background:#71e9ef;color:#09131e;font-weight:bold;}
QPushButton#primary:hover {background:#a6fbff;}
QPushButton#nav {text-align:left;padding:11px;background:transparent;border:none;}
QPushButton#nav:hover {background:#273247;}
QPushButton#nav:checked {background:#43559c;color:white;}
QPushButton:disabled {color:#808aa2;}
QPlainTextEdit {font:13px monospace;background:#0e121b;color:#c6e6ed;}
QListWidget::item {padding:9px;}
QListWidget::item:selected {background:#42559a;}
"""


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


class Vista(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(116)

    def paintEvent(self, event):
        p = QPainter(self)
        p.scale(self.width() / 400, 1)
        for i in range(29):
            p.fillRect(0, i * 4, 400, 4, QColor(25 + i * 2, 30 + i * 2, 68 + i * 3))
        for x in range(55):
            p.fillRect((x * 67) % 400, (x * x * 29) % 72, 1, 1, QColor("#a4d9ff"))
        p.setBrush(QColor("#a3fbff"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(306, 14, 24 * 400 / self.width(), 24))
        for peaks, color in [
            (
                [
                    (-2, 63),
                    (77, 19),
                    (128, 69),
                    (163, 40),
                    (216, 77),
                    (266, 24),
                    (344, 74),
                    (406, 29),
                ],
                "#424779",
            ),
            (
                [
                    (-2, 38),
                    (46, 63),
                    (92, 46),
                    (153, 90),
                    (200, 60),
                    (258, 84),
                    (312, 57),
                    (351, 72),
                    (406, 33),
                ],
                "#272e56",
            ),
            (
                [
                    (-2, 74),
                    (89, 91),
                    (124, 80),
                    (196, 100),
                    (300, 81),
                    (341, 90),
                    (405, 60),
                ],
                "#151d36",
            ),
        ]:
            for (x, y), (xx, yy) in zip(peaks, peaks[1:]):
                for a in range(x, xx, 3):
                    h = int((y + (yy - y) * (a - x) / (xx - x)) / 3) * 3
                    p.fillRect(a, h, 3, 116 - h, QColor(color))
        for i in range(55):
            x = i * 8
            h = 15 + (i * 33) % 23
            for j in range(5):
                p.fillRect(
                    x - 2 * j,
                    109 - h + j * h // 5,
                    3 + 4 * j,
                    h // 5 + 2,
                    QColor("#0c1429"),
                )
            p.fillRect(x, 107, 3, 9, QColor("#0c1429"))
        p.end()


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


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ORYON OS   /   Server Manager")
        self.resize(1080, 700)
        self.job = None
        self.view = ""
        self.current = ""
        self.nav = {}
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(218)
        left = QVBoxLayout(side)
        left.setContentsMargins(18, 28, 18, 24)
        left.addWidget(label("ORYON   /   OS", "brand"))
        left.addSpacing(22)
        self.select = combo([])
        self.select.setPlaceholderText("Select server")
        left.addWidget(self.select)
        left.addSpacing(14)
        for key in (
            "Overview",
            "Server",
            "Console",
            "Options",
            "Players",
            "Worlds & backups",
            "Content",
            "Playit.gg",
            "Settings",
        ):
            b = btn(key.replace("&", "&&"), lambda k=key: self.showpage(k), "nav")
            b.setCheckable(True)
            self.nav[key] = b
            left.addWidget(b)
        left.addStretch()
        left.addWidget(label("LOCAL HOST   /   " + VERSION, "hint"))
        root.addWidget(side)
        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)
        self.reload()
        self.select.currentTextChanged.connect(lambda _: self.showpage(self.view))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.release = ""
        self.last_check = 0
        self.checker = None
        self.online = False
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.check_online)
        if sys.platform == "linux" and not os.getenv("ORYON_OFFLINE"):
            self.poll.start(30000)
            QTimer.singleShot(2500, self.check_online)

    def check_online(self):
        online = any(
            p.read_text().strip() == "up"
            for p in Path("/sys/class/net").glob("*/operstate")
            if p.parent.name != "lo"
        )
        if online and (not self.online or time.monotonic() - self.last_check >= 86400):
            if self.checker and self.checker.isRunning():
                return
            self.last_check = time.monotonic()
            self.checker = Job(network.update)
            self.checker.done.connect(self.release_available)
            self.checker.start()
        self.online = online

    def release_available(self, value, error):
        if error:
            self.last_check = time.monotonic() - 86400 + 600
        elif value:
            self.release = value
            self.nav["Settings"].setText("Settings   •   Update")

    def closeEvent(self, e):
        if (self.job and self.job.isRunning()) or (
            self.checker and self.checker.isRunning()
        ):
            e.ignore()
        else:
            e.accept()

    def work(self, fn, success=None):
        if self.job and self.job.isRunning():
            return
        self.setEnabled(False)
        self.setWindowTitle("ORYON OS   /   Working…")

        def finish():
            self.setEnabled(True)
            self.setWindowTitle("ORYON OS   /   Server Manager")
            value, error = self.result
            if error:
                QMessageBox.warning(self, "ORYON", error)
            elif success:
                success(value)
            else:
                self.showpage(self.view)

        self.job = Job(fn)
        self.job.done.connect(lambda v, e: setattr(self, "result", (v, e)))
        self.job.finished.connect(finish)
        self.job.start()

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
        d.setWindowTitle("New Java server")
        d.setMinimumWidth(440)
        f = QFormLayout(d)
        name = QLineEdit()
        software = combo(c.TYPES)
        software.setCurrentText("Vanilla")
        version = QLineEdit("1.21.4")
        ram = number(4096, 512, 65536)
        port = number(25565 + len(c.names()), 1024, 65535)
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
        f.addRow(
            label(
                "Create a profile first. Install software from the Server page. Only run trusted JARs.",
                "hint",
            )
        )
        f.addRow(
            row(btn("Cancel", d.reject), btn("Create profile", d.accept, "primary"))
        )
        if d.exec():
            args = (
                name.text(),
                software.currentText(),
                version.text(),
                port.value(),
                ram.value(),
                jar.text(),
            )
            self.work(lambda: c.create(*args), lambda _: self.reload(args[0]))

    def refresh(self):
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

    def showpage(self, key):
        self.view = key
        n = self.current = self.select.currentText()
        for k, b in self.nav.items():
            b.setChecked(k == key)
        old = self.pages.currentWidget()
        if old:
            self.pages.removeWidget(old)
            old.deleteLater()
        page = QWidget()
        self.pages.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(16)
        layout.addLayout(
            row(
                label(key, "heading"),
                None,
                btn("Refresh", lambda: self.showpage(key)),
                btn("+  New server", self.new, "primary"),
            )
        )

        def hint(text):
            layout.addWidget(label(text, "hint"))

        def info(text):
            QMessageBox.information(self, "ORYON", str(text))

        def confirm(text):
            return QMessageBox.question(self, "ORYON", text) == QMessageBox.Yes

        def openurl(u):
            QDesktopServices.openUrl(QUrl(u))

        if key == "Overview":
            layout.addWidget(Vista())
            free = shutil.disk_usage(Path.home()).free / 2**30
            stats = f"{self.select.count()} servers     ·     {free:.1f} GiB free on home volume"
            if Path("/proc/meminfo").exists():
                m = (
                    Path("/proc/meminfo")
                    .read_text()
                    .split("MemAvailable:")[1]
                    .split()[0]
                )
                stats += f"     ·     {int(m) / 2**20:.1f} GiB available RAM"
            hint(stats)
            if not c.names():
                layout.addWidget(label("Your first world starts here.", "brand"))
                hint(
                    "Create a server profile, choose your software and set a memory limit."
                )
            for name in c.names():
                cfg = c.config(name)
                card = QFrame()
                card.setObjectName("card")
                box = row(
                    label(name),
                    label(cfg["software"] + "  " + cfg["version"], "hint"),
                    label(c.state(name)),
                    btn("Manage", lambda s=name: self.reload(s)),
                )
                box.setContentsMargins(18, 12, 18, 12)
                card.setLayout(box)
                layout.addWidget(card)
        elif key == "Settings":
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
                "CurseForge key validation only. Direct CurseForge installs are not enabled."
            )
            layout.addSpacing(16)
            layout.addLayout(
                row(
                    label("ORYON OS  " + VERSION),
                    btn(
                        "Check GitHub releases",
                        lambda: self.work(
                            network.update,
                            lambda u: (
                                openurl(u) if u else info("No newer stable release")
                            ),
                        ),
                    ),
                )
            )
            if self.release:
                layout.addWidget(
                    btn(
                        "Update now  ·  Open GitHub release",
                        lambda: openurl(self.release),
                        "primary",
                    )
                )
        elif key == "Playit.gg":
            hint(
                "Manage a separately installed Playit agent. System actions may require administrator authorization."
            )
            layout.addLayout(
                row(
                    btn(
                        "Open console",
                        lambda: openurl("https://playit.gg/account/tunnels"),
                    ),
                    btn(
                        "Start agent",
                        lambda: self.work(
                            lambda: subprocess.run(
                                ["systemctl", "start", "playit"], check=True
                            )
                        ),
                    ),
                    btn(
                        "Stop agent",
                        lambda: self.work(
                            lambda: subprocess.run(
                                ["systemctl", "stop", "playit"], check=True
                            )
                        ),
                    ),
                )
            )
        elif not n:
            hint("Create a server first.")
        elif key == "Server":
            cfg = c.config(n)
            game = c.path(n) / "game"
            layout.addWidget(Vista())
            layout.addWidget(label(n + "    /    " + c.state(n), "brand"))
            hint(
                f"{cfg['software']}  {cfg['version']}     ·     Port {cfg['port']}     ·     {cfg['ram']} MiB max heap"
            )
            if not c.launcher(n):

                def install_server():
                    if cfg["software"] in ("Forge", "NeoForge") and not confirm(
                        "Download and execute the official installer with your user permissions? This may take several minutes."
                    ):
                        return
                    self.work(lambda: network.install(n))

                if cfg["software"] not in ("Quilt", "Spigot", "CraftBukkit"):
                    layout.addWidget(
                        btn("Install server software", install_server, "primary")
                    )
                else:
                    hint("Place a trusted runnable server.jar in " + str(game))

            def agree():
                if confirm("Have you read and do you agree to the Minecraft EULA?"):
                    self.work(lambda: (game / "eula.txt").write_text("eula=true\n"))

            if (
                not (game / "eula.txt").exists()
                or "eula=true" not in (game / "eula.txt").read_text().splitlines()
            ):
                layout.addLayout(
                    row(
                        btn(
                            "Read Minecraft EULA",
                            lambda: openurl("https://aka.ms/MinecraftEULA"),
                        ),
                        btn("Accept EULA", agree),
                    )
                )
            layout.addLayout(
                row(
                    btn("Start", lambda: self.work(lambda: c.start(n)), "primary"),
                    btn("Stop", lambda: self.work(lambda: c.command(n, "stop"))),
                    btn("Console", lambda: self.showpage("Console")),
                    btn(
                        "Open files",
                        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(game))),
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

            def send():
                cmd = line.text()
                self.work(lambda: c.command(n, cmd), lambda _: line.clear())

            line.returnPressed.connect(send)
            layout.addLayout(row(line, btn("Send", send, "primary")))
            self.refresh()
            return
        elif key == "Worlds & backups":
            hint(
                "Stop the server first. This preview handles the default world folder only. Use trusted archives."
            )

            def restore():
                f = QFileDialog.getOpenFileName(
                    self, "Restore world", "", "World (*.tar.gz *.tgz *.zip *.rar)"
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
            for f in sorted((c.BACKUPS / n).glob("*.zip"), reverse=True)[:8]:
                layout.addWidget(label(f.name))
        elif key == "Content":
            hint(
                "Modrinth   /   Stable compatible releases without required dependencies"
            )
            query = QLineEdit()
            query.setPlaceholderText("Search mods or plugins")
            results = QListWidget()

            def display(items):
                results.clear()
                results.addItems([title for title, _ in items])
                results.items = items

            def search():
                text = query.text()
                self.work(lambda: network.search(n, text, "Modrinth"), display)

            def install():
                if results.currentRow() >= 0 and confirm(
                    "Install this third-party code? Only install projects you trust."
                ):
                    project = results.items[results.currentRow()][1]
                    self.work(lambda: network.mod(n, project), info)

            query.returnPressed.connect(search)
            layout.addLayout(row(query, btn("Search", search)))
            layout.addWidget(results, 1)
            layout.addWidget(btn("Install selected", install, "primary"))
            return
        layout.addStretch()


def run():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    w = Window()
    w.showMaximized()
    app.exec()


def smoke():
    from unittest.mock import patch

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
        for key in win.nav:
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
        win.close()
