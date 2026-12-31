"""The CLI has no dependency on Qt."""

import argparse

from . import core, host, network, vault, worlds


def main():
    parser = argparse.ArgumentParser(prog="oryon")
    sub = parser.add_subparsers(dest="action")
    power_cmd = sub.add_parser("power-session")
    power_cmd.add_argument("operation", choices=("reboot", "poweroff"))
    power_cmd.add_argument("servers", nargs="*")
    for a in (
        "list",
        "updates",
        "gui",
        "settings",
        "selftest",
        "dashboard",
        "protect",
        "lid-watch",
        "diagnostics",
        "upgrade",
        "rollback",
    ):
        sub.add_parser(a)
    for a in (
        "create",
        "install",
        "start",
        "restart",
        "stop",
        "logs",
        "server-exit",
        "wake",
        "hibernate",
        "command",
        "backup",
        "restore",
        "snapshot",
        "clone",
        "recover",
        "maintenance",
        "verify",
    ):
        p = sub.add_parser(a)
        p.add_argument("name")
        if a in ("clone", "recover"):
            p.add_argument("target")
            p.add_argument("--port", required=True, type=int)
        if a == "maintenance":
            p.add_argument("--keep", type=int, default=7)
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
    if a == "power-session":
        from . import power

        return power.session(args.operation, args.servers)
    if a == "lid-watch":
        from . import hosting

        return hosting.watch()
    if a == "diagnostics":
        from . import recovery

        return print(recovery.report())
    if a == "protect":
        return host.protect()
    if a == "dashboard":
        return host.dashboard()
    if a == "selftest":
        from .desktop import smoke

        return smoke()
    if a in ("upgrade", "rollback"):
        from . import updates

        if a == "rollback":
            selected = updates.rollback()
        else:
            item = updates.release()
            if not item:
                print("No newer signed desktop release available.")
                return
            selected = updates.install(item)
        print(f"Selected {selected}. Restart the desktop to apply.")
        return
    if not a or a in ("gui", "settings"):
        if a != "settings":
            from . import recovery

            recovery.begin()
        from .desktop import run

        return run(settings_only=a == "settings")
    if a == "list":
        for n in core.names():
            print(n, core.state(n), core.config(n))
        return
    if a == "updates":
        print(network.update() or "Up to date")
        return
    n = args.name
    if a in ("wake", "hibernate"):
        from . import lobby

        return getattr(lobby, a)(n)
    if a == "server-exit":
        import os
        from . import events

        if os.getenv("SERVICE_RESULT") not in (None, "success") and n in core.names():
            events.post("crash", n)
        return
    if a == "snapshot":
        return print(vault.snapshot(n))
    if a == "maintenance":
        return print(vault.maintenance(n, args.keep))
    if a == "clone":
        return print(vault.clone(n, args.target, args.port))
    if a == "recover":
        return print(vault.recover(n, args.target, args.port))
    if a == "verify":
        return print(vault.verify(n), "files verified")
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
