"""Remaster only the known Live Preview 1 image. Requires pycdlib."""

import hashlib
import mmap
import re
import sys
from pathlib import Path

import pycdlib
from bundle import preview

BASE = "ad0d45d978acf4fd9698c1698b0067c53c2f2c1b62a7a0efd1c0c907a3c23a88"


def laptop(src, dest):
    with src.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != BASE:
            raise ValueError("Expected ORYON 0.4.0 Live Preview 1")
    preview(src, dest)
    cd = pycdlib.PyCdlib()
    cd.open(str(dest))
    records = {}
    for path in (
        "/boot/grub/grub.cfg",
        "/sha256sum.txt",
        "/boot/grub/efi.img",
        "/EFI/boot/bootx64.efi",
        "/EFI/boot/grubx64.efi",
    ):
        rec = cd.get_record(rr_path=path)
        records[path] = slice(
            rec.extent_location() * 2048, rec.extent_location() * 2048 + rec.data_length
        )
    cd.close()
    with dest.open("r+b") as stream, mmap.mmap(stream.fileno(), 0) as iso:
        esp = iso[records["/boot/grub/efi.img"]]
        for name in ("bootx64", "grubx64"):
            binary = iso[records[f"/EFI/boot/{name}.efi"]]
            if not binary.startswith(b"MZ") or binary not in esp:
                raise ValueError("EFI loader mismatch")
        region = records["/boot/grub/grub.cfg"]
        old = iso[region]
        kernel, initrd = [
            re.search(rb"/live/" + stem + rb"-[\w.+-]+", old)[0].decode()
            for stem in (b"vmlinuz", b"initrd.img")
        ]
        menu = """set timeout=10
set default=0
set menu_color_normal=light-gray/black
set menu_color_highlight=black/light-cyan
"""
        for title, flags in (
            ("ORYON P3   |   Try or install", "quiet splash"),
            (
                "ORYON OS   |   Use trusted ORYON-DATA USB storage",
                "persistence persistence-media=removable-usb persistence-label=ORYON-DATA",
            ),
            ("ORYON OS   |   Basic graphics", "nomodeset"),
            ("ORYON OS   |   Check media", "verify-checksums"),
        ):
            menu += (
                f'menuentry "{title}" {{\n linux {kernel} boot=live components '
                f"noresume noswap systemd.gpt_auto=0 {flags} findiso=${{iso_path}}\n"
                f" initrd {initrd}\n}}\n"
            )
        new = menu.encode().ljust(len(old))
        manifest = records["/sha256sum.txt"]
        digest = lambda data: hashlib.sha256(data).hexdigest().encode()
        line = digest(old) + b"  ./boot/grub/grub.cfg"
        if len(new) != len(old) or iso[manifest].count(line) != 1:
            raise ValueError("Unexpected GRUB menu")
        iso[region] = new
        iso[manifest] = iso[manifest].replace(line, digest(new) + line[64:])


if __name__ == "__main__":
    laptop(*map(Path, sys.argv[1:]))
