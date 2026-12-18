# ORYON OS

A lightweight, local-first Minecraft server manager and experimental Debian 13 live image for x86-64 laptops. **Source preview 0.1.0**. No production ISO or automatic disk installer yet.

[![Debian checks](https://github.com/nxtArnav-sharma/ORYON-OS/actions/workflows/check.yml/badge.svg)](https://github.com/nxtArnav-sharma/ORYON-OS/actions/workflows/check.yml)

## Try it on a disposable Debian 13 desktop

Clone this repository and review the installer. It installs system packages, files under /opt/oryon and a launcher with desktop autostart for all users. No formatting or partitioning. Use a dedicated non-root account for hosting.

~~~sh
sudo sh linux/install.sh --packages
oryon gui
~~~

Create a Vanilla 1.21.4 profile, download the server on the Server page, review the Minecraft EULA and accept it only if you agree. Start the server, watch Console for readiness, and use Stop before backing up. The provided Java 21 runtime is not suitable for all game versions. Only run trusted server files, plugins and archives. Servers run with your account permissions and can access other files owned by that account. This is not an isolation boundary or a multi-tenant hosting platform.

## Lightweight by default

Qt Widgets via system PySide6 is loaded only on the desktop. The CLI uses Python's standard library for normal operations. No resident web panel, browser, database server or container engine. Each running server uses a transient systemd user service. Closing the manager leaves Java running within the login session. This does not guarantee survival after logout or reboot. The [Debian offscreen check](https://github.com/nxtArnav-sharma/ORYON-OS/actions/runs/50369934276) recorded 81,360 KiB of process RSS (79.5 MiB) with two synthetic profiles. This one sample includes shared pages, excludes the compositor and Java, and is not a total OS measurement.

~~~sh
oryon list
oryon logs Sky
oryon command Sky list
oryon stop Sky
oryon backup Sky
oryon restore Sky /absolute/path/previous-world.tar.gz
~~~

Default data directory is ~/.local/share/oryon. Keep an independent copy off the host. Console output currently appends to console.log. Check disk usage regularly.

## Scope of this preview

- All 11 Java profile types. Download adapters for Vanilla, Snapshots, stable Paper and Folia builds, Fabric and Purpur. Experimental modern Forge and NeoForge installer support (executes the vendor installer, including from the CLI). Profiles for Quilt, CraftBukkit and Spigot require a compatible runnable server.jar. Loader installations are not verified in game. No automatic Java version selection.
- ZIP creation and offline single-world restore with a pre-restore safety ZIP. ZIP, TAR.GZ and compressed RAR5 tested with synthetic worlds. RAR import uses libarchive. Default game/world only. Split dimensions require a separate full backup. Separate Nether and End folders and external mod data are not included. Validate restores on a copy. Do not run concurrent operations.
- Modrinth search and single-file installs for compatible releases without required dependencies. Credentials can be checked and stored in a working system keyring. Public search uses no credentials. CurseForge downloads are pending approval. No provider keys are distributed.
- Buttons for a separately installed Playit system service and the web console in an existing browser. Desktop checks GitHub Releases on sign-in, link reconnection and daily. Set ORYON_OFFLINE=1 to disable background checks. Update now opens GitHub for manual review. No unattended installs.
- Planned features include full loader support, Bedrock, signed updates, complete world and player controls, server isolation, remote management, laptop power controls, branded boot and sound, and a persistent installer. See the [roadmap](ROADMAP.md) and [manager requirements](SERVER-MANAGER.md).

## Live image experiment

Use an isolated Debian 13 amd64 build VM with live-build and ca-certificates installed. Run `sudo bash linux/build-live.sh` from a clean checkout. Outputs go under build/live.*/. The recipe targets a disposable labwc Wayland session. It is not a persistent server disk. Do not use it for real worlds. Boot and hardware validation are pending.

## Development

Run `python3 -m unittest discover -v -s tests`. The GitHub workflow also installs on Debian and opens each native page offscreen. No Minecraft binaries, credentials or real worlds are shipped.

## Licensing

Original software is source-available for noncommercial purposes under [PolyForm Noncommercial 1.0.0](LICENSE). Retain the [required notice and attribution](NOTICE). Commercial use of the original software requires separate permission. The ORYON brand is reserved. Third-party software including Linux, Debian packages and Qt retains its own terms. This repository distributes source and build instructions. Review all package notices and source obligations before distributing a built image.
