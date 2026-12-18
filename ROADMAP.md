# ORYON OS delivery checklist

The [README](README.md) describes the current preview. These are release goals, not claims about the prototype. Primary hardware is an HP ProBook 440 G6 with 16 GB RAM. The CPU, GPU and storage configuration remain to be confirmed.

## Make the image suitable for a dedicated laptop

- Boot a Debian 13 amd64 image in BIOS and UEFI virtual machines. Confirm session startup, Wi-Fi, keyboard, display, terminal recovery and shutdown before testing on hardware.
- Build a non-destructive install flow with explicit disk selection, confirmation and persistence. Preserve server data across upgrades and offer offline repair.
- Measure total idle memory from MemAvailable after boot and at sign-in, headless and with the browser open. Record CPU, GPU, temperature, fan behavior, Java native overhead, TPS and tick times separately. Goals are below 350 MiB headless and 700 MiB graphical. These targets depend on drivers and hardware.
- Use a native opaque desktop with dock, launcher, login, notifications, control center, pixel landscapes and reduced motion. Include ORYON's fixed-size orbital boot emblem, real startup progress and optional synchronized metallic chime. Never delay sign-in for an animation.
- Add a low-memory terminal dashboard and keyboard switching with safe session authentication. Keep servers alive during logout, lid close and UI restarts. Provide battery thresholds, temperature alerts, power profiles and graceful emergency shutdown.
- Audit binary redistribution rights and corresponding sources before hosting any install media.

## Finish the server manager

- Verify [all 11 Java choices](SERVER-MANAGER.md) against real servers after the user accepts the applicable terms. Add matching Java runtimes, Bedrock, import, cloning, templates and reversible software changes.
- Isolate instances using separate service users and resource limits. Add restart policies, crash-loop detection, bounded logs, diagnostics, server autostart and scheduled commands.
- Complete address, connection, resource and player views, logs, access roles, gamerules, server properties, skins and MOTD editing. Add file editor, archive tools and USB import/export.
- Support multi-folder dimensions, modded worlds, ZIP backup schedules, retention, rollback after failed startup and clean restores from existing archives. Preserve inventories, advancements and per-world datapacks.
- Support only Modrinth and CurseForge as content providers. Resolve dependencies, show incompatibilities, support modpacks, update and roll back files, and respect author distribution preferences.
- Add optional Playit setup, account linking, address and tunnel health, reconnect and boot controls. Offer an on-demand browser. Keep remote management separately authenticated and disabled by default.
- Use signed GitHub releases for application updates with rollback, changelogs and restart scheduling. Keep Debian package security updates separate. Add issue reporting with reviewed, redacted diagnostics.

## Release evidence

Publish reproducible build steps, test results, a hardware compatibility matrix, memory measurements, checksums and known limitations with each public binary release. Keep worlds, secrets, player records and private logs out of Git.
