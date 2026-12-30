"""The desktop and Server Manager communicate over their private process pipes."""

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QSocketNotifier
from PySide6.QtWidgets import QApplication, QMessageBox

from . import core, system, tasks
from .desktop import Window

PREFIX = "ORYON-UI "


class DesktopSession(Window):
    """Launch one manager on demand. A failed manager never exits the shell."""

    manager = None
    manager_busy = False

    def launch_manager(self, page="", server=""):
        if self.manager is None:
            proc = QProcess(self)
            self.manager = proc
            proc.setProcessChannelMode(QProcess.ForwardedErrorChannel)
            proc.readyReadStandardOutput.connect(self.manager_messages)
            proc.finished.connect(self.manager_finished)
            proc.errorOccurred.connect(self.launch_error)
            program, *args = tasks.command("manager_app")
            proc.start(program, args)
        if self.manager:
            self.manager.write((json.dumps([page, server]) + "\n").encode())

    def launch_error(self, reason):
        if reason == QProcess.FailedToStart:
            self.manager_finished(1)

    def manager_finished(self, code, *_):
        proc, self.manager = self.manager, None
        if proc is None:
            return
        proc.deleteLater()
        self.manager_busy = False
        self.mark_manager(False)
        self.server_indicator.refresh()
        if code:
            QMessageBox.warning(
                self,
                "Server Manager",
                "Server Manager closed unexpectedly. Check the server list before retrying an import.",
            )

    def mark_manager(self, active):
        self.tiles["block"].setProperty("active", active)
        self.tiles["block"].update()
        self.app_title.setText("Server Manager" if active else "Desktop")

    def manager_messages(self):
        while self.manager and self.manager.canReadLine():
            line = bytes(self.manager.readLine()).decode("utf8", "replace")
            if not line.startswith(PREFIX):
                continue
            try:
                key, arg = json.loads(line[len(PREFIX) :])
            except (ValueError, TypeError):
                continue
            if key == "busy":
                self.manager_busy = bool(arg)
                if not arg:
                    self.server_indicator.refresh()
            elif key == "visible":
                self.mark_manager(arg)
            elif key == "settings" and arg in system.SECTIONS:
                self.open_settings(arg)
            elif key == "files":
                self.files(Path(arg) if arg else None)
            elif key == "browser" and (not arg or arg.startswith("https://")):
                self.browser(arg or None)
            elif key == "action" and arg == "lock":
                from . import lockscreen

                lockscreen.lock(self)
            elif key == "action" and arg in (
                "launcher",
                "overview",
                "quick",
                "notifications",
                "hosting_mode",
                "screenshot",
                "open_monitor",
                "customize_dock",
            ):
                getattr(self, arg)()

    def restore_app(self):
        self.launch_manager()

    def server_page(self, name, key):
        self.launch_manager(key, name)

    def new(self):
        self.launch_manager("new")

    def navigate(self, key):
        if key in system.SECTIONS or key == "Monitor":
            return super().navigate(key)
        self.launch_manager(key)

    def zoom(self):
        self.launch_manager("zoom")

    def hide_app(self):
        if self.manager:
            self.launch_manager("minimize")
        else:
            super().hide_app()

    def session_busy(self):
        return self.manager_busy or super().session_busy()

    def end_helpers(self):
        if self.manager:
            proc = self.manager
            proc.closeWriteChannel()
            proc.waitForFinished(1500)
        super().end_helpers()


def send(key, arg=""):
    print(PREFIX + json.dumps([key, arg]), flush=True)


class ServerManager(Window):
    manager_only = True

    def open_settings(self, key="System"):
        send("settings", key)

    def files(self, folder=None):
        send("files", str(folder) if folder else "")

    def browser(self, url=None):
        send("browser", url or "")

    def hosting_mode(self):
        send("action", "hosting_mode")

    def control(self, *_):
        self.open_settings()

    def open_monitor(self):
        send("action", "open_monitor")

    def notify(self, kind, subject=""):
        from . import events

        events.post(kind, subject)

    def close_manager(self):
        if self.job is None:
            QApplication.quit()

    def hide_app(self):
        self.window.showMinimized()
        send("visible", False)

    def restore_app(self):
        if not self.view:
            self.reload()
        if self.window.isMinimized():
            self.window.showNormal()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        if not self.timer.isActive():
            self.timer.start()
        send("visible", True)

    def handle(self, key, name):
        if key == "minimize":
            return self.hide_app()
        if modal := QApplication.activeModalWidget():
            modal.raise_()
            modal.activateWindow()
            return
        self.restore_app()
        if self.job:
            return
        if key == "zoom":
            self.zoom()
        elif key == "new":
            self.new()
        elif name and name in core.names():
            self.server_page(name, key)
        elif key:
            self.showpage(key)

    def watch_parent(self):
        self.pending = b""
        self.reader = QSocketNotifier(0, QSocketNotifier.Read, self)
        self.reader.activated.connect(self.commands)

    def commands(self, *_):
        data = os.read(0, 8192)
        if not data:
            self.reader.setEnabled(False)
            QApplication.quit()
            return
        self.pending += data
        while b"\n" in self.pending:
            line, self.pending = self.pending.split(b"\n", 1)
            key, name = json.loads(line)
            self.handle(key, name)


def run():
    from .visual import app_icon

    app = QApplication(["oryon-manager"])
    app.setApplicationName("org.oryonos.ServerManager")
    app.setDesktopFileName("org.oryonos.ServerManager")
    app.setApplicationDisplayName("Server Manager")
    app.setWindowIcon(app_icon("block"))
    app.setQuitOnLastWindowClosed(False)
    w = ServerManager()
    w.watch_parent()
    app.aboutToQuit.connect(w.end_helpers)
    sys.exit(app.exec())
