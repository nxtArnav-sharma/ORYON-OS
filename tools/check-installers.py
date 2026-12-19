"""Exercise downloads and installation in disposable Linux CI. Never start a server."""

import os
from oryon import core, network

assert os.environ.get("GITHUB_ACTIONS") == "true" and not core.SERVERS.exists()
failures = []
for i, kind in enumerate(core.TYPES):
    version = "24w44a" if kind == "Snapshots" else "1.21.4"
    print("::group::" + kind, flush=True)
    core.create(kind, kind, version, 25565 + i, 2048)
    try:
        network.install(kind, experimental=True)
        assert core.launcher(kind)
        print("Launcher ready", kind, flush=True)
    except Exception as e:
        failures.append(kind)
        print("::error::", kind, e, flush=True)
        logfile = core.path(kind) / "installer.log"
        if logfile.is_file():
            print(logfile.read_text(errors="replace")[-1600:])
    finally:
        print("::endgroup::", flush=True)
if failures:
    raise SystemExit("Failed: " + ", ".join(failures))
