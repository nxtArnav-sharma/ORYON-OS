# ORYON 0.3 desktop comparison

Ubuntu Desktop is the reference for everyday workflows. ORYON uses Debian 13, labwc and a Qt desktop. The comparison uses [Ubuntu Desktop documentation](https://ubuntu.com/desktop/docs/en/latest/how-to/upgrade-ubuntu-desktop/), the [GNOME desktop overview](https://help.gnome.org/gnome-help/shell-introduction.html.en) and the [Debian package manager manual](https://manpages.debian.org/trixie/apt/apt-get.8.en.html). Only ORYON was run in this test.

| Workflow | Ubuntu Desktop | ORYON 0.3 | Remaining gap |
| --- | --- | --- | --- |
| Configure the OS | Settings and quick controls | Dock gear or Ctrl+, opens seven system sections. Server preferences stay in the manager. | Keyboard layouts, region, Bluetooth and printer settings |
| Browse | General-purpose browser and address bar | Ctrl+B opens Falkon with offline start page, search and hosting links. Ctrl+L focuses the address bar. | First launch can take several seconds |
| Update software | Software Updater with package review | Ctrl+U opens Update Center. Alt+C refreshes Debian and simulates upgrades. Review and install opens APT in Terminal for confirmation. Signed ORYON updates are independent. | Boot kernel and distribution upgrades require a replacement image |
| Connect | Graphical network controls | Device state, IPv4 addresses, Wi-Fi toggle when available, NetworkManager connection editor | Profile editing uses nmtui |
| Sound and display | Output and monitor controls | Master volume and mute when available, ALSA mixer, text size, motion, display details | Output routing, resolution and multi-monitor arrangement |
| Manage power | Battery and suspend settings | Battery status, optional sleep inhibitor, server checks before shutdown | Physical laptop lid and thermal testing |
| Retain data | Installed system disk | Optional persistent virtual disk saves changes to the live filesystem | Encrypted install, account login and recovery |
| Secure hosting | Admin authorization, managed users and system maintenance | Single-owner preview with automatic login | No multi-user isolation or hardened hosting boundary |

## Storage and recovery

The standard image remains temporary. For a dedicated VirtualBox BIOS preview, build a separate copy with `python tools/bundle.py persistent-vm base.iso preview.iso`. This changes the default ISOLINUX entry on the copy. It does not format any disk. The preview expects a dedicated [Debian live persistence volume](https://manpages.debian.org/trixie/live-boot-doc/persistence.conf.5.en.html) with the persistence label and a persistence.conf file containing `/ union`. Boot with only the intended virtual disk connected. Keep the ISO and virtual disk together and back up both while powered off. Do not reuse a writable overlay across unrelated base images.

The VM boots the kernel from its ISO. APT changes to the writable filesystem do not replace that kernel. Back up worlds outside the VM. The live account has administrative access. Keep this test VM private and avoid untrusted mods, sensitive accounts and public tunnels.
