"""The CLI has no dependency on Qt."""

import argparse

from . import core, network, worlds


def main():
    parser = argparse.ArgumentParser(prog="oryon")
    sub = parser.add_subparsers(dest="action")
    for a in ("list", "updates", "gui", "selftest"):
        sub.add_parser(a)
    for a in (
        "create",
        "install",
        "start",
        "restart",
        "stop",
        "logs",
        "command",
        "backup",
        "restore",
    ):
        p = sub.add_parser(a)
        p.add_argument("name")
        if a == "create":
            p.add_argument("software", choices=core.TYPES)
            p.add_argument("version")
            p.add_argument("--ram", type=int, default=4096)
            p.add_argument("--port", type=int, default=25565)
            p.add_argument("--jar")
        if a == "command":
            p.add_argument("line")
        if a == "install":
            p.add_argument(
                "--experimental",
                action="store_true",
                help="Allow experimental Paper and Folia builds if no stable build exists",
            )
        if a == "restore":
            p.add_argument("archive")
    args = parser.parse_args()
    a = args.action
    if a == "selftest":
        from .desktop import smoke

        return smoke()
    if not a or a == "gui":
        from .desktop import run

        return run()
    if a == "list":
        for n in core.names():
            print(n, core.state(n), core.config(n))
        return
    if a == "updates":
        print(network.update() or "Up to date")
        return
    n = args.name
    if a == "create":
        core.create(n, args.software, args.version, args.port, args.ram, args.jar)
    elif a == "install":
        network.install(n, args.experimental)
    elif a == "start":
        core.start(n)
    elif a == "restart":
        core.restart(n)
    elif a == "stop":
        core.command(n, "stop")
    elif a == "logs":
        print(core.tail(n))
    elif a == "command":
        core.command(n, args.line)
    elif a == "backup":
        print(worlds.backup(n))
    elif a == "restore":
        print("Restored. Previous world backup:", worlds.restore(n, args.archive))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(str(exc))
