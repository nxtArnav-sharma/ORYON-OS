"""Power actions for a local ORYON session. Server operations always run as the owner."""

import json
import os
import subprocess
import sys
from contextlib import ExitStack

from . import core, native, updates

ACTIONS = {"reboot": "Restart", "poweroff": "Shut Down"}


BUS = (
    "/usr/bin/busctl",
    "--system",
    "--allow-interactive-authorization=no",
    "--json=short",
    "call",
    "org.freedesktop.login1",
    "/org/freedesktop/login1",
    "org.freedesktop.login1.Manager",
)


def command(action):
    core.check(action in ACTIONS, "Unknown power action.")
    # SD_LOGIND_ROOT_CHECK_INHIBITORS. systemctl under sudo mistakes the
    # requesting user's own tty for another user on P3.
    method = "RebootWithFlags" if action == "reboot" else "PowerOffWithFlags"
    return (*BUS, method, "t", "1")


def login(method):
    data = subprocess.check_output(
        [*BUS, method],
        timeout=6,
        text=True,
        stderr=subprocess.PIPE,
    )
    return json.loads(data)["data"][0]


def check_session():
    inhibitors = login("ListInhibitors")
    sessions = login("ListSessions")
    uid = os.getuid() if hasattr(os, "getuid") else -1
    result = native.request(
        "device",
        "power",
        {
            "uid": uid,
            "inhibitors": [[row[0], row[3]] for row in inhibitors],
            "sessions": [row[1] for row in sessions],
        },
    )
    if isinstance(result, list) and len(result) == 2 and type(result[1]) is int:
        reason, index = result
        if reason == "inhibitor" and 0 <= index < len(inhibitors):
            _, who, why, *_ = inhibitors[index]
            raise RuntimeError(f"{who} is preventing shutdown. {why}")
        if reason == "session" and 0 <= index < len(sessions):
            name = sessions[index][2]
            raise RuntimeError(f"{name} is also signed in. Ask them to sign out first.")
    # A native veto can stop the request. A missing, malformed or stale
    # all-clear must never override a real blocker in the logind snapshot.
    for what, who, why, mode, *_ in inhibitors:
        if "shutdown" in what.split(":") and mode.startswith("block"):
            raise RuntimeError(f"{who} is preventing shutdown. {why}")
    for _, other, name, *_ in sessions:
        if other != uid:
            raise RuntimeError(f"{name} is also signed in. Ask them to sign out first.")


def running():
    active = []
    for name in core.names():
        status = core.state(name)
        if status == "Running":
            active.append(name)
        elif status not in ("Stopped", "Failed"):
            raise RuntimeError(f"Check {name} in Server Manager first ({status}).")
    return active


def _execute(action, expected, admin):
    cmd = command(action)
    if admin:
        # One terminal for validation and execution. Never forward a password.
        sudo = "/usr/bin/sudo"
        # P3 live users can run commands without a password, yet sudo -v
        # demands a password they don't have when multiple policies match.
        subprocess.run([sudo, "--", "/usr/bin/true"], check=True)
        subprocess.run(
            [sudo, "-n", "-l", "--", *cmd], check=True, stdout=subprocess.DEVNULL
        )
        cmd = (sudo, "-n", "--", *cmd)
    with ExitStack() as locks:
        for name in core.names():
            locks.enter_context(core.server_lock(name))
        core.check(
            running() == expected, "The running servers changed. Review and try again."
        )
        check_session()
        archive = expected and updates.flag("shutdown-backup")
        if archive:
            from . import vault

            for name in expected:
                vault._preflight(core.path(name), core.BACKUPS / name / "full")
        for name in expected:
            print(f"Saving and stopping {name}…", flush=True)
            core.stop_wait(name)
        if archive:
            for name in expected:
                print(f"Creating and verifying {name} backup…", flush=True)
                try:
                    vault.shutdown_snapshot(name)
                except Exception as exc:
                    raise RuntimeError(
                        f"Backup failed for {name}. Servers remain stopped. {exc}"
                    ) from exc
        core.check(
            not running(), "A server started during shutdown. Check Server Manager."
        )
        if expected:
            check_session()
        subprocess.run(cmd, check=True, timeout=30)


def request(action, expected):
    command(action)
    # Ask logind first even when a world must be saved. _execute still
    # checks other sessions and shutdown blockers before stopping anything.
    try:
        allowed = login("CanReboot" if action == "reboot" else "CanPowerOff")
    except (OSError, subprocess.SubprocessError, ValueError):
        allowed = "unknown"
    if allowed == "yes":
        return _execute(action, expected, False)
    # The P3 desktop may have no working graphical authentication agent.
    result = subprocess.run(
        [
            "/usr/bin/foot",
            "--app-id=org.oryonos.Desktop",
            "--title",
            "ORYON · " + ACTIONS[action],
            "/usr/local/bin/oryon",
            "power-session",
            action,
            "--",
            *expected,
        ]
    )
    if result.returncode:
        raise RuntimeError(
            f"{ACTIONS[action]} did not complete. Check server status before retrying."
        )


def session(action, expected):
    core.check(sys.stdin.isatty(), "Open a local terminal to confirm.")
    print(
        f"ORYON   /   {ACTIONS[action]}\nUse your login password if prompted. Ctrl+C cancels authorization."
    )
    try:
        _execute(action, expected, True)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"Power request stopped. {exc}")
        input("Press Enter to close.")
        raise SystemExit(1) from exc
