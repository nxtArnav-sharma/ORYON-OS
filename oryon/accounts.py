"""Signed local account actions. Executed by pin.BOOTSTRAP in isolated Python."""

import hashlib
import tempfile
import getpass
import json
import re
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

[general]
source_profile = false

[default_session]
command = "/usr/bin/env WLR_RENDERER=pixman QT_QPA_PLATFORM=wayland /usr/bin/cage -s -- /usr/bin/python3 -I /etc/greetd/oryon-greeter.py"
user = "_greetd"
"""
SERVICE = """[Service]
ExecStart=
ExecStart=/usr/sbin/greetd --config /etc/greetd/oryon.toml
"""
SESSION = """#!/bin/sh
set -eu
export ORYON_RETURN=1
if [ -x /opt/oryon/console-session ]; then
    exec /opt/oryon/console-session
fi
# Installed P3 images have the compositor command only in the tty1 login script.
export WLR_RENDERER=pixman QT_QPA_PLATFORM=wayland QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu
export XDG_SESSION_TYPE=wayland
exec /usr/bin/labwc
"""
POLICY = Path("/etc/polkit-1/rules.d/49-oryon-local-power.rules")
RULE = """polkit.addRule(function(action, subject) {
    if (subject.local && subject.active && subject.isInGroup("sudo") &&
        (action.id == "org.freedesktop.login1.power-off" ||
         action.id == "org.freedesktop.login1.reboot")) {
        return polkit.Result.YES;
    }
});
"""


# Offline login changes never run in the desktop process or during update.
RENAME = Path("/var/lib/oryon-rename")
UNIT_FILE = Path("/etc/systemd/system/oryon-rename.service")
WANTS = UNIT_FILE.parent / "multi-user.target.wants" / UNIT_FILE.name
RENAME_SERVICE = """[Unit]
Description=ORYON approved login change
After=local-fs.target
Before=systemd-user-sessions.service getty@tty1.service display-manager.service
[Service]
Type=oneshot
UMask=0077
ExecStart=/var/lib/oryon-rename/apply apply-account
"""


def valid_login(name):
    return bool(re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", name))


def rename_login(uid, name, new, engine):
    import grp
    import pwd

    if not valid_login(name) or not valid_login(new) or name == new:
        raise ValueError("Choose a different lowercase login name.")
    if any(
        os.path.lexists(p) for p in (DISPLAY, OVERRIDE, BASE / "oryon-account.json")
    ):
        raise ValueError(
            "Restore text login first. Re-enable graphical login after restarting."
        )
    if name not in grp.getgrnam("sudo").gr_mem:
        raise ValueError("Requires a local sudo account.")
    for login in (name, new):
        for folder in (
            "/var/lib/systemd/linger",
            "/var/spool/cron/crontabs",
            "/var/mail",
        ):
            if os.path.lexists(Path(folder) / login):
                raise ValueError(
                    "This account has scheduled jobs, mail or lingering services. Rename unavailable."
                )
    try:
        pwd.getpwnam(new)
    except KeyError:
        pass
    else:
        raise ValueError("That login name is taken.")
    home = Path(pwd.getpwuid(uid).pw_dir)
    if home.parent != Path("/home") or home.is_symlink() or home.stat().st_uid != uid:
        raise ValueError("Unexpected home directory.")
    if Path("/home") / new != home and os.path.lexists(Path("/home") / new):
        raise ValueError("Another home directory already uses that name.")
    if not engine.startswith(b"\x7fELF") or len(engine) > 10 * 1024**2:
        raise ValueError("Invalid package.")
    print(f"At next startup, sign in as {new} instead of {name}.")
    print(f"Your password, UID, group and existing files at {home} stay in place.")
    if input("Type the new login name to confirm: ") != new:
        raise ValueError("Cancelled.")
    RENAME.mkdir(mode=0o700)
    created = []
    try:
        for path, data, mode in (
            (RENAME / "apply", engine, 0o700),
            (RENAME / "plan", f"{uid} {name} {new}\n".encode(), 0o600),
            (UNIT_FILE, RENAME_SERVICE.encode(), 0o644),
        ):
            with path.open("xb") as out:
                created.append(path)
                os.fchmod(out.fileno(), mode)
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        WANTS.symlink_to(UNIT_FILE)
    except OSError:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        RENAME.rmdir()
        raise
    print(
        "Scheduled. Restart when ready. If the change is refused, use your previous login."
    )


def cancel_login(uid, name):
    plan = RENAME / "plan"
    if (
        RENAME.is_symlink()
        or RENAME.stat().st_uid
        or not plan.read_text().startswith(f"{uid} {name} ")
        or WANTS.readlink() != UNIT_FILE
        or UNIT_FILE.read_text() != RENAME_SERVICE
    ):
        raise ValueError("Unexpected pending change.")
    for path in (WANTS, UNIT_FILE, plan, RENAME / "apply"):
        path.unlink()
    RENAME.rmdir()
    print("Login change cancelled.")


def power_policy(enable):
    if enable:
        if POLICY.exists() and not POLICY.is_symlink() and POLICY.read_text() == RULE:
            print("Local power controls are already enabled.")
            return
        if (
            not Path("/usr/lib/polkit-1/polkitd").is_file()
            and not Path("/usr/libexec/polkitd").is_file()
        ):
            run("/usr/bin/apt-get", "update")
            run(
                "/usr/bin/apt-get",
                "--no-remove",
                "--no-install-recommends",
                "install",
                "polkitd",
            )
        with POLICY.open("x") as out:
            out.write(RULE)
            os.fchmod(out.fileno(), 0o644)
    elif not POLICY.is_symlink() and POLICY.read_text() == RULE:
        POLICY.unlink()
    else:
        raise ValueError("Custom power configuration detected. No changes made.")
    print("Local power policy updated.")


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


def files(payload):
    wallpaper, program, account = payload
    flags = " ".join(
        f"{key}=1"
        for key in ("ORYON_MUTE", "ORYON_SKIP_INTRO")
        if os.environ.get(key) == "1"
    )
    config = CONFIG.replace("env WLR", f"env {flags} WLR") if flags else CONFIG
    return [
        (BASE / "oryon-wallpaper.png", wallpaper, 0o644),
        (BASE / "oryon-greeter.py", program, 0o644),
        (BASE / "oryon-account.json", account, 0o644),
        (BASE / "oryon-session", SESSION.encode(), 0o755),
        (BASE / "oryon.toml", config.encode(), 0o644),
        (OVERRIDE, SERVICE.encode(), 0o644),
    ]


def disable():
    # Never stop a live session from its own greeter.
    if DISPLAY.is_symlink() and DISPLAY.resolve().name != UNIT:
        raise ValueError("Another display manager is active. No changes made.")
    if OVERRIDE.read_bytes() != SERVICE.encode():
        raise ValueError("Custom login configuration detected. No changes made.")
    run("/usr/bin/systemctl", "disable", UNIT)
    for path, _, _ in reversed(files((b"", b"", b""))):
        path.unlink(missing_ok=True)
    (BASE / "oryon.css").unlink(missing_ok=True)
    if not any(OVERRIDE.parent.iterdir()):
        OVERRIDE.parent.rmdir()
    run("/usr/bin/systemctl", "daemon-reload")
    print("Text login will resume at the next boot. Debian packages were retained.")


STARTUP = Path("/opt/oryon/session")
P3_SHA = "2a4e72e356c68c410c8aca43fb9777f3890259e6f209b8fbf5e2a1f5bdc27e2c"


def prepare_intro():
    # Only the stock P3 launcher predates the return-from-login guard.
    content = STARTUP.read_bytes()
    if b"ORYON_RETURN" in content:
        return
    if STARTUP.is_symlink() or hashlib.sha256(content).hexdigest() != P3_SHA:
        raise ValueError("Unrecognized startup script. Keep text login enabled.")
    updated = content.replace(
        b"if [ ! -f", b'if [ -z "${ORYON_RETURN:-}" ] && [ ! -f', 1
    )
    with tempfile.NamedTemporaryFile(dir=STARTUP.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(updated)
            os.fchmod(out.fileno(), 0o755)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            temp.replace(STARTUP)
        finally:
            temp.unlink(missing_ok=True)


def enable(payload):
    import pwd

    manager_paths = [
        DISPLAY,
        Path("/etc/X11/default-display-manager"),
        Path("/run/systemd/system/display-manager.service"),
        OVERRIDE.parent,
    ]
    if any(os.path.lexists(path) for path in manager_paths):
        raise ValueError("Another login manager or configuration is present.")
    if any(os.path.lexists(path) for path, _, _ in files(payload)):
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
        mask = Path("/run/systemd/system/greetd.service")
        if os.path.lexists(mask) or os.path.lexists(
            "/etc/systemd/system/greetd.service"
        ):
            raise ValueError("A local login service override is present.")
        run("/usr/bin/systemctl", "mask", "--runtime", UNIT)
        try:
            run(
                "/usr/bin/apt-get",
                "--no-remove",
                "--no-install-recommends",
                "install",
                "cage",
                "greetd",
            )
        finally:
            run("/usr/bin/systemctl", "unmask", "--runtime", UNIT)
        if (
            any(
                not os.access(path, os.X_OK)
                for path in ("/usr/bin/cage", "/usr/bin/python3", "/usr/sbin/greetd")
            )
            or not pwd.getpwnam("_greetd").pw_uid
        ):
            raise ValueError("Missing Debian login components.")
        prepare_intro()
        OVERRIDE.parent.mkdir()
        OVERRIDE.parent.chmod(0o755)
        for path, data, mode in files(payload):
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
    if os.geteuid() != 0 or (action != "custom" and not sys.stdin.isatty()):
        raise SystemExit("Authorize this action in a local terminal.")
    os.environ.update(HOME="/root", TERM="xterm-256color", LANG="C.UTF-8")
    os.umask(0o022)
    try:
        require_installation()
        name = local_user(uid)
        if action == "custom":
            print("ORYON-READY", flush=True)
            line = sys.stdin.buffer.readline(130)
            if not line.endswith(b"\n"):
                raise ValueError("Incomplete request.")
            value = line[:-1].decode()
            if not value.isprintable() or not 1 <= len(value.encode()) <= 128:
                raise ValueError("Invalid input.")
            run(
                "/usr/sbin/chpasswd",
                "-c",
                "YESCRYPT",
                input=name.encode() + b":" + line,
            )
            return
        if action in ("quietboot", "restoreboot"):
            scope = {"__name__": "verified_menu"}
            exec(compile(payload, "oryon/dualboot.py", "exec"), scope)
            scope["adjust_startup"](action == "restoreboot")
        elif action in ("powerpolicy", "restorepolicy"):
            power_policy(action == "powerpolicy")
        elif action == "password":
            password(name)
        elif action == "rename":
            rename_login(uid, name, os.environ.get("ORYON_LOGIN", ""), payload)
        elif action == "cancelrename":
            cancel_login(uid, name)
        elif action == "graphical":
            if os.path.lexists(RENAME):
                raise ValueError("Finish or cancel the pending login change first.")
            if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", name):
                raise ValueError("Unrecognized local account.")
            label = os.environ.get("ORYON_DISPLAY", name)
            if not label.isprintable() or not 1 <= len(label) <= 24:
                label = name
            enable((*payload, json.dumps([name, label]).encode()))
        elif action == "console":
            disable()
        else:
            raise ValueError("Unknown account action.")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print("Account setup stopped.", error, file=sys.stderr)
        if action != "custom":
            input("Press Enter to close.")
        raise SystemExit(1)
    input("Press Enter to close.")
