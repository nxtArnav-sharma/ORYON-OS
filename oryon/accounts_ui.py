"""Explicit owner approvals for administrative account and startup options."""

import os
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from . import accounts, pin


def administrator():
    if not hasattr(os, "getuid"):
        return False
    import grp

    try:
        return grp.getgrnam("sudo").gr_gid in os.getgroups()
    except KeyError:
        return False


ACTIONS = {
    "password": (
        "Set custom password",
        "This changes your full login and administrator password. Four digits are "
        "allowed but easy to guess, including over remote connections. Use a unique "
        "passphrase instead if possible.\n\n"
        "Your old password may still be needed for your keyring. Reset your screen PIN "
        "afterwards. Confirm your current password in Terminal and enter the new one twice.",
    ),
    "graphical": (
        "Enable graphical login",
        "Install Debian’s greetd, Cage and GTK greeter for all users? An internet "
        "connection is required. Check the package list in Terminal.\n\n"
        "At the next boot, enter your username and account password. Press Ctrl+Alt+F2 "
        "for the recovery console. To undo in that console run "
        "sudo systemctl disable greetd.service and restart.",
    ),
    "console": (
        "Restore text login",
        "Restore the original console login at next boot? This removes ORYON’s "
        "graphical login configuration and leaves the Debian packages installed.",
    ),
    "admin": (
        "Administrator Terminal",
        "This terminal has unrestricted administrator access until you exit it. "
        "Never run untrusted commands here. Other applications keep their normal "
        "permissions. Type exit or close the window when finished.",
    ),
}


def request(panel, action):
    title, notice = ACTIONS[action]
    if (
        QMessageBox.question(
            panel,
            title,
            notice,
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        != QMessageBox.Yes
    ):
        return
    if action == "admin":
        panel.spawn("foot", "--title", title, "/usr/bin/sudo", "-k", "-i")
        return
    try:
        panel.admin(title, pin.command(action))
    except ValueError as error:
        QMessageBox.warning(panel, title, str(error))


def settings(panel, card, btn):
    def button(action):
        return btn(ACTIONS[action][0] + "…", lambda: request(panel, action))

    owner = administrator()
    installed = Path("/opt/oryon/installed.pyz").is_file()
    signed = owner and installed and pin.package()
    controls = [
        btn(
            "Change password…",
            lambda: panel.spawn(
                "foot", "--hold", "--title", "Change password", "/usr/bin/passwd"
            ),
        )
    ]
    if signed:
        controls.append(button("password"))
    card(
        "Login password",
        "Set custom password accepts four digits or a passphrase. A short password "
        "also weakens administrator access. Use Change password for Debian’s normal checks."
        if signed
        else "Enter your current password in Terminal, then type the new password twice.",
        *controls,
    )
    if owner:
        card(
            "Administrator access",
            "Your account can use sudo. Authorize one terminal until you exit it. "
            "The desktop and game servers keep running as your regular user.",
            button("admin"),
        )
    if signed:
        configured = accounts.OVERRIDE.is_file()
        card(
            "Startup login",
            "Graphical login is configured for next boot. Sign in with your account password."
            if configured and accounts.DISPLAY.is_symlink()
            else "Graphical login was disabled. Remove its settings before enabling it again."
            if configured
            else "Use a graphical password prompt before your desktop opens. "
            "Your existing text login remains available on Ctrl+Alt+F1.",
            button("console" if configured else "graphical"),
        )
