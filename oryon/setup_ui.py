"""Native setup assistant for ORYON live sessions."""

import json
from importlib.resources import files
from pathlib import Path

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from . import dualboot, system
from .visual import memory, pix


def health():
    boot = "UEFI" if Path("/sys/firmware/efi").exists() else "Legacy BIOS"
    mem = memory()
    fields = [boot]
    if mem:
        fields.append(f"{mem[1] - mem[0]:.1f} GiB available")
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            if zone.joinpath("type").read_text().strip() in (
                "x86_pkg_temp",
                "cpu-thermal",
            ):
                fields.append(
                    f"CPU {int(zone.joinpath('temp').read_text()) / 1000:.0f} °C"
                )
                break
        except (ValueError, OSError):
            pass
    up = []
    for dev in Path("/sys/class/net").glob("*"):
        try:
            if dev.name != "lo" and (dev / "operstate").read_text().strip() == "up":
                up.append(dev.name)
        except OSError:
            pass
    fields.append(", ".join(up) or "No active link")
    return "   ·   ".join(fields)


class Assistant(QDialog):
    def __init__(self, parent):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.busy = False
        self.setWindowTitle("Set up ORYON OS")
        self.setFixedSize(
            min(620, parent.screen().availableGeometry().width() - 20),
            min(540, parent.screen().availableGeometry().height() - 20),
        )
        from PySide6.QtWidgets import QFrame

        panel = QFrame(self)
        panel.setGeometry(self.rect())
        panel.setObjectName("setup")
        panel.setStyleSheet(
            "QFrame#setup {background:#202430;border:1px solid #53596c;border-radius:22px;} QLabel{background:transparent;}"
        )
        box = QVBoxLayout(panel)
        box.setContentsMargins(32, 26, 32, 24)
        box.setSpacing(12)

        def text(size, color, bold=False):
            w = QLabel()
            w.setTextFormat(Qt.PlainText)
            w.setAlignment(Qt.AlignCenter)
            w.setWordWrap(True)
            w.setStyleSheet(
                f"font-size:{size}px;color:{color};font-weight:{600 if bold else 400};"
            )
            box.addWidget(w)
            return w

        self.step = text(12, "#79edfa", True)
        self.art = text(14, "white")
        self.art.setFixedHeight(64)
        self.title = text(26, "#ffffff", True)
        self.body = text(15, "#c8cfe0")
        self.internal = False
        self.login = QLineEdit("user")
        self.login.setMaxLength(31)
        self.login.setAccessibleName("Linux username")
        self.login.setPlaceholderText("Login name")
        box.addWidget(self.login)
        self.password = QLineEdit()
        self.repeat = QLineEdit()
        for field, hint in [
            (self.password, "Login password · four digits or a passphrase"),
            (self.repeat, "Confirm password"),
        ]:
            field.setEchoMode(QLineEdit.Password)
            field.setAccessibleName(hint)
            field.setPlaceholderText(hint)
            field.setMaxLength(128)
            box.addWidget(field)
        self.confirm = QCheckBox(
            "I have backups and verified both empty ORYON partitions."
        )
        self.confirm.setStyleSheet(
            "QCheckBox::indicator{width:17px;height:17px;border:1px solid #a0b6c9;border-radius:5px;background:#101722;}QCheckBox::indicator:checked{background:#71f4ff;border:4px solid #31505d;width:11px;height:11px;}"
        )
        box.addWidget(self.confirm)
        self.volume = QComboBox()
        box.addWidget(self.volume)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        box.addWidget(self.bar)
        self.detail = text(12, "#9caec6")
        box.addStretch()
        row = QHBoxLayout()
        box.addLayout(row)
        self.left = QPushButton()
        self.right = QPushButton()
        self.right.setObjectName("primary")
        row.addWidget(self.left)
        row.addStretch()
        self.usb = QPushButton("Install to USB…")
        self.usb.setAutoDefault(False)
        self.usb.clicked.connect(lambda: self.start("list"))
        row.addWidget(self.usb)
        row.addWidget(self.right)
        self.left.clicked.connect(self.back)
        self.right.clicked.connect(self.next_page)
        self.proc = QProcess(self)
        self.proc.finished.connect(self.process_done)
        self.proc.errorOccurred.connect(self.failed)
        self.proc.readyReadStandardOutput.connect(self.progress)
        self.welcome()

    def show_page(self, page, title, body, detail, left, right, icon):
        self.page = page
        self.usb.setVisible(page == "Setup")
        for w in (self.confirm, self.login, self.password, self.repeat):
            w.setVisible(page == "Dual boot")
        self.art.setVisible(page != "Dual boot")
        self.step.setText("O R Y O N     /     " + page.upper())
        self.art.setPixmap(
            pix(icon, "#76eaff", 62).scaledToHeight(62, Qt.SmoothTransformation)
        )
        self.title.setText(title)
        self.body.setText(body)
        self.detail.setText(detail)
        self.volume.setVisible(page == "Destination" and self.volume.count() > 0)
        self.bar.setVisible(self.busy)
        for button, name in [(self.left, left), (self.right, right)]:
            button.setText(name)
            button.setVisible(bool(name))
            button.setAutoDefault(False)
        self.left.setFocus()

    def welcome(self):
        self.internal = False
        self.password.clear()
        self.repeat.clear()
        self.confirm.setChecked(False)
        mode = (
            "Persistent storage detected."
            if system.persistent()
            else "Live session. Changes will be lost at shutdown."
        )
        self.show_page(
            "Setup",
            "Welcome to ORYON OS",
            mode
            + "\nTry the desktop, make a portable USB or check your SSD for dual boot with macOS.",
            health(),
            "Try ORYON",
            "Check dual boot…",
            "monitor",
        )

    def back(self):
        if self.page in ("Setup", "Complete"):
            self.accept()
        elif self.page == "Review":
            self.start("list")
        else:
            self.welcome()

    def next_page(self):
        if self.page in ("Setup", "Disk check"):
            self.internal = True
            self.start("scan")
        elif self.page == "Dual boot":
            if not dualboot.valid_login(self.login.text()):
                self.detail.setText(
                    "Start with a lowercase letter. Use up to 31 letters, digits, hyphens or underscores."
                )
                return
            pw = self.password.text()
            if not dualboot.valid_password(pw):
                self.detail.setText(
                    "Choose a nonempty password up to 128 UTF-8 bytes. Use printable text."
                )
                return
            if pw != self.repeat.text():
                self.detail.setText(
                    "Passwords differ. Enter the same password in both fields."
                )
                return
            if not self.confirm.isChecked():
                self.detail.setText(
                    "Confirm your backup and both empty ORYON partitions to continue."
                )
                return
            self.start(self.target)
        elif self.page == "Destination" and self.volume.count():
            self.show_page(
                "Review",
                "Confirm installation",
                self.volume.currentText()
                + "\nCopy and verify the UEFI live system. No formatting or boot order changes.",
                "The destination must be empty. Server data is not copied.",
                "Back",
                "Install ORYON",
                "hard-drive",
            )
        elif self.page == "Review":
            self.start(self.volume.currentData())
        else:
            self.start("list")

    def start(self, arg):
        self.busy = True
        self.listing = arg in ("list", "scan")
        self.buffer = b""
        self.show_page(
            "Storage",
            "Looking for drives…" if self.listing else "Installing ORYON OS…",
            "Keep AC power and installation media connected.",
            "",
            "",
            "",
            "hard-drive",
        )
        script = (
            files("oryon")
            .joinpath("dualboot.py" if self.internal else "portable.py")
            .read_text(encoding="utf8")
        )
        self.proc.start(
            "/usr/bin/sudo",
            [
                "-n",
                "/usr/bin/python3",
                "-I",
                "-c",
                script,
                arg,
                *([self.login.text()] if self.internal and not self.listing else []),
            ],
        )

        if self.internal and not self.listing:
            self.proc.write((self.password.text() + "\n").encode())
            self.proc.closeWriteChannel()
            self.password.clear()
            self.repeat.clear()
            self.confirm.setChecked(False)

    def progress(self):
        self.buffer += bytes(self.proc.readAllStandardOutput())
        if not self.listing and self.buffer:
            self.detail.setText(
                self.buffer.decode(errors="replace").splitlines()[-1][:60]
            )

    def failed(self, *args):
        self.busy = False
        self.show_page(
            "Disk check" if self.internal else "Check drive",
            "Setup stopped" if not self.listing else "No eligible destination",
            bytes(self.proc.readAllStandardError()).decode(errors="replace")[-200:]
            or self.proc.errorString(),
            "Keep APFS and the original EFI intact. Check the P3 guide."
            if self.internal
            else "Check the drive before retrying.",
            "Back",
            "Rescan",
            "hard-drive",
        )

    def process_done(self, code, status):
        self.busy = False
        self.progress()
        if code or status != QProcess.ExitStatus.NormalExit:
            self.failed()
        elif self.internal and self.listing:
            self.target, description = json.loads(self.buffer)
            self.show_page(
                "Dual boot",
                "Install alongside macOS",
                description
                + "\nOnly these two volumes will be written. APFS and OpenCore stay in place.",
                "Choose your login name. Storage is unencrypted. Short passwords are easy to guess.",
                "Back",
                "Install ORYON",
                "hard-drive",
            )
        elif self.internal:
            self.show_page(
                "Complete",
                "ORYON OS is installed",
                f"Shut down, unplug the installer, then choose ORYONBOOT in OpenCore. Sign in as {self.login.text()} with your new password.",
                "Your original EFI partition and APFS were left in place.",
                "Done",
                "",
                "hard-drive",
            )
        elif self.listing:
            self.volume.clear()
            try:
                for key, name in json.loads(self.buffer):
                    self.volume.addItem(name, key)
            except ValueError:
                return self.failed()
            self.show_page(
                "Destination",
                "Choose a USB volume" if self.volume.count() else "Connect a USB drive",
                "Use a separate empty FAT32 partition labeled ORYONUSB. Leave it unmounted. A 4 GB or larger USB stick is recommended.",
                "Only unmounted USB targets are offered. No disk will be formatted.",
                "Back",
                "Continue" if self.volume.count() else "Rescan",
                "hard-drive",
            )
        else:
            self.show_page(
                "Complete",
                "Your USB is ready",
                "Files verified. Shut down and remove the original boot medium. Select the new USB in the UEFI boot menu.",
                "This portable live copy needs separate storage to keep changes.",
                "Done",
                "",
                "hard-drive",
            )

    def reject(self):
        if not self.busy:
            super().reject()


def setup(window):
    Assistant(window).exec()
