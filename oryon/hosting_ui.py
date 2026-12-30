"""Hosting status and one-lock-session power controls on an installed ORYON desktop."""

import os
import shutil
from threading import Thread

from PySide6.QtCore import QObject, QProcess, Qt, QTimer, Signal
from PySide6.QtWidgets import QMenu, QMessageBox, QPushButton

from . import core, hosting, lockscreen, system, updates, native
from .visual import icon


class Status(QPushButton):
    refreshed = Signal(object)
    details = Signal(object)

    def __init__(self, desktop):
        super().__init__(desktop)
        self.desktop = desktop
        self.setObjectName("toplink")
        self.setIcon(icon("server"))
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Server status")
        self.states = {}
        self.proc = None
        self.ready = self.reading = self.loading = False
        self.actions = {}
        self.clicked.connect(self.open_menu)
        self.refreshed.connect(self.fallback_result)
        self.details.connect(self.player_result)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(20000)
        self.setText("0")
        QTimer.singleShot(600, self, self.refresh)

    def streaming(self):
        return self.ready and self.proc is not None

    def stop(self):
        self.timer.stop()
        if self.proc is not None:
            native.stop(self.proc)
            self.proc = None
        self.ready = False

    def refresh(self):
        names = core.names()
        if not names:
            if self.proc is not None:
                self.stop()
                self.timer.start(20000)
            self.publish({})
            return
        if self.proc is None and not self.reading:
            self.proc = native.watch(self, self.snapshot)
        if self.proc is not None and (not self.ready or list(self.states) == names):
            return
        if not self.reading:
            self.reading = True

            def read():
                try:
                    states = core.states(names)
                except Exception:
                    states = dict.fromkeys(names, "Unavailable")
                try:
                    self.refreshed.emit(states)
                except RuntimeError:
                    pass

            Thread(target=read, daemon=True).start()

    def fallback_result(self, states):
        self.reading = False
        if not self.streaming() or list(self.states) != list(states):
            self.publish(states)

    def snapshot(self, states):
        if states is None:
            self.proc = None
            self.ready = False
            self.publish(dict.fromkeys(core.names(), "Unavailable"))
            return
        self.ready = True
        self.publish({n: states.get(n, "Stopped") for n in core.names()})

    def publish(self, states):
        change = self.states != states
        self.states = states
        count = list(states.values()).count("Running")
        issue = any(v in ("Failed", "Unavailable") for v in states.values())
        text = f"{count} of {len(states)} servers running"
        if issue:
            text += " · Check server status"
        self.setText(("! " if issue else "") + str(count))
        self.setToolTip(text)
        self.setAccessibleName("Server status · " + text)
        if change:
            self.desktop.server_changes(states)

    def player_result(self, rows):
        self.loading = False
        for name, state, count in rows:
            if name in self.actions and self.states.get(name) == state:
                if count is not None:
                    suffix = f"{count} online"
                elif state == "Running":
                    suffix = "Running · count unavailable"
                else:
                    continue
                self.actions[name].setText(f"{name}    ·    {suffix}")

    def open_menu(self):
        self.refresh()
        menu = QMenu(self)
        menu.setMinimumWidth(290)
        running = list(self.states.values()).count("Running")
        menu.addSection(f"Minecraft servers    ·    {running} running")
        for name, state in self.states.items():
            self.actions[name] = menu.addAction(
                f"{name}    ·    {state}",
                lambda checked=False, n=name: self.desktop.server_page(n, "Server"),
            )
        if not self.states:
            menu.addAction("New server…", self.desktop.new)
        if "Running" in self.states.values() and not self.loading:
            self.loading = True

            def read():
                try:
                    rows = list(hosting.status(batch=True))
                except Exception:
                    rows = []
                try:
                    self.details.emit(rows)
                except RuntimeError:
                    pass

            Thread(target=read, daemon=True).start()
        menu.addSeparator()
        menu.addAction("Open Server Manager", self.desktop.restore_app)
        menu.addAction("System Monitor", self.desktop.open_monitor)
        menu.addAction("Hosting and power…", lambda: self.desktop.navigate("Power"))
        menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        self.actions.clear()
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
