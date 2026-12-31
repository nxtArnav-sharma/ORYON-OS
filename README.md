# ORYON OS

ORYON is a lightweight Debian 13 desktop for x86-64 laptops. **[Desktop 0.9.12](P912.md)** adds Notepad, dock restore, per-server actions, verified deletion and recovery, and an optional Rust lobby for offline messages and join-to-start. Press **Ctrl+U**, select **Check GitHub releases**, choose **Update now** and restart the desktop.

The Qt 6 desktop uses a bundled Rust engine for search, server planning, filesystem checks and device information. See the [upgrade guide and validation results](P9.md) before changing your Linux login name. Your login and boot settings stay as they are during the update.

See the [Ubuntu Desktop comparison and persistent VM notes](DESKTOP.md). Use Ctrl+, for System Settings, Ctrl+U for Debian and ORYON updates, and Ctrl+B for the browser. Content provider keys belong in Server Manager → Preferences.

[![Debian checks](https://github.com/nxtArnav-sharma/ORYON-OS/actions/workflows/check.yml/badge.svg)](https://github.com/nxtArnav-sharma/ORYON-OS/actions/workflows/check.yml)

## Try it on a disposable Debian 13 desktop

Clone this repository and review the installer. It installs system packages, files under /opt/oryon and a launcher with desktop autostart for all users. No formatting or partitioning. Use a dedicated non-root account for hosting.

~~~sh
sudo sh linux/install.sh --packages
oryon gui
~~~

Create a Vanilla 1.21.4 profile, download the server on the Server page, review the Minecraft EULA and accept it only if you agree. Start the server, watch Console for readiness, and use Stop before backing up. The provided Java 21 runtime is not suitable for all game versions. Only run trusted server files, plugins and archives. Servers run with your account permissions and can access other files owned by that account. This is not an isolation boundary or a multi-tenant hosting platform.

## Lightweight by default

Qt Widgets via system PySide6 is loaded only on the desktop. The CLI uses Python's standard library for normal operations. No resident web panel, browser, database server or container engine. Each running server uses a transient systemd user service. Closing the manager leaves Java running within the login session. This does not guarantee survival after logout or reboot. The desktop uses native Qt widgets. Use Ctrl+Space for the launcher, F11 to expand the manager, and the top-right controls for network, audio and power actions.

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

- Choose Vanilla, Snapshots, Paper, Folia, Fabric, Purpur, Forge, NeoForge, Quilt, CraftBukkit or Spigot. The last two compile locally with pinned BuildTools. Allow several GiB of free space. Vendor installers execute with account permissions. Availability depends on the version and network. Paper and Folia require explicit permission for experimental builds. Java 21 is included. Select a compatible version.
- ZIP creation and offline single-world restore with a pre-restore safety ZIP. ZIP, TAR.GZ and compressed RAR5 tested with synthetic worlds. RAR import uses libarchive. Default game/world only. Split dimensions require a separate full backup. Separate Nether and End folders and external mod data are not included. Validate restores on a copy. Do not run concurrent operations.
- Modrinth search, installation, dependency review, updates and removal for compatible mods, plugins and datapacks. Installs check SHA-512. Public downloads need no key. Settings can validate and save provider credentials with a working system keyring. CurseForge downloads remain pending approval.
- Install the optional Playit agent from Playit.gg in the sidebar. Start or stop the service, link your account in Terminal and configure the TCP target through the browser. Anyone with a public tunnel address may try to connect. Keep online authentication and use a whitelist.
- Update Center checks GitHub Releases on login, network reconnection and daily. Use Update now or enable automatic application installation. Set ORYON_OFFLINE=1 to disable background checks. See [release instructions](RELEASES.md).
- Planned work includes persistent installation, full world management, server isolation, remote management and laptop power controls.

## Live image experiment

Use an isolated Debian 13 amd64 build VM with live-build and ca-certificates installed. Run `sudo bash linux/build-live.sh` from a clean checkout. Outputs go under build/live.*/. The recipe targets a disposable labwc Wayland session. It is not a persistent server disk. Do not use it for real worlds. The live session automatically signs in and plays a fixed-duration 1080p intro with sound before the desktop. Its loading bar follows the animation. It cannot measure kernel boot progress. Settings can mute or skip subsequent intros on a persistent home directory. Laptop hardware validation is pending.

## Development

Run `python3 -m unittest discover -v -s tests`. The GitHub workflow also installs on Debian and opens each native page offscreen. No Minecraft binaries, credentials or real worlds are shipped.

## Licensing

Original software is source-available for noncommercial purposes under [PolyForm Noncommercial 1.0.0](LICENSE). Retain the [required notice and attribution](NOTICE). Commercial use of the original software requires separate permission. The ORYON brand is reserved. Third-party software including Linux, Debian packages and Qt retains its own terms. This repository distributes source and build instructions. Review all package notices and source obligations before distributing a built image.
