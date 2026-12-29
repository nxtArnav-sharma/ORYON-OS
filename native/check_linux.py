"""Smoke test the real executable in an isolated Linux runner with a user bus."""

import contextlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time

ENGINE = str(Path(sys.argv[1]).resolve())


@contextlib.contextmanager
def watcher(*args):
    with subprocess.Popen([ENGINE, *args], stdout=subprocess.PIPE, bufsize=0) as p:
        try:
            yield p
        finally:
            p.kill()


def await_value(p, check):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not select.select([p.stdout], [], [], 0.1)[0]:
            continue
        line = p.stdout.readline()
        assert line, f"Unexpected watcher exit {p.wait()}"
        value = json.loads(line)
        if check(value):
            return value
    raise AssertionError("No matching event within 10 seconds")


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "game").mkdir()
    (root / "game" / "level.dat").write_bytes(b"world")
    assert (
        int(subprocess.check_output([ENGINE, "estimate", root])) == 256 * 1024**2 + 1029
    )
    (root / "link").symlink_to(root / "game")
    assert json.loads(subprocess.check_output([ENGINE, "inventory", root])) == [1, 5, 1]
    with watcher("monitor") as proc:
        await_value(proc, lambda rows: any(row[1] == str(os.getpid()) for row in rows))
    with watcher("log", root) as p:
        log = root / "console.log"
        await_value(p, lambda value: value == "")
        log.write_text("first\n")
        await_value(p, lambda value: value == "first\n")
        log.rename(root / "console.previous.log")
        log.write_text("second")
        await_value(p, lambda value: value == "second")

name = f"EngineQA{os.getpid()}"
unit = f"oryon-{name}.service"
with watcher("watch") as p:
    await_value(p, lambda values: isinstance(values, dict) and name not in values)
    subprocess.run(
        ["systemd-run", "--user", "--collect", "--unit", unit, "/bin/sleep", "30"],
        check=True,
    )
    try:
        await_value(p, lambda values: values.get(name) == "active")
        assert json.loads(subprocess.check_output([ENGINE, "states"]))[name] == "active"
    finally:
        subprocess.run(["systemctl", "--user", "stop", unit], check=True)
    await_value(p, lambda values: name not in values)

print("Native preflight, console creation/rotation and live service signals passed.")
