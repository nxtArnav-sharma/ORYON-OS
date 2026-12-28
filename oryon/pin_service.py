"""Standalone, standard-library-only swaylock PIN helper for Debian 13.

Only install through the signed bootstrap. PAM runs the client as the desktop
user. One socket-activated verifier per attempt uses kernel peer credentials.
The only administrative interface is the separate setup path, never the socket.
"""

import hashlib
import hmac
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

BASE = Path("/var/lib/oryon-screen-pin")
VERIFIER = BASE / "verify.py"
RECORD = BASE / "credential"
PAM = Path("/etc/pam.d/swaylock")
ADDRESS = "/run/oryon-screen-pin.socket"
UNITS = Path("/etc/systemd/system")
SOCKET = UNITS / "oryon-screen-pin.socket"
SERVICE = UNITS / "oryon-screen-pin@.service"
STANDARD = b"""#
# PAM configuration file for the swaylock screen locker. By default, it includes
# the 'login' configuration file (see /etc/pam.d/login)
#

auth include login
"""
MANAGED = (
    f"# ORYON screen unlock only\n"
    f"auth sufficient pam_exec.so quiet quiet_log expose_authtok "
    f"/usr/bin/python3 -I -S {VERIFIER} client\n"
).encode() + STANDARD

SOCKET_UNIT = """[Unit]
Description=ORYON local unlock
[Socket]
ListenStream={address}
SocketUser={uid}
SocketMode=0600
RemoveOnStop=yes
Accept=yes
MaxConnections=3
[Install]
WantedBy=sockets.target
"""
SERVICE_UNIT = f"""[Unit]
Description=Check one ORYON unlock request
[Service]
ExecStart=/usr/bin/python3 -I -S {VERIFIER} check
StandardInput=socket
StandardOutput=socket
StandardError=null
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths={BASE}
ProtectHome=yes
PrivateDevices=yes
PrivateTmp=yes
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
UMask=0077
RuntimeMaxSec=6
MemoryMax=100M
LimitCORE=0
"""

# Escalating delays after failed guesses. After five failures the owner must
# explicitly re-enroll through sudo. Full password authentication stays intact.
COOLDOWNS = (2, 4, 8, 16, 32)


def valid(value):
    return isinstance(value, bytes) and len(value) == 4 and value.isdigit()


def derive(value, salt):
    return hashlib.scrypt(
        value,
        salt=bytes.fromhex(salt),
        n=2**15,
        r=8,
        p=1,
        maxmem=64 * 1024**2,
        dklen=32,
    ).hex()


def account(uid):
    """Invalidate on password change, account lock, rename or account expiry."""
    import pwd

    name = pwd.getpwuid(uid).pw_name
    with open("/etc/shadow", encoding="utf8") as rows:
        for line in rows:
            fields = line.rstrip("\n").split(":")
            if fields[0] != name:
                continue
            if not fields[1].startswith("$") or fields[2] == "0":
                break
            today = int(time.time() // 86400)
            if fields[7] and today >= int(fields[7]):
                break
            if fields[2] and fields[4] and today >= int(fields[2]) + int(fields[4]):
                break
            return hashlib.sha256(line.encode()).hexdigest()
    raise ValueError("An active local password is required.")


def enroll(uid, value):
    if not valid(value):
        raise ValueError("Enter exactly four digits.")
    salt = secrets.token_hex(16)
    return {
        "uid": uid,
        "owner": account(uid),
        "salt": salt,
        "digest": derive(value, salt),
        "failures": 0,
        "after": 0,
    }


def atomic(path, data, mode=0o600):
    """Commit state before reporting any result. Fail closed on write errors."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.fchmod(temp.fileno(), mode)
            os.fsync(temp.fileno())
            os.replace(name, path)
            directory = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            name.unlink(missing_ok=True)


@contextmanager
def exclusive():
    import fcntl

    fd = os.open(BASE, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def check(uid, value):
    if not valid(value):
        return False
    with exclusive():
        record = json.loads(RECORD.read_bytes())
        if (
            uid != record["uid"]
            or record["failures"] >= len(COOLDOWNS)
            or time.time() < record["after"]
            or account(uid) != record["owner"]
        ):
            return False
        index = record["failures"]
        record.update(failures=index + 1, after=time.time() + COOLDOWNS[index])
        atomic(RECORD, json.dumps(record).encode())
        if not hmac.compare_digest(derive(value, record["salt"]), record["digest"]):
            return False
        record.update(failures=0, after=0)
        atomic(RECORD, json.dumps(record).encode())
        return True


def serve(channel):
    channel.settimeout(2)
    _, uid, _ = struct.unpack(
        "3i",
        channel.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
        ),
    )
    with channel.makefile("rb") as stream:
        candidate = stream.read(5)
    channel.sendall(b"Y" if check(uid, candidate) else b"N")


def client():
    import pwd

    if (
        os.environ.get("PAM_SERVICE") != "swaylock"
        or os.environ.get("PAM_TYPE") != "auth"
        or os.environ.get("PAM_USER") != pwd.getpwuid(os.getuid()).pw_name
    ):
        return False
    candidate = sys.stdin.buffer.read(5)
    if not valid(candidate):
        return False
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
        channel.settimeout(3)
        channel.connect(ADDRESS)
        channel.sendall(candidate)
        channel.shutdown(socket.SHUT_WR)
        return channel.recv(1) == b"Y"


def systemctl(*args):
    subprocess.run(["/usr/bin/systemctl", *args], timeout=25, check=True)


def configure(action, uid, source):
    """Signed setup. Only manage the known Debian stack or our own exact file."""
    import getpass
    import warnings

    if (
        os.geteuid()
        or uid < 1000
        or uid == 65534
        or not sys.stdin.isatty()
        or action not in ("set", "remove")
        or (action == "set" and not Path("/usr/bin/swaylock").is_file())
    ):
        raise SystemExit("Use the administrator terminal on the installed desktop.")
    if action == "set":
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            first = getpass.getpass("New 4-digit screen unlock PIN: ")
            second = getpass.getpass("Confirm PIN: ")
        if first != second or not valid(first.encode()):
            raise SystemExit("PINs must match and contain exactly four digits.")
        fresh = enroll(uid, first.encode())
    BASE.mkdir(mode=0o755, exist_ok=True)
    if BASE.is_symlink() or BASE.stat().st_uid != 0 or BASE.stat().st_mode & 0o022:
        raise SystemExit("Unsafe PIN folder.")
    with exclusive():
        existing = PAM.read_bytes()
        if PAM.is_symlink() or existing not in (STANDARD, MANAGED):
            raise SystemExit("Custom swaylock configuration detected. No changes made.")
        if RECORD.exists() and json.loads(RECORD.read_bytes())["uid"] != uid:
            raise SystemExit("Another account already manages the screen PIN.")
        units = {
            SOCKET: SOCKET_UNIT.format(uid=uid, address=ADDRESS).encode(),
            SERVICE: SERVICE_UNIT.encode(),
        }
        for path, data in units.items():
            if path.is_symlink() or (path.exists() and path.read_bytes() != data):
                raise SystemExit("Unexpected service configuration. No changes made.")
        BASE.chmod(0o755)
        if action == "remove":
            if existing == MANAGED:
                atomic(PAM, STANDARD, 0o644)
            RECORD.unlink(missing_ok=True)
            if SOCKET.exists():
                systemctl("disable", "--now", SOCKET.name)
            for path in (*units, VERIFIER):
                path.unlink(missing_ok=True)
            systemctl("daemon-reload")
            return
        atomic(VERIFIER, source, 0o644)
        for path, data in units.items():
            atomic(path, data, 0o644)
        systemctl("daemon-reload")
        systemctl("enable", "--now", SOCKET.name)
        systemctl("is-active", "--quiet", SOCKET.name)
        atomic(RECORD, json.dumps(fresh).encode())
        if existing == STANDARD:
            atomic(PAM, MANAGED, 0o644)


if __name__ == "__main__":
    if sys.argv[1:] == ["remove"] and os.geteuid() == 0:
        # Offline recovery after rolling the signed desktop back to P5.
        configure("remove", int(os.environ["SUDO_UID"]), b"")
        sys.exit(0)
    if sys.argv[1:] == ["client"]:
        sys.exit(0 if client() else 1)
    if sys.argv[1:] == ["check"] and os.geteuid() == 0:
        with socket.socket(fileno=0) as conn:
            serve(conn)
    else:
        sys.exit(1)
