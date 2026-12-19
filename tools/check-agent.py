"""Run only on a disposable Linux runner. Do not link any Playit account."""

import time

from oryon import playit

if playit.BASE.exists() or playit.UNIT.exists():
    raise SystemExit("Test needs a fresh Linux account")
playit.install()
try:
    playit.ctl("start")
    for _ in range(50):
        if playit.SOCKET.is_socket():
            break
        time.sleep(0.2)
    assert playit.SOCKET.is_socket(), "Agent socket missing"
    assert playit.status() == ("active", False)
    playit.ctl("restart")
    time.sleep(1)
    assert playit.status()[0] == "active"
finally:
    playit.ctl("stop")
assert playit.status()[0] == "inactive"
