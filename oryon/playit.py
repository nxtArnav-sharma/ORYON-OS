"""Optional playit user daemon. No tunnel is created during installation."""

import os
import subprocess
import tempfile
import time
from pathlib import Path

from . import core, network

BASE = Path.home() / ".local/share/oryon/playit"
UNIT = Path.home() / ".config/systemd/user/oryon-playit.service"
SOCKET = (
    Path(
        os.getenv("XDG_RUNTIME_DIR", f"/run/user/{getattr(os, 'getuid', lambda: 0)()}")
    )
    / "oryon-playit/agent.sock"
)
URL = "https://github.com/playit-cloud/playit-agent/releases/download/v2.1.1/playit_amd64.deb"
HASH = "5a5aaac9d7980efbb6fd80fce1c87c996132e4ae1be16aeb430cd113253f5835"


def _arguments(action):
    planned = core.server_plan("playit", action=action)
    if planned is not None:
        return planned
    core.check(
        action
        in (
            "start",
            "stop",
            "restart",
            "enable",
            "disable",
            "daemon-reload",
            "is-active",
            "is-enabled",
        ),
        "Invalid operation.",
    )
    args = [action]
    if action != "daemon-reload":
        args.append(UNIT.name)
    return args


def ctl(action):
    proc = subprocess.run(
        ["systemctl", "--user", *_arguments(action)],
        check=False,
        capture_output=True,
        text=True,
        timeout=25,
    )
    if not action.startswith("is-") and proc.returncode:
        raise RuntimeError(proc.stderr.strip() or "Unable to control Playit.")
    return proc.stdout.strip()


def install():
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        pkg = Path(temp) / "agent.deb"
        network.download(URL, pkg, "sha256", HASH)
        subprocess.run(["dpkg-deb", "-x", str(pkg), temp], check=True, timeout=60)
        for binary in ("playitd", "agent"):
            f = Path(temp) / "opt/playit" / binary
            f.chmod(0o700)
            os.replace(f, BASE / binary)
    UNIT.parent.mkdir(parents=True, exist_ok=True)
    UNIT.write_text("""[Unit]
Description=ORYON Playit agent
After=network-online.target
[Service]
RuntimeDirectory=oryon-playit
RuntimeDirectoryMode=0700
UMask=0077
NoNewPrivileges=yes
ExecStart="%h/.local/share/oryon/playit/playitd" --secret-path "%h/.local/share/oryon/playit/playit.toml" --socket-path "%t/oryon-playit/agent.sock"
Restart=on-failure
RestartSec=10
[Install]
WantedBy=default.target
""")
    ctl("daemon-reload")


def setup():
    ctl("start")
    for _ in range(40):
        if SOCKET.exists():
            break
        time.sleep(0.2)
    core.check(SOCKET.exists(), "Playit did not start. Check the service log.")
    subprocess.Popen(
        ["foot", "--hold", str(BASE / "agent"), "--socket-path", str(SOCKET), "setup"],
        start_new_session=True,
    )


def status():
    if not UNIT.exists():
        return "Not installed", False
    return ctl("is-active") or "Unavailable", ctl("is-enabled") == "enabled"
