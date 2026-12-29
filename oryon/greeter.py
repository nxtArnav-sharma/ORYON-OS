"""Standalone, unprivileged ORYON greeter. Runs under Cage on greetd's VT."""

import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys

BASE = Path("/etc/greetd")
SESSION = "/etc/greetd/oryon-session"


def exact(sock, size):
    chunks = bytearray()
    while len(chunks) < size:
        data = sock.recv(size - len(chunks))
        if not data:
            raise ConnectionError("Login service closed")
        chunks.extend(data)
    return bytes(chunks)


def exchange(sock, kind, **fields):
    data = json.dumps(dict(type=kind, **fields)).encode()
    sock.sendall(struct.pack("=I", len(data)) + data)
    size = struct.unpack("=I", exact(sock, 4))[0]
    if not 0 < size <= 65536:
        raise ValueError("Invalid reply")
    return json.loads(exact(sock, size))


def authenticate(name, password):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(20)
        sock.connect(os.environ["GREETD_SOCK"])
        response = exchange(sock, "create_session", username=name)
        sent = False
        for _ in range(16):
            kind = response["type"]
            if kind == "success" and sent:
                if (
                    exchange(
                        sock, "start_session", cmd=[SESSION], env=["ORYON_RETURN=1"]
                    )["type"]
                    == "success"
                ):
                    return True
                break
            if kind != "auth_message":
                break
            prompt = response["auth_message_type"]
            if prompt == "secret" and not sent:
                sent = True
                response = exchange(
                    sock, "post_auth_message_response", response=password
                )
            elif prompt in ("info", "error"):
                response = exchange(sock, "post_auth_message_response")
            else:
                break
        exchange(sock, "cancel_session")
        return False


def intro():
    # greetd restarts the greeter on logout. Only play on its first start per boot.
    import tempfile

    if os.environ.get("ORYON_SKIP_INTRO") == "1":
        return
    runtime = Path(tempfile.gettempdir())
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    try:
        (runtime / ("oryon-intro-" + boot)).touch(mode=0o600, exist_ok=False)
        subprocess.run(
            [
                "/usr/bin/mpv",
                "--no-config",
                "--no-input-default-bindings",
                "--input-conf=/dev/null",
                "--no-osc",
                "--no-osd-bar",
                "--no-border",
                "--wayland-disable-vsync",
                "--vo=wlshm",
                "--ao=alsa,null",
                "--volume=0" if os.environ.get("ORYON_MUTE") == "1" else "--volume=48",
                "--really-quiet",
                "/opt/oryon/startup.mp4",
            ],
            timeout=12,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def main():
    from PySide6.QtCore import Qt, QThread
    from PySide6.QtWidgets import (
        QApplication,
        QWidget,
        QVBoxLayout,
        QLabel,
        QPushButton,
        QLineEdit,
        QFrame,
    )
    from PySide6.QtGui import QPixmap, QPainter, QColor

    name, label = json.loads((BASE / "oryon-account.json").read_text())
    app = QApplication(["oryon-login"])
    app.setQuitOnLastWindowClosed(False)

    class Check(QThread):
        def __init__(self, password):
            super().__init__()
            self.secret = password
            self.result = False
            self.error = False

        def run(self):
            try:
                self.result = authenticate(name, self.secret)
            except (OSError, KeyError, ValueError, TypeError):
                self.error = True
            finally:
                self.secret = None

    class Login(QWidget):
        def __init__(self):
            super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
            self.photo = QPixmap(str(BASE / "oryon-wallpaper.png"))
            self.worker = None
            layout = QVBoxLayout(self)
            layout.addStretch(5)

            def title(text, style=""):
                item = QLabel(text)
                item.setTextFormat(Qt.PlainText)
                item.setAlignment(Qt.AlignCenter)
                item.setStyleSheet(style)
                return item

            panel = QFrame()
            panel.setObjectName("card")
            panel.setFixedWidth(370)
            column = QVBoxLayout(panel)
            column.setContentsMargins(30, 26, 30, 24)
            column.setSpacing(12)
            column.addWidget(
                title("O R Y O N    O S", "color:#a9c9ff;font-weight:600;")
            )
            avatar = title(
                label[0].upper(),
                "font-size:34px;background:#5751cd;border-radius:34px;",
            )
            avatar.setFixedSize(68, 68)
            column.addWidget(avatar, 0, Qt.AlignHCenter)
            display = title("", "font-size:24px;font-weight:600;")
            display.setText(display.fontMetrics().elidedText(label, Qt.ElideRight, 298))
            column.addWidget(display)
            column.addWidget(title("Account  ·  " + name, "color:#c5c8dd;"))
            self.password = QLineEdit()
            self.password.setPlaceholderText("Account password")
            self.password.setAccessibleName("Account password")
            self.password.setEchoMode(QLineEdit.Password)
            self.password.setInputMethodHints(
                Qt.ImhHiddenText | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
            )
            self.password.returnPressed.connect(self.attempt)
            column.addWidget(self.password)
            self.button = QPushButton("Sign in")
            self.button.clicked.connect(self.attempt)
            column.addWidget(self.button)
            self.note = title(
                "Ctrl+Alt+F2  ·  Recovery console", "font-size:13px;color:#d0d4ed;"
            )
            self.note.setWordWrap(True)
            self.note.setMinimumHeight(48)
            column.addWidget(self.note)
            layout.addWidget(panel, 0, Qt.AlignHCenter)
            layout.addStretch(4)
            self.setStyleSheet("""
            QWidget {color:white;font:15px Inter;}
            QFrame#card {background:#20212b;border:1px solid #505265;border-radius:23px;}
            QLineEdit,QPushButton {background:#10121d;border-radius:10px;padding:11px;border:2px solid transparent;}
            QLineEdit:focus,QPushButton:focus {border-color:#9daaff;}
            QPushButton {background:#5751cd;font-weight:600;}
            QPushButton:disabled {background:#43445a;}
            """)
            self.password.setFocus()

        def paintEvent(self, event):
            p = QPainter(self)
            p.fillRect(self.rect(), QColor("#141729"))
            if not self.photo.isNull():
                image = self.photo.scaled(
                    self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
                )
                p.drawPixmap(
                    (self.width() - image.width()) // 2,
                    (self.height() - image.height()) // 2,
                    image,
                )
            p.end()

        def closeEvent(self, event):
            event.ignore()

        def attempt(self):
            if self.worker or not self.password.text():
                return
            self.worker = Check(self.password.text())
            self.password.clear()
            self.password.setEnabled(False)
            self.button.setEnabled(False)
            self.note.setText("Signing in…")
            self.worker.finished.connect(self.done)
            self.worker.start()

        def done(self):
            job, self.worker = self.worker, None
            job.deleteLater()
            if job.result:
                app.quit()
                return
            self.note.setText(
                "Login service unavailable. Press Ctrl+Alt+F2 for recovery."
                if job.error
                else "Sign-in failed. Check Caps Lock and the keyboard layout. Ctrl+Alt+F2 opens recovery."
            )
            self.password.setEnabled(True)
            self.password.setFocus()
            self.button.setEnabled(True)

    window = Login()
    window.showFullScreen()
    return app.exec()


if __name__ == "__main__":
    intro()
    sys.exit(main())
