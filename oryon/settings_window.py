"""Separate native settings surface. The server manager never owns its page state."""

import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import VERSION, appearance, assist, network, system, updates
from .control_center import ControlCenter, Toggle
from .desktop import Job, btn, label, row
from .shell import Shell
from .search import Index
from .visual import STYLE, frame, icon, pix

# A section's search terms include the names of controls inside it.
SECTIONS = {
    "System": (
        "General",
        "#78869e",
        "system about time date password user account setup profile name avatar pin lock idle login startup graphical administrator terminal sudo restart reboot shutdown shut down power permissions boot menu quiet",
    ),
    "Network": ("Network", "#2083e8", "wifi wi-fi ethernet internet bluetooth"),
    "Sound": ("Sound", "#dd5864", "volume audio startup chime mute"),
    "Display": (
        "Display",
        "#675bd1",
        "resolution wallpaper brightness text motion night light",
    ),
    "Appearance": (
        "Appearance",
        "#965cd6",
        "accent color colour theme dark light wallpaper",
    ),
    "Accessibility": (
        "Accessibility",
        "#2372ce",
        "vision high contrast larger text reduce motion keyboard screen reader orca speech trackpad touchpad natural scrolling tap to click gesture gestures zoom cursor slow sticky filters",
    ),
    "Power": (
        "Power",
        "#26a65f",
        "battery sleep energy hosting restart reboot shutdown shut down",
    ),
    "Storage": ("Storage", "#d9872d", "disk space files backups"),
    "Updates": (
        "Software Update",
        "#3779dc",
        "github desktop debian updates upgrade diagnostics recovery",
    ),
}

PANEL_STYLE = """
QFrame#settingsRail {background:#242832;border-right:1px solid #383d49;border-top-left-radius:14px;border-bottom-left-radius:14px;}
QFrame#card {background:#252933;border:1px solid #373b46;border-radius:12px;}
QLabel#section {font-size:16px;font-weight:600;}
QLabel#heading {font-size:23px;font-weight:650;}
QLabel#hint {color:#b9bfcc;}
QPushButton {padding:6px 10px;border-radius:7px;background:#363b49;border:1px solid #474d59;}
QPushButton:hover {background:#434957;}
QPushButton#primary,QPushButton#setting:checked {background:#2568cc;color:white;border-color:#2568cc;}
QPushButton#primary:hover {background:#307ce4;}
QPushButton:disabled,QPushButton#primary:disabled {background:#30343b;color:#9299ad;}
QPushButton#setting {padding:6px 8px;text-align:left;border:none;background:transparent;}
QPushButton#setting:hover {background:#373e4d;}
QPushButton#setting:checked:hover {background:#307ce4;}
QLineEdit#filter {background:#171b23;border:1px solid #414552;padding:6px 8px;}
QLineEdit#filter:focus {border-color:#538ced;}
QSlider::groove:horizontal {height:6px;background:#454956;border-radius:3px;}
QSlider::sub-page:horizontal {background:#4689f2;border-radius:3px;}
QSlider::handle:horizontal {width:16px;margin:-5px 0;background:#eff3ff;border-radius:8px;}
QSlider:horizontal {min-height:22px;}
"""


def tile(symbol, color):
    pm = QPixmap(48, 48)
    pm.fill(Qt.transparent)
    paint = QPainter(pm)
    paint.setRenderHint(QPainter.Antialiasing)
    paint.setPen(Qt.NoPen)
    paint.setBrush(QColor(color))
    paint.drawRoundedRect(pm.rect(), 12, 12)
    paint.drawPixmap(7, 7, 34, 34, pix(symbol, "#ffffff"))
    paint.end()
    return QIcon(pm)


class TitleBar(QWidget):
    def __init__(self, panel):
        super().__init__()
        bar = QHBoxLayout(self)
        bar.setContentsMargins(15, 0, 15, 0)
        bar.setSpacing(8)
        self.setFixedHeight(37)
        for caption, color, action in (
            ("Close", "#ff6059", panel.close),
            ("Minimize", "#ffbf44", panel.minimize_panel),
            ("Zoom", "#29ca50", self.zoom),
        ):
            dot = btn("", action)
            dot.setFixedSize(13, 13)
            dot.setAccessibleName(caption)
            dot.setToolTip(caption)
            dot.setStyleSheet(
                f"QPushButton {{padding:0;border:0;border-radius:6px;background:{color};}} QPushButton:hover,QPushButton:focus {{border:2px solid #ffffff;}}"
            )
            bar.addWidget(dot)
        bar.addSpacing(8)
        panel.history_buttons = []
        for name, symbol, delta, shortcut in (
            ("Back", "‹", -1, "Alt+Left"),
            ("Forward", "›", 1, "Alt+Right"),
        ):
            arrow = btn(symbol, lambda step=delta: panel.history_step(step))
            arrow.setFixedSize(28, 26)
            arrow.setAccessibleName(name)
            arrow.setToolTip(name + "   " + shortcut)
            arrow.setStyleSheet(
                "QPushButton{font-size:21px;padding:0;border-radius:6px;}"
            )
            arrow.setEnabled(False)
            QShortcut(shortcut, panel, activated=arrow.click)
            panel.history_buttons.append(arrow)
            bar.addWidget(arrow)
        bar.addStretch()
        title = label(panel.windowTitle(), "caption")
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        panel.windowTitleChanged.connect(title.setText)
        bar.addWidget(title)
        bar.addStretch()
        bar.addSpacing(135)

    def zoom(self):
        window = self.window()
        window.showNormal() if window.isMaximized() else window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.window().windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.zoom()


class SettingsWindow(ControlCenter, QWidget):
    progress = Signal(str)
    # These utility methods have no manager state when supplied with a path.
    spawn = Shell.spawn
    files = Shell.files

    def __init__(self, desktop=None):
        super().__init__(desktop, Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.desktop = desktop
        self.setWindowTitle("System Settings")
        self.setWindowIcon(icon("settings"))
        self.setObjectName("systemSettings")
        area = self.screen().availableGeometry()
        self.resize(min(900, area.width() - 24), min(648, area.height() - 168))
        self.setMinimumSize(640, 460)
        self.view = ""
        self.history = []
        self.history_pos = -1
        self.job = self.release = self.checker = None
        self.status = "Check for a signed ORYON desktop and Server Manager update."
        self.online = False
        self.last_check = 0
        self.progress.connect(self.progress_message)
        self.upgrading = False
        self.init_controls()
        self.apply_text()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.check_online)
        if desktop and sys.platform == "linux" and not os.getenv("ORYON_OFFLINE"):
            self.poll.start(30000)
            QTimer.singleShot(2500, self.check_online)

    def paintEvent(self, event):
        # Wayland leaves translucent top-level widgets unfilled on some Qt builds.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor(self.theme.border))
        painter.setBrush(QColor(self.theme.background))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 15, 15)
        painter.end()

    def apply_profile(self):
        if self.desktop and hasattr(self.desktop, "account"):
            account = self.desktop.account
            name = appearance.display_name()
            short = account.fontMetrics().elidedText(name, Qt.ElideRight, 107)
            account.setText("  " + short.replace("&", "&&"))
            account.setAccessibleName(name)
            account.setToolTip(name)
            account.setIcon(appearance.badge(self.theme.accent, name))

    def apply_text(self):
        from PySide6.QtWidgets import QApplication

        self.theme = appearance.Theme()
        app = QApplication.instance()
        style = self.theme.global_style(STYLE) + assist.colors(False)
        if style != app.styleSheet():
            app.setStyleSheet(style)
        app.setProperty("oryonLight", self.theme.light)
        if self.desktop:
            self.desktop.pages.setStyleSheet(
                self.theme.manager() + assist.colors(self.theme.light)
            )
            if getattr(self.desktop, "monitor_window", None):
                self.desktop.monitor_window.apply_theme()
        self.apply_profile()
        if hasattr(self, "content"):
            self.content.setStyleSheet(
                self.theme.panel(PANEL_STYLE) + assist.colors(self.theme.light)
            )
        self.update()

    def build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        # Keep settings colors local. Dialogs parented to this window keep
        # the desktop palette, including the power confirmation.
        self.content = QWidget()
        self.content.setStyleSheet(
            self.theme.panel(PANEL_STYLE) + assist.colors(self.theme.light)
        )
        outer.addWidget(self.content)
        stack = QVBoxLayout(self.content)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(0)
        stack.addWidget(TitleBar(self))
        body = QHBoxLayout()
        stack.addLayout(body, 1)
        body.setSpacing(0)
        rail, left = frame("settingsRail", True, 12, 4)
        rail.setFixedWidth(210)
        body.addWidget(rail)
        self.query = QLineEdit()
        self.query.setObjectName("filter")
        self.query.setPlaceholderText("Search settings")
        self.query.setAccessibleName("Search settings")
        self.query.setClearButtonEnabled(True)
        self.index = Index(self, [(name, tags) for name, _, tags in SECTIONS.values()])
        self.query.textChanged.connect(self.filter_sections)
        self.query.returnPressed.connect(self.open_match)
        left.addWidget(self.query)
        left.addSpacing(10)
        categories = self.categories = QScrollArea()
        categories.setWidgetResizable(True)
        categories.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        categories.setFocusPolicy(Qt.NoFocus)
        left.addWidget(categories, 1)
        choices = QWidget()
        items = QVBoxLayout(choices)
        items.setContentsMargins(0, 0, 0, 0)
        items.setSpacing(4)
        categories.setWidget(choices)
        self.nav = {}
        for key, (name, color, _) in SECTIONS.items():
            b = btn("  " + name, lambda k=key: self.open_section(k), "setting")
            b.setCheckable(True)
            b.setAccessibleName(name)
            b.setIcon(tile(system.SECTIONS[key], color))
            b.setIconSize(QSize(23, 23))
            b.setCursor(Qt.PointingHandCursor)
            self.nav[key] = b
            items.addWidget(b)
        self.no_matches = label("No matching settings", "hint")
        self.no_matches.hide()
        items.addWidget(self.no_matches)
        items.addStretch()
        left.addWidget(label("ORYON OS   " + VERSION, "muted"))
        self.scroll = QScrollArea()
        self.scroll.setAccessibleName("Settings controls")
        self.scroll.setWidgetResizable(True)
        body.addWidget(self.scroll, 1)
        QShortcut("Ctrl+F", self, activated=self.query.setFocus)
        QShortcut("Ctrl+M", self, activated=self.minimize_panel)
        QShortcut("Ctrl+W", self, activated=self.close)
        QShortcut("Ctrl+PgDown", self, activated=lambda: self.step(1))
        QShortcut("Ctrl+PgUp", self, activated=lambda: self.step(-1))

    def step(self, delta):
        keys = list(self.nav)
        key = keys[(keys.index(self.view) + delta) % len(keys)]
        self.open_section(key)
        self.nav[key].setFocus()

    def filter_sections(self, text):
        self.matches = self.index.matches(text)
        for i, button in enumerate(self.nav.values()):
            button.setVisible(i in self.matches)
        self.no_matches.setVisible(not self.matches)
        if not text:
            self.index.close()

    def open_match(self):
        matches = getattr(self, "matches", [0])
        if matches:
            self.open_section(list(self.nav)[matches[0]])

    def hideEvent(self, event):
        if hasattr(self, "index"):
            self.index.close()
        super().hideEvent(event)

    def minimize_panel(self):
        # labwc can minimize the fullscreen parent alongside a transient.
        # Keep the desktop mapped and the live page intact for Dock restore.
        if self.desktop is None:
            self.showMinimized()
        else:
            self.parked = True
            self.hide()

    def open_section(self, key):
        resume = getattr(self, "parked", False) and self.view == key
        self.parked = False
        if not self.layout():
            self.build_ui()
        self.query.clear()
        if not resume and (not self.job or not self.view):
            self.showpage(key)
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    navigate = open_section

    def history_step(self, delta):
        dest = self.history_pos + delta
        if self.job or not 0 <= dest < len(self.history):
            return
        self.history_pos = dest
        self.open_section(self.history[dest])

    def showpage(self, key):
        if not self.history or self.history[self.history_pos] != key:
            self.history = (self.history[: self.history_pos + 1] + [key])[-30:]
            self.history_pos = len(self.history) - 1
        self.history_buttons[0].setEnabled(self.history_pos > 0)
        self.history_buttons[1].setEnabled(self.history_pos + 1 < len(self.history))
        self.view = key
        for name, button in self.nav.items():
            button.setChecked(name == key)
        self.categories.ensureWidgetVisible(self.nav[key], 0, 4)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)
        layout.setContentsMargins(22, 18, 22, 20)
        layout.addLayout(
            row(
                label(SECTIONS[key][0], "heading"),
                None,
                btn("Refresh", lambda: self.showpage(key)),
            )
        )

        def toggle(text, name):
            box = Toggle(text)
            box.setChecked(updates.flag(name))
            box.toggled.connect(lambda on: updates.flag(name, on))
            layout.addWidget(box)
            return box

        self.system_view(key, layout, toggle)
        layout.addStretch()
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.scroll.setWidget(page)
        self.scroll.verticalScrollBar().setValue(0)

    def busy_action(self):
        return (
            self.admin_task or self.job or (self.checker and self.checker.isRunning())
        )

    def closeEvent(self, event):
        self.parked = False
        if self.busy_action() and not self.desktop:
            event.ignore()
        else:
            event.accept()

    def work(self, fn, success=None):
        if self.job is not None:
            return
        self.setEnabled(False)
        self.setWindowTitle("System Settings  ·  Working…")
        self.job = Job(fn)
        self.success = success
        self.job.done.connect(self.receive)
        self.job.finished.connect(self.finish)
        self.job.start()

    def receive(self, value, error):
        self.result = value, error

    def progress_message(self, text):
        if self.upgrading:
            self.status = text
            if self.view == "Updates":
                self.showpage("Updates")

    def upgrade(self, item):
        if self.job or self.admin_task:
            return
        self.upgrading = True
        self.work(lambda: updates.install(item, self.progress.emit), self.updated)

    def finish(self):
        self.setEnabled(True)
        self.setWindowTitle("System Settings")
        value, error = self.result
        callback = self.success
        self.success = self.job = None
        if self.upgrading:
            self.upgrading = False
            if error:
                self.status = "Update failed. Your current version is still active."
                if self.view == "Updates":
                    self.showpage("Updates")
        if error:
            QMessageBox.warning(self, "System Settings", error)
        elif callback:
            callback(value)
        elif self.view:
            self.showpage(self.view)

    def check_online(self, force=False):
        if self.job or self.admin_task or (self.checker and self.checker.isRunning()):
            return
        try:
            online = force or any(
                p.read_text().strip() == "up"
                for p in Path("/sys/class/net").glob("*/operstate")
                if p.parent.name != "lo"
            )
        except OSError:
            return
        if force or (
            online and (not self.online or time.monotonic() - self.last_check >= 86400)
        ):
            self.last_check = time.monotonic()
            self.release = None
            self.checker = Job(updates.release)
            self.checker.done.connect(self.release_available)
            self.status = "Checking GitHub Releases…"
            if self.view == "Updates":
                self.showpage("Updates")
            self.checker.start()
        self.online = online

    def release_available(self, value, error):
        self.status = error or (
            "Version " + value[0] + " available."
            if value
            else "No newer release found."
        ) + time.strftime("   ·   %H:%M")
        self.release = value
        if self.desktop:
            self.desktop.indicator.setVisible(bool(value))
            if value:
                self.desktop.indicator.setText("Update " + value[0])
                self.desktop.notify("update", value[0])
        if self.view == "Updates" and not self.job:
            self.showpage("Updates")
        if error:
            self.last_check = time.monotonic() - 85800
        elif (
            value and updates.flag("automatic") and not self.job and not self.admin_task
        ):
            self.upgrade(value)

    def updated(self, version):
        self.release = None
        self.status = f"Version {version} selected. Restart the desktop to apply."
        if self.desktop:
            self.desktop.indicator.hide()
        if self.view == "Updates":
            self.showpage("Updates")
        if (
            not self.desktop
            or self.desktop.job
            or self.admin_task
            or self.desktop.session_busy()
        ):
            QMessageBox.information(self, "Update ready", self.status)
            return
        if (
            QMessageBox.question(
                self.desktop,
                "Update ready",
                f"Version {version} is ready. Restart the desktop now? Save any open edits first. Running servers stay online.",
            )
            == QMessageBox.Yes
        ):
            if self.desktop.session_busy() or self.desktop.job:
                return QMessageBox.information(
                    self,
                    "Update ready",
                    "Finish pending work before restarting the desktop.",
                )
            self.desktop.end_helpers()
            os.execv("/usr/local/bin/oryon", ["oryon", "gui"])

    def release_card(self, card, toggle):
        actions = []
        if self.release:
            release = self.release
            actions.append(
                btn(
                    "Update now",
                    lambda: self.upgrade(release),
                    "primary",
                )
            )
        actions.append(
            btn(
                "Check GitHub releases",
                lambda: self.check_online(True),
                "" if actions else "primary",
            )
        )
        if (updates.ROOT / "previous").exists():
            actions.append(
                btn("Roll back", lambda: self.work(updates.rollback, self.updated))
            )
        for action in actions:
            action.setEnabled(not self.admin_task)
        box = card(
            "ORYON desktop and Server Manager   " + VERSION, self.status, *actions
        )
        from . import recovery

        if self.upgrading:
            from PySide6.QtWidgets import QProgressBar

            stage = QProgressBar()
            stage.setRange(0, 0)
            stage.setAccessibleName(self.status)
            box.addWidget(stage)
        box.addWidget(btn("Review desktop diagnostics…", lambda: recovery.show(self)))
        active = updates.ROOT / "active"
        if active.is_file():
            selected = active.read_text().strip()
            stamp = time.strftime(
                "%d %b %Y at %H:%M", time.localtime(active.stat().st_mtime)
            )
            message = (
                f"Signed update active since {stamp}"
                if selected == VERSION
                else f"Version {selected} selected on {stamp}. Restart the desktop to apply."
            )
            box.addWidget(label(message, "hint"))
        if self.release and self.release[2]:
            box.addWidget(label(self.release[2], "hint"))
        if self.desktop:
            box.addWidget(
                btn(
                    "Release notes",
                    lambda: self.desktop.browser(
                        "https://github.com/" + network.REPO + "/releases"
                    ),
                )
            )
        toggle(
            "Install signed ORYON updates automatically",
            "automatic",
        )
