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
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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


class Shell(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ORYON OS  /  Server Manager")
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
        shadow(self.window)
        self.title, title = frame("bar", False, 0, 8)
        self.title.setFixedHeight(37)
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
        title.addWidget(self.caption)
        title.addStretch()
        title.addSpacing(55)
        outer.addWidget(self.title)
        core = QHBoxLayout()
        core.setSpacing(0)
        outer.addLayout(core, 1)
        side, left = frame("sidebar", True, 14, 5)
        self.side = side
        brand = QHBoxLayout()
        brand.addWidget(Logo(44))
        name = QLabel("ORYON")
        name.setObjectName("brand")
        brand.addWidget(name)
        brand.addStretch()
        left.addLayout(brand)
        left.addSpacing(13)
        for text, sym in [
            ("Overview", "layout-dashboard"),
            ("Servers", "server"),
            ("Worlds", "box"),
            ("Content", "puzzle"),
            ("Backups", "archive"),
            ("Playit.gg", "network"),
            ("Preferences", "settings"),
            *system.SECTIONS.items(),
        ]:
            b = button("  " + text, lambda k=text: self.navigate(k), "nav", sym)
            b.setIconSize(QSize(18, 18))
            b.setCheckable(True)
            self.nav[text] = b
            left.addWidget(b)
        left.addStretch()
        self.back_to_manager = button(
            "  Server Manager", lambda: self.navigate("Overview"), "nav", "server"
        )
        left.addWidget(self.back_to_manager)
        self.select = QComboBox()
        self.select.setPlaceholderText("Select server")
        left.addWidget(self.select)
        self.account = button(
            "  " + getpass.getuser().capitalize(), self.control, "nav", "users"
        )
        left.addWidget(self.account)
        core.addWidget(side)
        self.pages = QStackedWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.pages)
        self.scroll = scroll
        core.addWidget(scroll, 1)
        self.top, bar = frame("top", False, 0, 6)
        self.top.setParent(self)
        bar.setContentsMargins(12, 0, 12, 0)
        bar.addWidget(Logo(23))
        brand = button("ORYON OS", self.launcher)
        brand.setStyleSheet("font-weight:750")
        bar.addWidget(brand)
        self.app_title = button("Server Manager", lambda: self.navigate("Overview"))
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
        bar.addWidget(button("", self.control, symbol="sliders-horizontal"))
        self.link = button("", self.control, symbol="ethernet-port")
        bar.addWidget(self.link)
        self.battery = button("", self.control, symbol="battery-full")
        bar.addWidget(self.battery)
        self.clock = button("", self.control)
        bar.addWidget(self.clock)
        self.clocktimer = QTimer(self)
        self.clocktimer.timeout.connect(self.clocktick)
        self.clocktimer.start(15000)
        self.clocktick()
        self.dock, dock = frame("dock", False, 5, 5)
        self.dock.setParent(self)
        dock.setContentsMargins(10, 4, 10, 4)
        self.apps = [
            (
                "block",
                "Servers",
                "#406545",
                "#172436",
                lambda: self.navigate("Overview"),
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
        for args in self.apps:
            dock.addWidget(DockIcon(*args))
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
                    max(30, min(a.y(), self.height() - self.window.height())),
                )
            if e.type() == QEvent.MouseButtonRelease:
                self.start_drag = None
        return super().eventFilter(w, e)

    def clocktick(self):
        self.clock.setText(
            datetime.now().strftime(
                "%a  %d %b   " + ("%I:%M %p" if updates.flag("clock12") else "%H:%M")
            )
        )
        batteries = list(Path("/sys/class/power_supply").glob("BAT*/capacity"))
        self.battery.setVisible(bool(batteries))
        if batteries:
            try:
                self.battery.setText(batteries[0].read_text().strip() + "%")
            except OSError:
                pass
        self.link.setToolTip("Network and system controls")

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
        except Exception as exc:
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
        p.end()

    def position(self, animate=False):
        from PySide6.QtCore import QRect

        w, h = self.width(), self.height()
        self.top.setGeometry(0, 0, w, 30)
        self.dock.move((w - self.dock.width()) // 2, h - self.dock.height() - 10)
        self.side.setFixedWidth(202 if w >= 1150 else 171)
        mx = 0 if self.full else min(max(8, (w - 1024) // 2), w // 11)
        my = 0 if self.full else min(35, max(8, (h - 700) // 4))
        target = QRect(
            mx, 30 + my, w - 2 * mx, h - 30 - 2 * my - (0 if self.full else 80)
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
        self.position()

    def hide_app(self):
        self.window.hide()
        self.dock.show()

    def zoom(self):
        self.window.show()
        self.full = not self.full
        self.position(True)

    def navigate(self, key):
        self.window.show()
        self.dock.setVisible(not self.full)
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
        d = QDialog(self)
        d.setWindowTitle("Applications")
        d.setMinimumWidth(470)
        lay = QVBoxLayout(d)
        q = QLineEdit()
        q.setPlaceholderText("Find an application")
        lay.addWidget(q)
        grid = QGridLayout()
        lay.addLayout(grid)
        buttons = []
        for i, (a, title, s, f, fn) in enumerate(self.apps):
            col = QVBoxLayout()
            b = DockIcon(a, title, s, f, lambda action=fn: (d.accept(), action()))
            l = QLabel(title)
            col.addWidget(b, 0, Qt.AlignCenter)
            col.addWidget(l, 0, Qt.AlignCenter)
            buttons.append((b, l))
            grid.addLayout(col, i // 4, i % 4)

        def search(text):
            for b, l in buttons:
                b.setEnabled(text.casefold() in l.text().casefold())
                l.setEnabled(b.isEnabled())

        q.textChanged.connect(search)
        q.returnPressed.connect(
            lambda: next((b.click() for b, l in buttons if b.isEnabled()), None)
        )
        d.exec()
        d.deleteLater()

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
                "Release the desktop and switch to the terminal? Running servers stay online. Close other apps first. Press Enter to return.",
            )
            == QMessageBox.Yes
        ):
            host.enter()

    def control(self):
        menu = QMenu(self)
        menu.addAction("Network settings", lambda: self.navigate("Network"))
        menu.addAction("Sound", lambda: self.navigate("Sound"))
        menu.addAction("System monitor", lambda: self.navigate("Monitor"))
        menu.addAction("System Settings", lambda: self.navigate("System"))
        menu.addAction("Software updates", lambda: self.navigate("Updates"))
        if os.environ.get("ORYON_SHELL"):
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
                        if system.persistent()
                        else "Unsaved live data will be lost. Continue?",
                    )
                    == QMessageBox.Yes
                ):

                    def shutdown():
                        for n in c.names():
                            if c.state(n) == "Running":
                                c.exclusive(c.stop_wait)(n)
                            c.stopped(n)
                        system.output("systemctl", action, timeout=30)

                    self.work(shutdown)

            menu.addAction("Restart…", lambda: power("reboot"))
            menu.addAction("Shut down…", lambda: power("poweroff"))
        menu.exec(self.cursor().pos())
        menu.deleteLater()
