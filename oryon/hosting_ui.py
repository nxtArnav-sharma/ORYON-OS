"""Hosting status and one-lock-session power controls on an installed ORYON desktop."""

import os
import shutil
from threading import Thread

from PySide6.QtCore import QObject, QProcess, Qt, QTimer, Signal
from PySide6.QtWidgets import QMenu, QMessageBox, QPushButton

from . import core, hosting, lockscreen, system, updates
from .visual import icon


class Status(QPushButton):
    refreshed = Signal(object)

    def __init__(self, desktop):
        super().__init__(desktop)
        self.desktop = desktop
        self.setObjectName("toplink")
        self.setIcon(icon("server"))
        self.setAccessibleName("Server status")
        self.setCursor(Qt.PointingHandCursor)
        self.rows = []
        self.reading = False
        self.clicked.connect(self.open_menu)
        self.refreshed.connect(self.update_rows)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.hide()

    def refresh(self):
        if self.timer.interval() != 20000:
            self.timer.setInterval(20000)
        if self.reading:
            return
        if not core.names():
            self.update_rows([])
            return
        self.reading = True

        def worker():
            try:
                rows = list(hosting.status())
            except OSError:
                rows = []
            try:
                self.refreshed.emit(rows)
            except RuntimeError:
                pass  # Desktop closed during the local status request.

        Thread(target=worker, daemon=True).start()

    def update_rows(self, rows):
        self.reading = False
        self.rows = rows
        running = [n for _, state, n in rows if state == "Running"]
        count = "?" if None in running else str(sum(running))
        issue = any(state in ("Failed", "Unavailable") for _, state, _ in rows)
        self.setVisible(bool(issue or running))
        text = f"{len(running)} running · {count} players"
        if issue:
            text += " · Check server status"
        self.setText(("! " if issue else "") + count)
        self.setToolTip(text + "\n? means player count unavailable")
        self.setAccessibleName("Server status · " + text)

    def open_menu(self):
        menu = QMenu(self)
        for name, state, count in self.rows:
            if state == "Running":
                state = "Players unknown" if count is None else f"{count} online"
            menu.addAction(
                f"{name}   ·   {state}",
                lambda checked=False, n=name: self.desktop.server_page(n, "Server"),
            )
        menu.addSeparator()
        menu.addAction("Refresh status", self.refresh)
        menu.addAction("Hosting and power…", lambda: self.desktop.navigate("Power"))
        menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        menu.deleteLater()


def indicator(desktop):
    return Status(desktop)


class Session(QObject):
    """When unlocked, close the watchdog pipe and restore the normal lid policy."""

    def __init__(self, desktop, host, blank):
        super().__init__(desktop)
        self.desktop = desktop
        self.host = host
        self.blank = blank
        self.guard = None
        self.idle = None
        self.message = ""
        self.locking = False
        self.locked = False

    def start(self):
        if not self.host:
            self.lock()
            return
        guard = self.guard = QProcess(self)
        guard.finished.connect(self.guard_done)
        guard.errorOccurred.connect(
            lambda error: (
                self.guard_done(1) if error == QProcess.FailedToStart else None
            )
        )
        guard.readyReadStandardOutput.connect(self.ready)
        guard.start(
            "systemd-inhibit",
            [
                "--what=handle-lid-switch:sleep:idle",
                "--mode=block",
                "--no-ask-password",
                "--who=ORYON",
                "--why=Locked hosting session",
                "/usr/local/bin/oryon",
                "lid-watch",
            ],
        )

    def ready(self):
        if (
            self.guard
            and self.guard.canReadLine()
            and bytes(self.guard.readLine()) == b"READY\n"
        ):
            self.lock()

    def lock(self):
        self.locking = True
        lockscreen.lock_ready(self.desktop, self.confirm_lock)

    def confirm_lock(self, ok):
        self.locking = False
        if not ok:
            self.message = "Screen lock was unavailable. Do not close the lid."
            self.unlock()
            return
        self.locked = True
        self.desktop._locker.finished.connect(self.unlock)
        if self.guard:
            self.guard.write(b"LOCKED\n")
        if self.blank:
            idle = self.idle = QProcess(self)
            idle.finished.connect(self.restore)
            idle.errorOccurred.connect(
                lambda error: (
                    self.restore() if error == QProcess.FailedToStart else None
                )
            )
            idle.start(
                "swayidle",
                [
                    "-w",
                    "-C",
                    "/dev/null",
                    "timeout",
                    "5",
                    "/usr/bin/wlopm --off '*'",
                    "resume",
                    "/usr/bin/wlopm --on '*'",
                ],
            )

    def unlock(self):
        self.locked = False
        if self.guard:
            self.guard.closeWriteChannel()
        if self.idle:
            self.idle.terminate()
        self.complete()

    def restore(self):
        self.idle = None
        if self.locked:
            self.message = "Display power control failed. Check swayidle and wlopm."
        QProcess.startDetached("/usr/bin/wlopm", ["--on", "*"])
        self.complete()

    def guard_done(self, code):
        if not self.guard:
            return
        if code and not self.message:
            detail = bytes(self.guard.readAllStandardError()).decode(errors="replace")
            self.message = (
                "Closed-lid hosting ended. Check server status.\n"
                + detail.strip()[-350:]
            )
        self.guard = None
        self.complete()

    def complete(self):
        if self.locked or self.locking or self.guard or self.idle:
            return
        self.desktop.hosting_session = None
        self.deleteLater()
        if self.message:
            QMessageBox.warning(self.desktop, "Hosting and power", self.message)


def launch(settings, host, blank):
    desktop = settings.desktop
    if (
        getattr(desktop, "hosting_session", None)
        or settings.busy_action()
        or desktop.job
    ):
        QMessageBox.warning(
            settings, "Power", "Wait for the current operation to finish."
        )
        return
    if host:
        problem = hosting.risk(starting=True)
        if problem:
            QMessageBox.warning(settings, "Check power and cooling", problem[1])
            return
        if (
            QMessageBox.question(
                settings,
                "Lock and host?",
                "Save your work and keep the laptop plugged in on a hard, ventilated surface. "
                "Never put it in a bag or sleeve. Wait for the lock screen before closing the lid.\n\n"
                "While locked, ORYON requests that closing the lid keeps the computer awake. "
                "If power or temperature monitoring fails, the battery discharges, or CPU temperature "
                "reaches 90 °C or a lower sensor limit, ORYON will request a graceful stop for all "
                "your servers. Unlock to end this mode. Firmware protections still apply.",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            != QMessageBox.Yes
        ):
            return
    desktop.hosting_session = Session(desktop, host, blank)
    desktop.hosting_session.start()


def power_controls(settings, layout):
    from .control_center import Toggle
    from .desktop import btn, label

    if updates.flag("hosting-fault"):
        layout.addWidget(
            label(
                "Server starts are paused after a hosting safety alert. Check the vents, cooling and "
                "power source before manually resuming normal operation. This will not start Java.",
                "hint",
            )
        )

        def reset():
            updates.flag("hosting-fault", False)
            settings.showpage("Power")

        layout.addWidget(btn("Allow server starts again", reset))
    if os.getenv("ORYON_SHELL"):
        option = Toggle("Back up on restart or shutdown")
        option.setChecked(updates.flag("shutdown-backup"))
        option.toggled.connect(lambda checked: updates.flag("shutdown-backup", checked))
        layout.addWidget(option)
        layout.addWidget(
            label(
                "Saves running servers on power requests from ORYON. Each verified ZIP is kept until you remove it. "
                "An error cancels shutdown. Configure daily backups in Server Manager → Hosting.",
                "hint",
            )
        )
    layout.addWidget(label("Locked hosting", "section"))
    if not settings.desktop or not os.getenv("ORYON_SHELL") or system.live():
        layout.addWidget(label("Available from the installed ORYON desktop.", "hint"))
        return
    values = list(hosting.temperatures())
    if values:
        layout.addWidget(label(f"CPU   ·   {max(t for t, _ in values):.0f} °C", "hint"))
    layout.addWidget(
        label(
            "Keep running servers online with the lid closed until you unlock. Requires AC power, "
            "at least 20% battery and a cool CPU. Keep vents clear.",
            "hint",
        )
    )
    lock = lockscreen.available()
    blank = bool(shutil.which("swayidle") and shutil.which("wlopm"))
    if lock and shutil.which("systemd-inhibit"):
        layout.addWidget(
            btn("Lock and host with lid closed…", lambda: launch(settings, True, blank))
        )
    if blank and lock:
        layout.addWidget(
            label(
                "The display turns off after five idle seconds while locked. "
                "Move the pointer or press Shift to wake it. Normal sleep policy applies outside hosting.",
                "hint",
            )
        )
        layout.addWidget(
            btn("Lock and turn off display", lambda: launch(settings, False, True))
        )
    else:
        layout.addWidget(
            btn(
                "Install lock and display tools…",
                lambda: settings.admin(
                    "Lock and display tools",
                    [
                        system.APT,
                        "--no-remove",
                        "install",
                        "swaylock",
                        "swayidle",
                        "wlopm",
                    ],
                ),
            )
        )
