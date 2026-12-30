"""Explicit owner approvals for administrative account and startup options."""

import os
from pathlib import Path

from PySide6.QtWidgets import QInputDialog, QMessageBox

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
    "cancelrename": ("Cancel login change", "Keep your current Linux username?"),
    "quietboot": (
        "Quiet startup",
        "Review a new boot menu for the separate ORYONBOOT partition? This saves the original menu and keeps the EFI compatibility option. Press Esc during the two-second countdown to see recovery options. Confirm in Terminal to write changes.",
    ),
    "restoreboot": (
        "Restore menu",
        "Review and restore the ORYONBOOT menu saved before enabling quiet startup? Confirm in Terminal to write changes.",
    ),
    "powerpolicy": (
        "Allow power controls",
        "Allow active local administrators to restart and shut down without another password? This applies to all software in their session. Other users and shutdown inhibitors still require review. Debian may install polkitd.",
    ),
    "restorepolicy": (
        "Restore defaults",
        "Remove ORYON’s local power rule?",
    ),
    "graphical": (
        "Enable graphical login",
        "Install ORYON’s preview sign-in screen with Debian’s greetd and Cage for this account? Other accounts can still use the console. Display name, mute and animation preferences are copied at setup. An internet "
        "connection is required. Check the package list in Terminal.\n\n"
        "At the next boot, check the account and enter your password. Press Ctrl+Alt+F2 "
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
        args = pin.command(action)
        if action == "graphical":
            from .appearance import display_name

            from . import updates

            args.extend(
                [
                    display_name(),
                    str(int(updates.flag("mute"))),
                    str(int(updates.flag("skip-intro"))),
                ]
            )
        panel.admin(title, args)
    except ValueError as error:
        QMessageBox.warning(panel, title, str(error))


def rename(panel):
    import getpass

    new, ok = QInputDialog.getText(
        panel,
        "Change login name",
        f"Current login   {getpass.getuser()}\nEnter a new lowercase username. Your existing home folder keeps its path.",
    )
    if not ok:
        return
    if not accounts.valid_login(new) or new == getpass.getuser():
        QMessageBox.warning(
            panel,
            "Login name",
            "Start with a lowercase letter. Use up to 31 letters, digits, hyphens or underscores. Choose a different name.",
        )
        return
    if (
        QMessageBox.question(
            panel,
            "Change login name",
            f"Sign in as {new} at next startup? Save work and back up important files first. Your password stays the same. Services tied to your old username may need updating. Confirm the name in Terminal.",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        == QMessageBox.Yes
    ):
        panel.admin("Change login name", [*pin.command("rename"), new])


def settings(panel, card, btn):
    def button(action):
        return btn(ACTIONS[action][0] + "…", lambda: request(panel, action))

    owner = administrator()
    installed = Path("/opt/oryon/installed.pyz").is_file()
    signed = owner and installed and pin.package()
    from . import password_ui

    controls = [btn("Change password…", lambda: password_ui.password_dialog(panel))]
    if signed:
        controls.append(
            btn(
                "Set custom password…", lambda: password_ui.password_dialog(panel, True)
            )
        )
    card(
        "Login password",
        "Set custom password accepts four digits or a passphrase. A short password "
        "also weakens administrator access. Use Change password for Debian’s normal checks."
        if signed
        else "Enter your current password and type your new password twice.",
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
        card(
            "Restart and shut down",
            "An active local administrator can authorize everyday power actions for this device. No unrestricted access is granted to the desktop.",
            button("powerpolicy"),
            button("restorepolicy"),
        )
        if Path("/dev/disk/by-label/ORYONBOOT").exists():
            card(
                "Boot menu",
                "Choose Installed system automatically. Press Esc as ORYON starts to show the menu. Firmware warnings may still appear.",
                button("quietboot"),
                button("restoreboot"),
            )
        configured = accounts.OVERRIDE.is_file()
        if accounts.UNIT_FILE.is_file():
            card(
                "Login change scheduled",
                "Restart to apply the new login before signing in. Cancel here before restarting.",
                button("cancelrename"),
            )
        elif not configured:
            card(
                "Linux username",
                "Change your sign-in name at next startup. The existing home folder and server paths stay in place.",
                btn("Change login name…", lambda: rename(panel)),
            )
        card(
            "Startup login · Preview",
            "Graphical login is configured for next boot. Sign in with your account password."
            if configured and accounts.DISPLAY.is_symlink()
            else "Graphical login was disabled. Remove its settings before enabling it again."
            if configured
            else "Play the startup movie and chime before a full-screen password prompt. The sign-in screen shows the display name saved at setup. "
            "Keep text login during troubleshooting. Ctrl+Alt+F2 opens the recovery console.",
            button("console" if configured else "graphical"),
        )
