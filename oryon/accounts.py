"""Signed local account actions. Executed by pin.BOOTSTRAP in isolated Python."""

import getpass
import os
import subprocess
import sys
from pathlib import Path

BASE = Path("/etc/greetd")
OVERRIDE = Path("/etc/systemd/system/greetd.service.d/80-oryon.conf")
DISPLAY = Path("/etc/systemd/system/display-manager.service")
UNIT = "greetd.service"
CONFIG = """[terminal]
vt = 7
switch = true

[default_session]
command = "/usr/bin/env WLR_RENDERER=pixman /usr/bin/cage -s -- /usr/bin/gtkgreet -s /etc/greetd/oryon.css -c /etc/greetd/oryon-session"
user = "_greetd"
"""
SERVICE = """[Service]
ExecStart=
ExecStart=/usr/sbin/greetd --config /etc/greetd/oryon.toml
"""
SESSION = """#!/bin/sh
set -eu
if [ -x /opt/oryon/console-session ]; then
    exec /opt/oryon/console-session
fi
# Installed P3 images have the compositor command only in the tty1 login script.
export WLR_RENDERER=pixman QT_QPA_PLATFORM=wayland QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu
export XDG_SESSION_TYPE=wayland
exec /usr/bin/labwc
"""
CSS = """
window {
    background-color: #161a30;
    background-image: url("file:///etc/greetd/oryon-wallpaper.png");
    background-position: center;
    background-size: cover;
}
box#body {
    padding: 36px;
    background-color: #20212a;
    border: 1px solid #41424e;
    border-radius: 20px;
    font-family: Inter, sans-serif;
    font-size: 16px;
}
box#body label { color: #f7f8fc; }
box#body entry {
    color: #f7f8fc;
    background: #161720;
    border: 1px solid #505367;
    border-radius: 10px;
    padding: 9px 14px;
}
box#body entry:focus { border-color: #9a9bff; }
box#body button {
    background: #6663d9;
    border: none;
    color: white;
    border-radius: 9px;
    padding: 8px 14px;
}
"""


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def local_user(uid):
    """Only the invoking local administrator, never a supplied account name."""
    entries = [
        line.split(":")
        for line in Path("/etc/passwd").read_text().splitlines()
        if line.split(":")[2:3] == [str(uid)]
    ]
    if not 1000 <= uid < 65534 or len(entries) != 1:
        raise ValueError("An unambiguous local desktop account is required.")
    name = entries[0][0]
    with Path("/etc/shadow").open() as rows:
        if not any(line.startswith(name + ":$") for line in rows):
            raise ValueError("Use an unlocked account with a login password.")
    return name


def password(name):
    # Never pass credentials in argv, Qt state, logs or a temporary file.
    print("Changing your full sign-in and administrator password.")
    print("Short passwords are easy to guess. Use a long, unique passphrase.")
    first = getpass.getpass("New password: ")
    if not first.isprintable() or not 1 <= len(first.encode()) <= 128:
        raise ValueError("Use 1 to 128 bytes of printable text.")
    if first != getpass.getpass("Repeat new password: "):
        raise ValueError("Passwords differ. Nothing was changed.")
    run("/usr/sbin/chpasswd", "-c", "YESCRYPT", input=f"{name}:{first}\n".encode())
    print("Password changed. Reset your screen PIN if previously enabled.")


def require_installation():
    if (
        not all(
            Path(p).is_file()
            for p in (
                "/opt/oryon/installed.pyz",
                "/opt/oryon/session",
                "/usr/bin/labwc",
            )
        )
        or any(Path(p).is_dir() for p in ("/run/live/medium", "/lib/live/mount/medium"))
        or 'VERSION_ID="13"' not in Path("/etc/os-release").read_text().splitlines()
        or not Path("/etc/debian_version").is_file()
    ):
        raise ValueError("This action requires an installed ORYON Debian 13 desktop.")


def files(wallpaper):
    return [
        (BASE / "oryon-wallpaper.png", wallpaper, 0o644),
        (BASE / "oryon.css", CSS.encode(), 0o644),
        (BASE / "oryon-session", SESSION.encode(), 0o755),
        (BASE / "oryon.toml", CONFIG.encode(), 0o644),
        (OVERRIDE, SERVICE.encode(), 0o644),
    ]


def disable():
    # Never stop a live session from its own greeter.
    if DISPLAY.is_symlink() and DISPLAY.resolve().name != UNIT:
        raise ValueError("Another display manager is active. No changes made.")
    if OVERRIDE.read_bytes() != SERVICE.encode():
        raise ValueError("Custom login configuration detected. No changes made.")
    run("/usr/bin/systemctl", "disable", UNIT)
    for path, _, _ in reversed(files(b"")):
        path.unlink(missing_ok=True)
    if not any(OVERRIDE.parent.iterdir()):
        OVERRIDE.parent.rmdir()
    run("/usr/bin/systemctl", "daemon-reload")
    print("Text login will resume at the next boot. Debian packages were retained.")


def enable(wallpaper):
    import pwd

    manager_paths = [
        DISPLAY,
        Path("/etc/X11/default-display-manager"),
        Path("/run/systemd/system/display-manager.service"),
        OVERRIDE.parent,
    ]
    if any(os.path.lexists(path) for path in manager_paths):
        raise ValueError("Another login manager or configuration is present.")
    if any(os.path.lexists(path) for path, _, _ in files(wallpaper)):
        raise ValueError("Existing ORYON login files detected.")
    if (
        subprocess.check_output(
            ["/usr/bin/systemctl", "get-default"], text=True
        ).strip()
        != "graphical.target"
    ):
        raise ValueError("A graphical boot target is required.")
    if (
        subprocess.run(["/usr/bin/systemctl", "is-active", "--quiet", UNIT]).returncode
        == 0
    ):
        raise ValueError("A greeter is already active.")
    run("/usr/bin/apt-get", "update")
    created = []
    try:
        # The Debian 13 greetd package enables display-manager.service on install.
        # Its default configuration remains intact. Activate only at next boot.
        run(
            "/usr/bin/apt-get",
            "--no-remove",
            "--no-install-recommends",
            "install",
            "cage",
            "gtkgreet",
            "greetd",
        )
        if (
            any(
                not os.access(path, os.X_OK)
                for path in ("/usr/bin/cage", "/usr/bin/gtkgreet", "/usr/sbin/greetd")
            )
            or not pwd.getpwnam("_greetd").pw_uid
        ):
            raise ValueError("Missing Debian login components.")
        OVERRIDE.parent.mkdir()
        OVERRIDE.parent.chmod(0o755)
        for path, data, mode in files(wallpaper):
            with path.open("xb") as out:
                created.append(path)
                out.write(data)
                os.fchmod(out.fileno(), mode)
        run("/usr/bin/systemctl", "daemon-reload")
        run("/usr/bin/systemctl", "enable", UNIT)
        if not DISPLAY.is_symlink() or DISPLAY.resolve().name != UNIT:
            raise ValueError("The graphical login service could not be enabled.")
    except BaseException:
        if DISPLAY.is_symlink() and DISPLAY.resolve().name == UNIT:
            subprocess.run(["/usr/bin/systemctl", "disable", UNIT])
        for path in reversed(created):
            path.unlink(missing_ok=True)
        if OVERRIDE.parent.exists() and not any(OVERRIDE.parent.iterdir()):
            OVERRIDE.parent.rmdir()
        subprocess.run(["/usr/bin/systemctl", "daemon-reload"])
        raise
    print("Graphical login enabled for next boot. Ctrl+Alt+F2 opens a rescue console.")


def configure(action, uid, payload):
    if os.geteuid() != 0 or not sys.stdin.isatty():
        raise SystemExit("Authorize this action in a local terminal.")
    os.environ.update(HOME="/root", TERM="xterm-256color", LANG="C.UTF-8")
    os.umask(0o022)
    try:
        require_installation()
        name = local_user(uid)
        if action == "password":
            password(name)
        elif action == "graphical":
            enable(payload)
        elif action == "console":
            disable()
        else:
            raise ValueError("Unknown account action.")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print("Account setup stopped.", error, file=sys.stderr)
        input("Press Enter to close.")
        raise SystemExit(1)
    input("Press Enter to close.")
