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
)
from PySide6.QtGui import QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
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

from . import VERSION, events, host, lockscreen, panels, system, updates
from . import core as c
from .visual import DockIcon, Logo, frame, icon, shadow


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
    manager_only = False

    def __init__(self):
        super().__init__()
        self.setWindowTitle("ORYON OS")
        self.resize(1280, 800)
        self.setMinimumSize(800, 570)
        self.full = False
        self.start_drag = None
        self.nav = {}
        self.wall = QPixmap()
        self.wall_size = QSize()
        self.window, outer = frame("window", True, 0, 0)
        self.standalone_manager = bool(os.getenv("ORYON_SHELL"))
        self._settings = None
        if self.standalone_manager:
            from .visual import app_icon

            self.window.setParent(self, Qt.Window | Qt.FramelessWindowHint)
            self.window.setWindowTitle("Server Manager")
            self.window.setWindowIcon(app_icon("block"))
            self.window.setMinimumSize(690, 440)
            self.window.hide()
        else:
            self.window.setParent(self)
        self.window.installEventFilter(self)
        self.title, title = frame("bar", False, 0, 8)
        self.title.setFixedHeight(39)
        self.title.installEventFilter(self)
        title.setContentsMargins(15, 0, 15, 0)
        for color, tip, action in [
            ("#ff6158", "Close manager", self.close_manager),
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
        if self.manager_only:
            from .manager_app import send

            self.app_title = QLabel()
            bounds = self.screen().availableGeometry()
            self.window.resize(
                min(1120, bounds.width() - 46), min(720, bounds.height() - 104)
            )
            for shortcut, fn in (
                ("Ctrl+N", self.new),
                ("Ctrl+M", self.hide_app),
                ("F11", self.zoom),
                ("Ctrl+,", self.open_settings),
                ("Ctrl+U", lambda: self.open_settings("Updates")),
                ("Ctrl+B", self.browser),
            ):
                QShortcut(QKeySequence(shortcut), self.window, activated=fn)
            for shortcut, action in (
                ("Ctrl+Space", "launcher"),
                ("Ctrl+Shift+C", "quick"),
                ("Ctrl+Shift+N", "notifications"),
                ("Ctrl+Shift+W", "overview"),
                ("Ctrl+Shift+D", "customize_dock"),
                ("Ctrl+Shift+H", "hosting_mode"),
                ("Ctrl+Alt+L", "lock"),
                ("Ctrl+Shift+S", "screenshot"),
            ):
                QShortcut(
                    QKeySequence(shortcut),
                    self.window,
                    activated=lambda k=action: send("action", k),
                )
            return
        self.top, bar = frame("top", False, 0, 5)
        self.top.setParent(self)
        bar.setContentsMargins(12, 0, 12, 0)
        bar.addWidget(Logo(23))
        brand = button("ORYON OS", lambda: self.control(brand))
        brand.setStyleSheet("font-weight:750")
        brand.setToolTip("System menu")
        brand.setAccessibleName("ORYON OS system menu")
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
        if os.getenv("ORYON_SHELL"):
            from . import hosting_ui

            self.server_indicator = hosting_ui.indicator(self)
            bar.addWidget(self.server_indicator)
        for text, sym, fn in (
            ("Search   Ctrl+Space", "search", self.launcher),
            ("Control Center   Ctrl+Shift+C", "sliders-horizontal", self.quick),
        ):
            b = button("", fn, symbol=sym)
            b.setToolTip(text)
            b.setAccessibleName(text)
            if sym == "sliders-horizontal":
                self.controls_button = b
            if b.icon().isNull():
                b.setText(text.split("  ")[0])
            bar.addWidget(b)
        self.link = button("", lambda: self.navigate("Network"), symbol="ethernet-port")
        self.link.setAccessibleName("Network settings")
        bar.addWidget(self.link)
        self.battery = button("", lambda: self.navigate("Power"), symbol="battery-full")
        self.battery.setToolTip("Power settings")
        self.battery.setAccessibleName("Power settings")
        bar.addWidget(self.battery)
        self.clock = button("", self.notifications)
        self.clock.setToolTip("Notifications   Ctrl+Shift+N")
        bar.addWidget(self.clock)
        self.clocktimer = QTimer(self)
        self.clocktimer.timeout.connect(self.clocktick)
        self.clocktimer.start(20000)
        self.alerts = set()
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
            ("notepad", "Notepad", "#f8bd48", "#c57418", self.open_editor),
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
                lambda: self.open_settings(
                    self._settings.view
                    if getattr(self._settings, "parked", False)
                    else "System"
                ),
            ),
            (
                "circle-arrow-up",
                "Updates",
                "#12c9c2",
                "#116f89",
                lambda: self.navigate("Updates"),
            ),
        ]
        self.apps.extend(
            [
                ("launcher", "Applications", "#534ba9", "#483679", self.launcher),
                (
                    "trash-2",
                    "Trash",
                    "#a1b2c3",
                    "#71859c",
                    lambda: self.files().show_trash(),
                ),
            ]
        )
        order = [
            "launcher",
            "folder",
            "notepad",
            "compass",
            "terminal",
            "block",
            "network",
            "activity",
            "settings",
            "circle-arrow-up",
            "trash-2",
        ]
        self.default_order = order
        self.apps.sort(key=lambda item: order.index(item[0]))
        self.tiles = {}
        for args in self.apps:
            if args[0] == "settings":
                self.dock_separator = divider(38)
                dock.addWidget(self.dock_separator)
            tile = DockIcon(*args[:4], lambda app=args: self.activate_app(app))
            tile.setContextMenuPolicy(Qt.CustomContextMenu)
            tile.customContextMenuRequested.connect(
                lambda pos, app=args: self.tile_menu(app, pos)
            )
            self.tiles[args[0]] = tile
            dock.addWidget(tile)
        self.tiles["block"].setProperty("active", True)
        self.apply_dock()
        from .windows import Tracker

        self.windows = Tracker(self)
        from . import spaces, gestures

        self.dock_behavior = spaces.Dock(self)
        self.gestures = gestures.Gestures(self)
        self.motion = QPropertyAnimation(self.window, b"geometry", self)
        self.motion.setDuration(175)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        for key, fn in [
            ("Ctrl+N", self.new),
            ("Ctrl+Space", self.launcher),
            ("Ctrl+Shift+C", self.quick),
            ("Ctrl+Shift+N", self.notifications),
            ("Ctrl+Shift+W", self.overview),
            ("Ctrl+Shift+D", self.customize_dock),
            ("Ctrl+Alt+L", lambda: lockscreen.lock(self)),
            ("Ctrl+M", self.hide_app),
            ("F11", self.zoom),
            ("Ctrl+,", lambda: self.navigate("System")),
            ("Ctrl+B", self.browser),
            ("Ctrl+U", lambda: self.navigate("Updates")),
            ("Ctrl+Shift+H", self.hosting_mode),
            ("Ctrl+Shift+S", self.screenshot),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)
            if self.standalone_manager:
                QShortcut(QKeySequence(key), self.window, activated=fn)

    def open_editor(self, path=None):
        from .editor import open_editor

        return open_editor(self, path)

    def activate_app(self, app):
        key, _, _, _, launch = app
        if key in ("block", "folder", "terminal", "compass") and self.windows.focus(
            key
        ):
            return
        launch()

    def tile_menu(self, app, pos):
        key, title, _, _, launch = app
        menu = QMenu(self)
        menu.addAction("Open " + title, lambda: self.activate_app(app))
        if key in ("block", "folder", "terminal", "compass"):
            menu.addAction("Launch again", launch)
        if key == "block" and (
            self.window.isVisible() or getattr(self, "manager", None)
        ):
            menu.addAction("Minimize", self.hide_app)
        menu.addSeparator()
        menu.addAction("Remove from Dock", lambda: self.remove_tile(key))
        menu.addAction("Customize Dock…", self.customize_dock)
        menu.exec(self.tiles[key].mapToGlobal(pos))
        menu.deleteLater()

    def remove_tile(self, key):
        updates.flag("unpinned-" + key, True)
        self.apply_dock()

    def apply_dock(self):
        from .appearance import preference

        saved = preference("dock-order", "").split()
        order = list(
            dict.fromkeys(k for k in saved + self.default_order if k in self.tiles)
        )
        dock = self.dock.layout()
        compact = updates.flag("compact-dock")
        dock.setSpacing(2 if compact else 5)
        for i, key in enumerate(order):
            tile = self.tiles[key]
            tile.setFixedSize(44 if compact else 56, 49 if compact else 62)
            dock.insertWidget(i, tile)
            if i:
                QWidget.setTabOrder(self.tiles[order[i - 1]], tile)
        dock.insertWidget(order.index("settings"), self.dock_separator)
        self.dock_order = order
        shown = []
        for key, tile in self.tiles.items():
            pinned = not updates.flag("unpinned-" + key)
            tile.setVisible(pinned)
            if pinned:
                shown.append(key)
        self.dock_separator.setVisible(
            "settings" in shown
            and any(k in shown for k in order[: order.index("settings")])
        )
        self.dock.layout().invalidate()
        self.dock.setFixedSize(self.dock.layout().sizeHint())
        self.dock.move(
            (self.width() - self.dock.width()) // 2,
            self.height() - self.dock.height() - 10,
        )
        self.dock.setVisible(bool(shown) and (not self.full or self.window.isHidden()))
        if hasattr(self, "dock_behavior"):
            self.dock_behavior.refresh()
        self.update()

    def customize_dock(self, parent=None):
        panels.dock_settings(self, parent if isinstance(parent, QWidget) else self)

    def quick(self):
        from .quick_controls import show_controls

        show_controls(self, self.controls_button)

    def overview(self):
        from . import spaces

        spaces.overview(self)

    def notifications(self):
        panels.notifications(self)

    def notify(self, kind, subject=""):
        events.post(kind, subject)
        self.clocktick()

    def server_page(self, name, key):
        if name not in c.names():
            return self.navigate("Servers")
        self.restore_app()
        self.reload(name)
        if key != "Server":
            self.showpage(key)

    def copy_address(self, name):
        def copied(addresses):
            if not addresses:
                return QMessageBox.information(
                    self, "Network", "No local IPv4 address found."
                )
            address = addresses[0]
            if len(addresses) > 1:
                from PySide6.QtWidgets import QInputDialog

                address, ok = QInputDialog.getItem(
                    self, "Network", "Choose a local address", addresses, 0, False
                )
                if not ok:
                    return
            QApplication.clipboard().setText(address)
            QMessageBox.information(self, "Local address copied", address)

        self.work(
            lambda: [f"{ip}:{c.config(name)['port']}" for ip in system.network()[1]],
            copied,
        )

    def eventFilter(self, w, e):
        if w is self._settings and e.type() in (
            QEvent.Show,
            QEvent.Hide,
        ):
            tile = self.tiles["settings"]
            tile.setProperty(
                "active", e.type() == QEvent.Show or getattr(w, "parked", False)
            )
            tile.update()
        if (
            w is self.window
            and self.standalone_manager
            and e.type() in (QEvent.DragEnter, QEvent.Drop)
        ):
            if e.type() == QEvent.DragEnter:
                self.dragEnterEvent(e)
            else:
                self.dropEvent(e)
            return True
        if w is self.window and self.standalone_manager and e.type() == QEvent.Close:
            e.ignore()
            self.close_manager()
            return True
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
                if self.standalone_manager and self.window.windowHandle():
                    self.window.windowHandle().startSystemMove()
                    return True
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
        if (
            self._settings is None
            and hasattr(self, "theme")
            and updates.flag("auto-theme")
        ):
            from .appearance import Theme

            if Theme().light != self.theme.light:
                self.initial_style()
        if self._settings is not None:
            from . import laptop

            laptop.update_mode(self)
        if os.getenv("ORYON_SHELL"):
            try:
                disk = shutil.disk_usage(Path.home())
                current = {
                    key
                    for key, condition in (
                        ("disk", disk.free < min(disk.total // 10, 3 * 2**30)),
                        ("battery", host.critical()),
                    )
                    if condition
                }
                for key in current - self.alerts:
                    events.post(key)
                self.alerts = current
            except OSError:
                pass
        unread = events.unread()
        if unread and updates.flag("visual-alerts"):
            try:
                stamp = events.history().stat().st_mtime_ns
                if stamp != getattr(self, "_alert_stamp", 0):
                    self._alert_stamp = stamp
                    self.clock.setStyleSheet(
                        "background:#1a3962;border:2px solid #9fedff;border-radius:7px;"
                    )
                    QTimer.singleShot(
                        3500, self.clock, lambda: self.clock.setStyleSheet("")
                    )
            except OSError:
                pass
        self.clock.setAccessibleName(
            "Notifications, new activity" if unread else "Notifications"
        )
        self.clock.setText(
            ("●  " if unread else "")
            + datetime.now().strftime(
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
            (updates.SETTINGS / "scene").unlink(missing_ok=True)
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
            from . import laptop

            self.wall = (laptop.wallpaper() if custom.isNull() else custom).scaled(
                self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
        p.drawPixmap(
            (self.width() - self.wall.width()) // 2,
            (self.height() - self.wall.height()) // 2,
            self.wall,
        )
        if not self.standalone_manager and not self.window.isHidden() and not self.full:
            shadow(p, self.window.geometry())
        if not self.dock.isHidden():
            shadow(p, self.dock.geometry(), 20)
        p.end()

    def position(self, animate=False):
        w, h = self.width(), self.height()
        self.app_title.setVisible(w >= 960)
        self.top.setGeometry(0, 0, w, 32)
        self.dock.move((w - self.dock.width()) // 2, h - self.dock.height() - 10)
        if hasattr(self, "dock_behavior"):
            self.dock_behavior.refresh()
        self.side.setFixedWidth(206 if w >= 1150 else 176)
        if self.standalone_manager:
            if self.window.isHidden() and not self.full:
                self.window.resize(min(1120, w - 50), min(720, h - 142))
            return
        mx = 0 if self.full else max(8, min((w - 1000) // 2, w // 11), (w - 1260) // 2)
        my = 0 if self.full else max(8, min(35, (h - 700) // 4), (h - 950) // 2)
        target = QRect(
            mx, 32 + my, w - 2 * mx, h - 32 - 2 * my - (0 if self.full else 80)
        )
        self.dock.setVisible(
            (not self.full or self.window.isHidden())
            and any(not t.isHidden() for t in self.tiles.values())
        )
        self.motion.stop()
        if (
            animate
            and not updates.flag("reduced-motion")
            and not updates.flag("power-saver")
        ):
            self.motion.setStartValue(self.window.geometry())
            self.motion.setEndValue(target)
            self.motion.start()
        else:
            self.window.setGeometry(target)

    def resizeEvent(self, e):
        if self.manager_only:
            return
        if (e.oldSize().width() < 1024) != (e.size().width() < 1024):
            self.clocktick()
        self.position()

    def close_manager(self):
        if self.job is not None:
            return
        self.hide_app()
        if self.standalone_manager:
            page = self.pages.currentWidget()
            if page:
                self.pages.removeWidget(page)
                page.deleteLater()
            self.sync_controls = None
            self.log = None
            self.view = self.current = ""

    def open_monitor(self):
        from .monitor_window import show_monitor

        show_monitor(self)

    def hide_app(self):
        if self.motion.state() == QPropertyAnimation.Running:
            self.position()
        self.stop_log()
        self.window.hide()
        self.dock.setVisible(any(not t.isHidden() for t in self.tiles.values()))
        if hasattr(self, "timer"):
            self.timer.stop()
        self.tiles["block"].setProperty("active", False)
        self.tiles["block"].update()
        self.app_title.setText("Desktop")

    def restore_app(self):
        entering = self.window.isHidden()
        if not self.view:
            self.reload()
        if self.standalone_manager:
            if self.window.isMinimized():
                self.window.showNormal()
            self.window.show()
            self.window.raise_()
            self.window.activateWindow()
        else:
            self.window.show()
        if self.view == "Console" and self.log_proc is None:
            self.watch_log()
        self.app_title.setText("Server Manager")
        self.dock.setVisible(
            not self.full and any(not t.isHidden() for t in self.tiles.values())
        )
        if hasattr(self, "timer") and not self.timer.isActive():
            self.timer.start()
        self.tiles["block"].setProperty("active", True)
        self.tiles["block"].update()

        if entering and not self.full and not self.standalone_manager:
            target = self.window.geometry()
            self.window.setGeometry(target.adjusted(12, 30, -12, 6))
            self.position(True)

    def zoom(self):
        self.restore_app()
        if self.standalone_manager:
            if self.window.isMaximized():
                self.window.showNormal()
            else:
                self.window.showMaximized()
            return
        self.full = not self.full
        self.position(True)

    def navigate(self, key):
        if key == "Monitor":
            return self.open_monitor()
        if key in system.SECTIONS:
            return self.open_settings(key)
        self.restore_app()
        self.showpage(key)

    def menu(self, k):
        m = QMenu(self)
        choices = {
            "File": [
                ("Files", lambda: self.files()),
                ("Home", lambda: self.files(Path.home())),
                ("Terminal", lambda: self.spawn("foot")),
                ("Downloads", lambda: self.files(Path.home() / "Downloads")),
            ],
            "View": [
                ("Control Center", self.quick),
                ("Notifications", self.notifications),
                ("Customize Dock…", self.customize_dock),
                ("Overview", self.overview),
                ("System Settings", lambda: self.navigate("System")),
                ("Monitor", lambda: self.navigate("Monitor")),
            ],
            "Window": [
                ("All windows", self.overview),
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
                        f"ORYON OS {VERSION}\nArnav Sharma · Noncommercial preview\nCtrl+Space opens apps. F11 resizes the manager.",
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
        from .files import open_files

        return open_files(self, folder)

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
        d.setAttribute(Qt.WA_TranslucentBackground)
        from .appearance import Theme
        from .search import Index

        theme = Theme()
        tint = theme.accent if theme.light else theme.bright
        d.setStyleSheet(
            theme.sheet() + "QDialog#oryonSearch {background:transparent;}"
            "QPushButton#scope {padding:4px 10px;border-radius:9px;}"
            f"QPushButton#scope:checked {{background:{theme.accent};color:white;}}"
            f"QLineEdit {{border:2px solid {theme.border};padding:10px;border-radius:10px;}}"
            f"QLineEdit:focus {{border-color:{tint};}}"
        )
        d.setWindowTitle("ORYON Search")
        d.setMinimumWidth(590)
        outer = QVBoxLayout(d)
        outer.setContentsMargins(0, 0, 0, 0)
        body, lay = frame("panelBody", vertical=True)
        outer.addWidget(body)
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
        q.setPlaceholderText("Search apps, settings, servers and actions")
        q.setAccessibleName("Search ORYON")
        q.setClearButtonEnabled(True)
        lay.addWidget(q)
        filters = QHBoxLayout()
        scopes = QButtonGroup(d)
        for i, name in enumerate(("All", "Apps", "Settings", "Servers", "Actions")):
            chip = QPushButton(name)
            chip.setObjectName("scope")
            chip.setAutoDefault(False)
            chip.setCheckable(True)
            chip.setChecked(i == 0)
            chip.setAccessibleName("Search " + name.lower())
            scopes.addButton(chip, i)
            filters.addWidget(chip)
        filters.addStretch()
        lay.addLayout(filters)
        stack = QStackedWidget()
        lay.addWidget(stack)
        apps = QWidget()
        grid = QGridLayout(apps)
        grid.setVerticalSpacing(12)
        stack.addWidget(apps)
        results = QListWidget()
        results.setAccessibleName("Search results")
        stack.addWidget(results)
        entries = []
        chosen = []

        def choose(fn):
            chosen.append(fn)
            d.accept()

        terms = {"settings": "System", "circle-arrow-up": "Updates"}
        shown_apps = [app for app in self.apps if app[0] != "launcher"]
        for i, (a, title, s, f, fn) in enumerate(shown_apps):
            fn = lambda app=shown_apps[i]: self.activate_app(app)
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
            if key in ("System", "Updates"):
                entries.append(
                    (
                        SECTIONS[key][0],
                        "Settings",
                        sym,
                        lambda k=key: self.navigate(k),
                        SECTIONS[key][2],
                    )
                )
            else:
                entries.append(
                    (
                        key,
                        "Settings",
                        sym,
                        lambda k=key: self.navigate(k),
                        SECTIONS[key][2],
                    )
                )
        for title, sym, fn, keywords in (
            ("Control Center", "sliders-horizontal", self.quick, "quick controls"),
            ("Notifications", "archive", self.notifications, "quiet mode history"),
            (
                "Customize Dock",
                "layout-dashboard",
                self.customize_dock,
                "pin apps shortcuts",
            ),
            ("All windows", "monitor", self.overview, "switch window overview"),
            ("New server", "server", self.new, "create"),
        ):
            entries.append((title, "Action", sym, fn, keywords))
        for name in c.names():
            entries.append(
                (
                    name,
                    "Server",
                    "box",
                    lambda n=name: self.server_page(n, "Server"),
                    "",
                )
            )
            for title, target, symbol, keywords in (
                ("Logs", "Console", "terminal", "console"),
                ("Backups", "Backups", "archive", "back up backup restore"),
                ("Worlds", "Worlds", "box", "world"),
                ("Files", "Files", "folder", "files"),
            ):
                entries.append(
                    (
                        name + " · " + title,
                        "Server",
                        symbol,
                        lambda n=name, k=target: self.server_page(n, k),
                        keywords,
                    )
                )
            entries.append(
                (
                    "Copy local address · " + name,
                    "Action",
                    "network",
                    lambda n=name: self.copy_address(n),
                    "ip lan port",
                )
            )

        index = Index(d, [(name, keywords) for name, _, _, _, keywords in entries])
        footer = QLabel()
        footer.setObjectName("hint")
        lay.addWidget(footer)
        results.setIconSize(QSize(21, 21))
        results.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        results.setMinimumHeight(208)

        def search(text):
            category = ("", "App", "Settings", "Server", "Action")[scopes.checkedId()]
            results.clear()
            show = bool(text.strip() or category)
            stack.setCurrentIndex(int(show))
            if not show:
                footer.setText("Tab to browse apps    ·    Esc to close")
                return
            for i in index.matches(text):
                name, group, symbol, fn, keywords = entries[i]
                if category and category != group:
                    continue
                item = QListWidgetItem(icon(symbol, tint), f"{name}     ·     {group}")
                item.setData(Qt.UserRole, i)
                item.setToolTip(name)
                results.addItem(item)
            if results.count():
                results.setCurrentRow(0)
                footer.setText(
                    f"{results.count()} found    ·    ↑ ↓ to move    ·    Enter to open"
                )
            else:
                empty = QListWidgetItem(
                    "No matches in this category" if category else "No matches"
                )
                empty.setFlags(Qt.NoItemFlags)
                results.addItem(empty)
                footer.setText(
                    "Try All or a shorter search."
                    if category
                    else "Try a setting, app or server name."
                )

        def filter_changed(_):
            search(q.text())
            q.setFocus()

        scopes.idClicked.connect(filter_changed)
        search("")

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
        try:
            d.exec()
        finally:
            index.close()
            d.deleteLater()
        if chosen:
            chosen[0]()

    def session_busy(self):
        return bool(
            getattr(getattr(self, "files_window", None), "busy", False)
            or (
                getattr(self, "notepad", None) is not None
                and self.notepad.has_unsaved()
            )
            or getattr(self, "_locker", None)
            or getattr(self, "hosting_session", None)
        )

    def end_helpers(self):
        if getattr(self, "monitor_window", None):
            self.monitor_window.stop()
        self.stop_log()
        if hasattr(self, "server_indicator"):
            self.server_indicator.stop()
        for key in ("_swayidle", "_sunset"):
            child = getattr(self, key, None)
            if child:
                setattr(self, key, None)
                child.blockSignals(True)
                child.terminate()
                child.waitForFinished(1200)

    def hosting_mode(self):
        if (
            not os.getenv("ORYON_SHELL")
            or self.job
            or self.admin_task
            or self.session_busy()
        ):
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
            self.end_helpers()
            try:
                host.enter()
            except (
                OSError,
                ValueError,
                RuntimeError,
                subprocess.SubprocessError,
            ) as exc:
                from . import laptop

                lockscreen.start(self)
                laptop.start(self)
                QMessageBox.warning(self, "Hosting mode", str(exc))

    def control(self, anchor=None):
        menu = QMenu(self)
        sections = (
            ("Network", "Network"),
            ("Sound", "Sound"),
            ("Display", "Display"),
            ("Power", "Power"),
            ("System", "System Settings…"),
            ("Updates", "Software updates…"),
        )
        if anchor is not None:
            menu.addAction(self.windowIcon(), "Applications\tCtrl+Space", self.launcher)
            sections = sections[-2:]
        for key, title in sections:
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
            if lockscreen.available():
                menu.addAction("Lock screen\tCtrl+Alt+L", lambda: lockscreen.lock(self))
            menu.addSeparator()

            from .power_ui import actions

            for key, title, symbol in actions():
                menu.addAction(
                    symbol,
                    title,
                    lambda checked=False, act=key: self.request_power(act),
                )
        menu.exec(
            anchor.mapToGlobal(anchor.rect().bottomLeft())
            if anchor
            else self.cursor().pos()
        )
        menu.deleteLater()

    def request_power(self, action):
        from .power_ui import ask

        parent = (
            self._settings if self._settings and self._settings.isVisible() else self
        )
        ask(parent, action, lambda: self.job or self.admin_task or self.session_busy())
