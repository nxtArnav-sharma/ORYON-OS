"""Password input stays in a local modal dialog and private pipes."""

import os
import select
import subprocess
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QDialogButtonBox,
    QMessageBox,
)

from . import pin


def validate(current, new, repeat):
    if not current or any(c in current for c in "\r\n\0"):
        return "Enter your current account password."
    if not new.isprintable() or not 1 <= len(new.encode()) <= 128:
        return "Use 1 to 128 bytes of printable text."
    if new != repeat:
        return "The two new passwords don’t match."
    return ""


def change(current, new, custom):
    if validate(current, new, new):
        raise ValueError("Invalid password input.")
    if not custom:
        # Debian PAM reads the controlling terminal first. This child has none.
        result = subprocess.run(
            ["/usr/bin/passwd"],
            input=f"{current}\n{new}\n{new}\n".encode(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            timeout=45,
        )
        if result.returncode:
            raise ValueError(
                "Password unchanged. Check the current password and choose a stronger new one."
            )
        return
    # Keep the new password out of sudo's authentication conversation, even
    # on retry. Only send it after the signature and local account checks.
    cmd = ["/usr/bin/sudo", "-S", "-p", "ORYON-AUTH", *pin.command("custom")]
    with subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        bufsize=0,
    ) as child:
        try:
            deadline = time.monotonic() + 45
            pending = b""
            answered = False
            while True:
                remaining = deadline - time.monotonic()
                if (
                    remaining <= 0
                    or not select.select([child.stdout], [], [], remaining)[0]
                ):
                    raise ValueError("Authorization timed out.")
                chunk = os.read(child.stdout.fileno(), 2048)
                if not chunk:
                    raise ValueError(
                        "Could not authorize the password change. Check your account password and signed installation."
                    )
                pending = (pending + chunk)[-4096:]
                if b"ORYON-AUTH" in pending:
                    if answered:
                        raise ValueError("Check your current password.")
                    answered = True
                    child.stdin.write(current.encode() + b"\n")
                    pending = b""
                if b"ORYON-READY\n" in pending:
                    if not answered:
                        raise ValueError(
                            "This action requires password-based sudo authentication."
                        )
                    break
            child.communicate(new.encode() + b"\n", timeout=20)
            if child.returncode:
                raise ValueError(
                    "Password update failed. Check the account before signing out."
                )
        finally:
            if child.poll() is None:
                child.stdin.close()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()


def password_dialog(panel, custom=False):
    if panel.busy_action():
        return
    dialog = QDialog(panel)
    dialog.setWindowTitle("Set custom password" if custom else "Change password")
    dialog.setMinimumWidth(410)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 22, 24, 20)
    layout.setSpacing(10)
    title = QLabel(dialog.windowTitle())
    title.setObjectName("heading")
    layout.addWidget(title)
    note = QLabel(
        (
            "Four digits are allowed. This also changes your administrator password, so a short code is easier to guess. "
            if custom
            else "Choose a unique passphrase that meets Debian’s password rules. "
        )
        + "Keep your previous password for your keyring. Your screen PIN is separate."
    )
    note.setWordWrap(True)
    note.setMaximumWidth(425)
    note.setObjectName("hint")
    layout.addWidget(note)
    fields = []
    for caption in ["Current account password", "New password", "Repeat new password"]:
        edit = QLineEdit()
        edit.setEchoMode(QLineEdit.Password)
        edit.setAccessibleName(caption)
        edit.setPlaceholderText(caption)
        edit.setInputMethodHints(
            Qt.ImhHiddenText | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
        )
        fields.append(edit)
        layout.addWidget(edit)
    message = QLabel()
    message.setWordWrap(True)
    message.setObjectName("error")
    layout.addWidget(message)
    actions = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Save)
    actions.button(QDialogButtonBox.Save).setObjectName("primary")
    actions.button(QDialogButtonBox.Save).setDefault(True)

    def submit():
        problem = validate(*(e.text() for e in fields))
        if problem:
            message.setText(problem)
            target = (
                fields[0]
                if not fields[0].text()
                else fields[1]
                if not fields[1].text()
                else fields[2]
            )
            target.setFocus()
            target.selectAll()
        else:
            dialog.accept()

    actions.accepted.connect(submit)
    actions.rejected.connect(dialog.reject)
    layout.addWidget(actions)
    fields[0].setFocus()
    accepted = dialog.exec() == QDialog.Accepted
    if accepted:
        old, new = fields[0].text(), fields[1].text()
    for edit in fields:
        edit.clear()
    dialog.deleteLater()
    if accepted:
        panel.work(
            lambda: change(old, new, custom),
            lambda _: QMessageBox.information(
                panel,
                "Password changed",
                "Sign in with your new password. Reconfigure your screen PIN if you use one.",
            ),
        )
