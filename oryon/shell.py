"""Desktop frame, window controls, launcher and system menus."""

import getpass
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QDesktopServices, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import VERSION, host, system, updates
from . import core as c
from .visual import DockIcon, Logo, frame, icon, pix, shadow


def button(text, fn, style="toplink", symbol=None):
    b = QPushButton(text)
    b.setObjectName(style)
    if symbol:
        b.setIcon(icon(symbol))
    b.clicked.connect(lambda: fn())
    b.setCursor(Qt.PointingHandCursor)
    return b


def divider(height=None):
    w = QFrame()
    w.setObjectName("divider")
    if height:
        w.setFixedSize(1, height)
    else:
        w.setFixedHeight(1)
    return w


class Shell(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ORYON OS")
        self.setWindowIcon(icon("box", "#77faff"))
        self.resize(1280, 800)
        self.setMinimumSize(800, 570)
        self.full = False
        self.start_drag = None
        self.nav = {}
        self.wall = QPixmap()
        self.wall_size = QSize()
        self.window, outer = frame("window", True, 0, 0)
        self.window.setParent(self)
        self.window.installEventFilter(self)
        self.title, title = frame("bar", False, 0, 8)
        self.title.setFixedHeight(39)
        self.title.installEventFilter(self)
        title.setContentsMargins(15, 0, 15, 0)
        for color, tip, action in [
            ("#ff6158", "Close manager", self.hide_app),
            ("#ffbf42", "Minimize", self.hide_app),
            ("#2bcb66", "Maximize", self.zoom),
        ]:
            b = button("", action)
            b.setToolTip(tip)
            b.setAccessibleName(tip)
            b.setFixedSize(13, 13)
            b.setStyleSheet(
                f"QPushButton#toplink{{border-radius:6px;background:{color};padding:0}}"
            )
            title.addWidget(b)
        title.addStretch()
        self.caption = QLabel("Server Manager")
        self.caption.setObjectName("caption")
        title.addWidget(self.caption)
        title.addStretch()
        title.addSpacing(55)
        outer.addWidget(self.title)
        core = QHBoxLayout()
        core.setSpacing(0)
        outer.addLayout(core, 1)
        side, left = frame("sidebar", True, 11, 3)
        self.side = side
        brand = QHBoxLayout()
        brand.addSpacing(6)
        brand.addWidget(Logo(37))
        name = QLabel("ORYON")
        name.setObjectName("brand")
        brand.addWidget(name)
        brand.addStretch()
        left.addLayout(brand)
        left.addSpacing(7)
        for text, sym in [
            ("Overview", "layout-dashboard"),
            ("Servers", "server"),
            ("Worlds", "box"),
            ("Content", "puzzle"),
            ("Backups", "archive"),
            ("Playit.gg", "network"),
            ("Preferences", "settings"),
        ]:
            if text == "Preferences":
                left.addSpacing(6)
                left.addWidget(divider())
                left.addSpacing(6)
            b = button("  " + text, lambda k=text: self.navigate(k), "nav", sym)
            b.setIconSize(QSize(18, 18))
            b.setCheckable(True)
            self.nav[text] = b
            left.addWidget(b)
        left.addStretch()
        self.select = QComboBox()
        self.select.setPlaceholderText("Select server")
        left.addWidget(self.select)
        self.account = button(
            "  " + getpass.getuser().capitalize(), self.control, "nav", "users"
        )
        left.addWidget(divider())
        left.addWidget(self.account)
        core.addWidget(side)
        self.pages = QStackedWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.pages)
        self.scroll = scroll
        core.addWidget(scroll, 1)
        self.top, bar = frame("top", False, 0, 5)
        self.top.setParent(self)
        bar.setContentsMargins(12, 0, 12, 0)
        bar.addWidget(Logo(23))
        brand = button("ORYON OS", self.launcher)
        brand.setStyleSheet("font-weight:750")
        brand.setToolTip("Applications   Ctrl+Space")
        bar.addWidget(brand)
        bar.addWidget(divider(15))
        self.app_title = button("Server Manager", self.restore_app)
        self.app_title.setStyleSheet("font-weight:600")
        bar.addWidget(self.app_title)
        for text in ("File", "View", "Window", "Help"):
            b = button(text, lambda k=text: self.menu(k))
            bar.addWidget(b)
        bar.addStretch()
        self.opening = QLabel("Opening browser…")
        self.opening.hide()
        bar.addWidget(self.opening)
        self.browser_timer = QTimer(self)
        self.browser_timer.timeout.connect(self.check_browser)
        self.indicator = button("", lambda: self.navigate("Updates"))
        self.indicator.hide()
        bar.addWidget(self.indicator)
        for text, sym, fn in (
            ("Search   Ctrl+Space", "search", self.launcher),
            ("Control Center", "sliders-horizontal", self.control),
        ):
            b = button("", fn, symbol=sym)
            b.setToolTip(text)
            b.setAccessibleName(text)
            if b.icon().isNull():
                b.setText(text.split("  ")[0])
            bar.addWidget(b)
        self.link = button("", lambda: self.navigate("Network"), symbol="ethernet-port")
        self.link.setAccessibleName("Network settings")
        bar.addWidget(self.link)
        self.battery = button("", lambda: self.navigate("Power"), symbol="battery-full")
        self.battery.setToolTip("Power settings")
        bar.addWidget(self.battery)
        self.clock = button("", self.control)
        bar.addWidget(self.clock)
        self.clocktimer = QTimer(self)
        self.clocktimer.timeout.connect(self.clocktick)
        self.clocktimer.start(15000)
        self.clocktick()
        self.dock, dock = frame("dock", False, 5, 5)
        self.dock.setParent(self)
        dock.setContentsMargins(9, 4, 9, 2)
        self.apps = [
            (
                "block",
                "Server Manager",
                "#406545",
                "#172436",
                self.restore_app,
            ),
            ("folder", "Files", "#52abff", "#2565ce", self.files),
            ("terminal", "Terminal", "#323948", "#13151d", lambda: self.spawn("foot")),
            (
                "compass",
                "Browser",
                "#aa68ff",
                "#5816cb",
                self.browser,
            ),
            (
                "network",
                "Playit.gg",
                "#18afba",
                "#095660",
                lambda: self.navigate("Playit.gg"),
            ),
            (
                "activity",
                "Monitor",
                "#214b59",
                "#0c1b29",
                lambda: self.navigate("Monitor"),
            ),
            (
                "settings",
                "System Settings",
                "#a4b3cf",
                "#465372",
                lambda: self.navigate("System"),
            ),
            (
                "circle-arrow-up",
                "Updates",
                "#12c9c2",
                "#116f89",
                lambda: self.navigate("Updates"),
            ),
        ]
        self.tiles = {}
        for args in self.apps:
            if args[0] == "settings":
                dock.addWidget(divider(38))
            tile = DockIcon(*args)
            self.tiles[args[0]] = tile
            dock.addWidget(tile)
        self.tiles["block"].setProperty("active", True)
        self.dock.adjustSize()
        self.dock.setFixedSize(self.dock.sizeHint())
        self.motion = QPropertyAnimation(self.window, b"geometry", self)
        self.motion.setDuration(175)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        for key, fn in [
            ("Ctrl+N", self.new),
            ("Ctrl+Space", self.launcher),
            ("Ctrl+M", self.hide_app),
            ("F11", self.zoom),
            ("Ctrl+,", lambda: self.navigate("System")),
            ("Ctrl+B", self.browser),
            ("Ctrl+U", lambda: self.navigate("Updates")),
            ("Ctrl+Shift+H", self.hosting_mode),
            ("Ctrl+Shift+S", self.screenshot),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)

    def eventFilter(self, w, e):
        if w is getattr(self, "settings", None) and e.type() in (
            QEvent.Show,
            QEvent.Hide,
        ):
            tile = self.tiles["settings"]
            tile.setProperty("active", e.type() == QEvent.Show)
            tile.update()
        if w is self.window and e.type() in (
            QEvent.Move,
            QEvent.Resize,
            QEvent.Show,
            QEvent.Hide,
        ):
            self.update()
        if w is self.title:
            if e.type() == QEvent.MouseButtonDblClick:
                self.zoom()
                return True
            if e.type() == QEvent.MouseButtonPress:
                self.start_drag = e.globalPosition().toPoint() - self.window.pos()
            if (
                e.type() == QEvent.MouseMove
                and self.start_drag is not None
                and not self.full
            ):
                a = e.globalPosition().toPoint() - self.start_drag
                self.window.move(
                    max(0, min(a.x(), self.width() - self.window.width())),
                    max(32, min(a.y(), self.dock.y() - self.window.height() - 3)),
                )
            if e.type() == QEvent.MouseButtonRelease:
                self.start_drag = None
        return super().eventFilter(w, e)

    def clocktick(self):
        self.clock.setText(
            datetime.now().strftime(
                ("%a  %d %b   " if self.width() >= 1024 else "")
                + ("%I:%M %p" if updates.flag("clock12") else "%H:%M")
            )
        )
        batteries = list(Path("/sys/class/power_supply").glob("BAT*/capacity"))
        self.battery.setVisible(bool(batteries))
        if batteries:
            try:
                self.battery.setText(batteries[0].read_text().strip() + "%")
            except OSError:
                pass
        wireless = any(Path("/sys/class/net").glob("*/wireless"))
        wifi = icon("wifi") if wireless else None
        self.link.setIcon(
            wifi
            if wifi and not wifi.isNull()
            else icon("network" if wireless else "ethernet-port")
        )
        self.link.setToolTip("Network settings")

    def screenshot(self):
        folder = Path.home() / "Pictures"
        target = folder / datetime.now().strftime("ORYON-%Y%m%d-%H%M%S-%f.png")
        try:
            folder.mkdir(exist_ok=True)
            if shutil.which("grim") and os.environ.get("WAYLAND_DISPLAY"):
                system.output("grim", str(target), timeout=15)
            elif not self.grab().save(str(target)):
                raise RuntimeError("Capture failed")
            QMessageBox.information(self, "Screenshot saved", str(target))
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            QMessageBox.warning(self, "Screenshot", str(exc))

    def wallpaper(self, reset=False):
        target = updates.SETTINGS / "wallpaper"
        if reset:
            target.unlink(missing_ok=True)
        else:
            name = QFileDialog.getOpenFileName(
                self, "Wallpaper", "", "Images (*.png *.jpg *.jpeg *.webp)"
            )[0]
            if not name:
                return
            if QPixmap(name).isNull():
                return QMessageBox.warning(self, "Display", "Cannot open that image.")
            updates.atomic(target, name)
        self.wall_size = QSize()
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        if self.wall_size != self.size():
            self.wall_size = self.size()
            file = updates.SETTINGS / "wallpaper"
            custom = QPixmap(file.read_text()) if file.is_file() else QPixmap()
            self.wall = (pix("lake.png") if custom.isNull() else custom).scaled(
                self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
        p.drawPixmap(
            (self.width() - self.wall.width()) // 2,
            (self.height() - self.wall.height()) // 2,
            self.wall,
        )
        if not self.window.isHidden() and not self.full:
            shadow(p, self.window.geometry())
        if not self.dock.isHidden():
            shadow(p, self.dock.geometry(), 20)
        p.end()

    def position(self, animate=False):
        w, h = self.width(), self.height()
        self.app_title.setVisible(w >= 960)
        self.top.setGeometry(0, 0, w, 32)
        self.dock.move((w - self.dock.width()) // 2, h - self.dock.height() - 10)
        self.side.setFixedWidth(206 if w >= 1150 else 176)
        mx = 0 if self.full else max(8, min((w - 1000) // 2, w // 11), (w - 1260) // 2)
        my = 0 if self.full else max(8, min(35, (h - 700) // 4), (h - 950) // 2)
        target = QRect(
            mx, 32 + my, w - 2 * mx, h - 32 - 2 * my - (0 if self.full else 80)
        )
        self.dock.setVisible(not self.full or self.window.isHidden())
        self.motion.stop()
        if animate and not updates.flag("reduced-motion"):
            self.motion.setStartValue(self.window.geometry())
            self.motion.setEndValue(target)
            self.motion.start()
        else:
            self.window.setGeometry(target)

    def resizeEvent(self, e):
        if (e.oldSize().width() < 1024) != (e.size().width() < 1024):
            self.clocktick()
        self.position()

    def showEvent(self, event):
        self.settings.installEventFilter(self)
        super().showEvent(event)

    def hide_app(self):
        if self.motion.state() == QPropertyAnimation.Running:
            self.position()
        self.window.hide()
        self.dock.show()
        self.tiles["block"].setProperty("active", False)
        self.tiles["block"].update()
        self.app_title.setText("Desktop")

    def restore_app(self):
        self.window.show()
        self.app_title.setText("Server Manager")
        self.dock.setVisible(not self.full)
        self.tiles["block"].setProperty("active", True)
        self.tiles["block"].update()

    def zoom(self):
        self.restore_app()
        self.full = not self.full
        self.position(True)

    def navigate(self, key):
        if key in system.SECTIONS:
            return self.open_settings(key)
        self.restore_app()
        self.showpage(key)

    def menu(self, k):
        m = QMenu(self)
        choices = {
            "File": [
                ("New server", self.new),
                ("Server files", self.files),
                ("Backups", lambda: self.navigate("Backups")),
            ],
            "View": [
                ("Overview", lambda: self.navigate("Overview")),
                ("System Settings", lambda: self.navigate("System")),
                ("Server preferences", lambda: self.navigate("Preferences")),
                ("Monitor", lambda: self.navigate("Monitor")),
                ("Refresh", lambda: self.navigate(self.view)),
            ],
            "Window": [
                ("App launcher", self.launcher),
                ("Maximize / Restore", self.zoom),
                ("Minimize", self.hide_app),
            ],
            "Help": [
                (
                    "About ORYON",
                    lambda: QMessageBox.information(
                        self,
                        "ORYON OS",
                        f"Server Manager {VERSION}\nArnav Sharma · Noncommercial preview\nCtrl+Space opens apps. F11 resizes the manager.",
                    ),
                ),
                (
                    "Project",
                    lambda: self.browser("https://github.com/nxtArnav-sharma/ORYON-OS"),
                ),
                (
                    "Report issue",
                    lambda: self.browser(
                        "https://github.com/nxtArnav-sharma/ORYON-OS/issues/new"
                    ),
                ),
            ],
        }
        for title, fn in choices[k]:
            m.addAction(title, fn)
        m.exec(self.cursor().pos())
        m.deleteLater()

    def spawn(self, *cmd):
        if not shutil.which(cmd[0]):
            return QMessageBox.information(
                self, "ORYON", cmd[0] + " is unavailable in this session."
            )
        subprocess.Popen(cmd, start_new_session=True)

    def files(self, folder=None):
        p = folder or (c.path(self.current) / "game" if self.current else c.HOME)
        p.mkdir(parents=True, exist_ok=True)
        if shutil.which("pcmanfm-qt"):
            self.spawn("pcmanfm-qt", str(p))
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def browser(self, url=None):
        try:
            self.browser_process = system.launch_browser(url)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Browser", str(exc))
            return
        self.opening.show()
        self.browser_ticks = 0
        self.browser_timer.start(500)

    def check_browser(self):
        result = self.browser_process.poll()
        self.browser_ticks += 1
        if self.browser_ticks >= 22 or result is not None:
            self.opening.hide()
        if result is not None or self.browser_ticks >= 80:
            self.browser_timer.stop()
            if result and result > 0:
                QMessageBox.warning(
                    self,
                    "Browser",
                    "Browser exited with code "
                    + str(result)
                    + ". Check network settings or launch falkon from Terminal for details.",
                )

    def launcher(self):
        from .settings_window import SECTIONS

        d = QDialog(self, Qt.Dialog | Qt.FramelessWindowHint)
        d.setObjectName("oryonSearch")
        d.setStyleSheet(
            "QDialog#oryonSearch {background:#202430;border:1px solid #52596b;}"
        )
        d.setWindowTitle("ORYON Search")
        d.setMinimumWidth(560)
        lay = QVBoxLayout(d)
        lay.setContentsMargins(22, 16, 22, 22)
        lay.setSpacing(14)
        title = QHBoxLayout()
        title.addStretch()
        title.addWidget(Logo(36))
        heading = QLabel("ORYON OS")
        heading.setObjectName("brand")
        title.addWidget(heading)
        title.addStretch()
        close = QPushButton("Esc")
        close.setToolTip("Close search")
        close.setFixedWidth(54)
        close.setAutoDefault(False)
        close.clicked.connect(d.reject)
        title.insertSpacing(0, 54)
        title.addWidget(close)
        lay.addLayout(title)
        q = QLineEdit()
        q.addAction(icon("search"), QLineEdit.LeadingPosition)
        q.setPlaceholderText("Search apps, settings and servers")
        q.setClearButtonEnabled(True)
        lay.addWidget(q)
        stack = QStackedWidget()
        lay.addWidget(stack)
        apps = QWidget()
        grid = QGridLayout(apps)
        grid.setVerticalSpacing(12)
        stack.addWidget(apps)
        results = QListWidget()
        stack.addWidget(results)
        entries = []
        chosen = []

        def choose(fn):
            chosen.append(fn)
            d.accept()

        terms = {"settings": "System", "circle-arrow-up": "Updates"}
        for i, (a, title, s, f, fn) in enumerate(self.apps):
            col = QVBoxLayout()
            b = DockIcon(a, title, s, f, lambda action=fn: choose(action))
            b.setAutoDefault(False)
            l = QLabel(title)
            col.addWidget(b, 0, Qt.AlignCenter)
            col.addWidget(l, 0, Qt.AlignCenter)
            grid.addLayout(col, i // 4, i % 4)
            keywords = SECTIONS[terms[a]][2] if a in terms else ""
            entries.append(
                (title, "App", "server" if a == "block" else a, fn, keywords)
            )
        for key, sym in system.SECTIONS.items():
            if key not in ("System", "Updates"):
                entries.append(
                    (
                        key,
                        "Settings",
                        sym,
                        lambda k=key: self.navigate(k),
                        SECTIONS[key][2],
                    )
                )
        for name in c.names():
            entries.append(
                (
                    name,
                    "Server",
                    "box",
                    lambda n=name: (self.restore_app(), self.reload(n)),
                    "",
                )
            )

        def search(text):
            query = text.strip().casefold()
            results.clear()
            stack.setCurrentIndex(int(bool(query)))
            if not query:
                return
            for i, (name, group, symbol, fn, keywords) in enumerate(entries):
                if query in name.casefold() or query in keywords:
                    item = QListWidgetItem(
                        icon(symbol, "#9eb8ff"), f"{name}     ·     {group}"
                    )
                    item.setData(Qt.UserRole, i)
                    results.addItem(item)
            if results.count():
                results.setCurrentRow(0)
            else:
                empty = QListWidgetItem("No matches")
                empty.setFlags(Qt.NoItemFlags)
                results.addItem(empty)

        def activate(item):
            if item is not None and item.data(Qt.UserRole) is not None:
                choose(entries[item.data(Qt.UserRole)][3])

        q.textChanged.connect(search)
        q.returnPressed.connect(lambda: activate(results.currentItem()))
        results.itemClicked.connect(activate)
        results.itemActivated.connect(activate)
        for key, delta in (("Down", 1), ("Up", -1)):
            QShortcut(
                QKeySequence(key),
                q,
                context=Qt.WidgetShortcut,
                activated=lambda step=delta: results.setCurrentRow(
                    max(0, min(results.count() - 1, results.currentRow() + step))
                ),
            )
        q.setFocus()
        d.exec()
        d.deleteLater()
        if chosen:
            chosen[0]()

    def hosting_mode(self):
        if not os.getenv("ORYON_SHELL") or self.job or self.admin_task:
            return QMessageBox.information(
                self,
                "Hosting mode",
                "Available on the ORYON desktop when operations finish.",
            )
        if (
            QMessageBox.question(
                self,
                "Hosting mode",
                "Save work first. Switching to Hosting Mode can close all desktop apps. Running servers stay online. Press Enter to return.",
            )
            == QMessageBox.Yes
        ):
            host.enter()

    def control(self):
        menu = QMenu(self)
        for key, title in (
            ("Network", "Network"),
            ("Sound", "Sound"),
            ("Display", "Display"),
            ("Power", "Power"),
            ("System", "System Settings…"),
            ("Updates", "Software updates…"),
        ):
            if key == "System":
                menu.addSeparator()
            action = menu.addAction(icon(system.SECTIONS[key], "#9dbaff"), title)
            action.triggered.connect(lambda checked=False, k=key: self.navigate(k))
        menu.addAction(
            icon("activity"), "System monitor", lambda: self.navigate("Monitor")
        )
        if os.environ.get("ORYON_SHELL"):
            menu.addSeparator()
            menu.addAction("Hosting mode", self.hosting_mode)
            if shutil.which("swaylock") and not system.live():
                menu.addAction(
                    "Lock screen", lambda: self.spawn("swaylock", "-c", "121626")
                )
            menu.addSeparator()

            def power(action):
                if self.job or self.admin_task:
                    return QMessageBox.warning(
                        self, "Please wait", "An operation is running."
                    )
                if (
                    QMessageBox.question(
                        self,
                        "End session?",
                        "Save open files first. Stop active servers cleanly and continue?"
                        if not system.live() or system.persistent()
                        else "Unsaved live data will be lost. Continue?",
                    )
                    == QMessageBox.Yes
                ):

                    def shutdown():
                        from . import hotkeys

                        for n in c.names():
                            if c.state(n) == "Running":
                                c.exclusive(c.stop_wait)(n)
                            c.stopped(n)
                        hotkeys.power(action)

                    self.work(shutdown)

            menu.addAction("Restart…", lambda: power("reboot"))
            menu.addAction("Shut down…", lambda: power("poweroff"))
        menu.exec(self.cursor().pos())
        menu.deleteLater()
