# ORYON OS | Laptop preview P2

This is a portable UEFI live system for x86-64. The desktop is based on 0.4.0 with local changes. Automatic administrative login is enabled. Use trusted media, test worlds and a private network. Keep real credentials and your only copy of a world elsewhere.

## First boot on an HP ProBook

1. Compare the SHA-256 of ORYON-Laptop-P2-amd64.iso with SHA256SUMS.txt. On Windows use Get-FileHash in PowerShell.
2. Back up the laptop and the existing EFI folder. Leave the laptop's internal drives, OpenCore files and firmware settings alone. Disconnect unrelated external drives.
3. Use Rufus in DD mode to write the ISO to a spare USB stick of at least 4 GB. Writing this first stick erases everything on it. Check its model and capacity before starting. Ignore any Windows request to format the written stick.
4. With AC power connected, start the laptop. Use Esc then F9 for the HP boot menu and choose the UEFI USB device. Alternatively, if OpenCore lists the external device, select it. Its label may be NO NAME (external). If multiple entries look alike, use the HP menu. Do not replace EFI/BOOT on the internal drive.
5. Choose Try or install to USB. The default starts after 10 seconds. Try Basic graphics for display trouble. If firmware rejects the loader, stop and record the message. Firmware Secure Boot and OpenCore configurations vary.
6. Choose Try ORYON to test the desktop. You only need the first stick for this. Check the network, keyboard, brightness, audio and CPU temperature where available. System Settings includes laptop status and a shortcut to reopen setup. Confirm backups are exported to separate storage before shutting down.

## Optional second USB installation

Install to USB makes an independent UEFI live copy. It does not migrate the current session or install to an internal drive. Use a separate, already empty FAT32 partition labeled ORYONUSB on a dedicated USB stick, at least 4 GB recommended. A FAT32 EFI system partition is preferable for discovery. Hidden files also block installation. Leave all volumes on that stick unmounted. The volume must be recognized as USB mass storage.

Select Install to USB, check the model, size, device name and volume ID, then confirm. Keep both drives connected until verification finishes. Shut down before unplugging. Remove the original stick and boot the new one. If interrupted, keep the original and inspect the destination before trying again.

## Data retention

The default session is temporary on both sticks. The optional ORYON-DATA boot entry requests Debian live persistence on trusted removable USB media. It requires an existing ext4 volume labeled ORYON-DATA with a file named persistence.conf at its root containing a single line of text, / union. The assistant does not create this volume. Treat this mode as experimental. Verify the persistent storage indicator, create a disposable file, reboot with the same entry and confirm it survived before relying on it. Keep independent backups.

## Compatibility

The OpenCore test uses an isolated OpenCore 1.0.8 VM configuration permitting external scanning and firmware Secure Boot off. OpenCore is not bundled. Your own ScanPolicy may hide USB devices. See https://github.com/acidanthera/OpenCorePkg/blob/master/Docs/Configuration.tex and https://live-team.pages.debian.net/live-manual/html/live-manual/customizing-run-time-behaviours.en.html for background.

## P2 validation

The VM booted the raw hybrid image through OpenCore, ran Setup Assistant, installed to a separate virtual FAT32 USB volume, and booted ORYONUSB (external) through OpenCore with the source removed. The desktop loaded with 4 GiB RAM and two virtual CPUs. All 293 ISO manifest entries matched. Physical hardware, Secure Boot, persistence, and the laptop's actual OpenCore configuration remain untested.
