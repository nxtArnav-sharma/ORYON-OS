"""Portable UEFI installation. No partitioning, formatting or firmware writes."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def disks():
    return json.loads(
        subprocess.check_output(
            [
                "/usr/bin/lsblk",
                "-bJ",
                "-o",
                "NAME,TYPE,TRAN,RO,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS,MODEL,MAJ:MIN",
            ]
        )
    )["blockdevices"]


def candidates(tree):
    for disk in tree:
        if disk["type"] != "disk" or disk["tran"] != "usb" or disk["ro"]:
            continue
        parts = disk.get("children", [])
        if any(disk["mountpoints"]) or any(
            any(p["mountpoints"]) or p.get("children") for p in parts
        ):
            continue
        for p in parts:
            if (
                p["type"] == "part"
                and p["fstype"] == "vfat"
                and p["label"] == "ORYONUSB"
                and not p["ro"]
                and p["size"] >= 1800000000
                and p["uuid"]
                and re.fullmatch(r"sd[a-z]+[0-9]+", p["name"])
            ):
                key = f"{p['name']}:{p['maj:min']}:{p['uuid']}:{p['size']}"
                yield (
                    key,
                    f"{disk['model'] or 'USB'}   /dev/{p['name']}   {p['size'] / 1e9:.1f} GB   {p['uuid']}",
                )


def copy_files(src, dst):
    if any(dst.iterdir()):
        raise ValueError(
            "Volume must be empty, including hidden files. Nothing copied."
        )
    manifest = src / "sha256sum.txt"
    items = []
    for line in manifest.read_text().splitlines():
        digest, name = line.split("  ./", 1)
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("Invalid manifest path")
        if (
            name.startswith(("EFI/", "live/", "boot/grub/", ".disk/"))
            or name == "oryon.pyz"
        ):
            items.append((name, digest))
    loader = "EFI/boot/bootx64.efi"
    required = {
        loader,
        "EFI/boot/grubx64.efi",
        "boot/grub/grub.cfg",
        "live/filesystem.squashfs",
        "oryon.pyz",
        ".disk/info",
    }
    if required - {n for n, _ in items}:
        raise ValueError("Incomplete live image")
    items.sort(key=lambda pair: pair[0] == loader)
    if (
        shutil.disk_usage(dst).free
        < sum((src / n).stat().st_size for n, _ in items) + 16000000
    ):
        raise ValueError("Insufficient free space")
    with (dst / "sha256sum.txt").open("x") as out:
        for name, digest in items:
            out.write(f"{digest}  ./{name}\n")
    for name, expected in items:
        target = dst / name
        target.parent.mkdir(parents=True, exist_ok=True)
        print(name, flush=True)
        with (src / name).open("rb") as source, target.open("xb") as out:
            shutil.copyfileobj(source, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        with target.open("rb") as written:
            if hashlib.file_digest(written, "sha256").hexdigest() != expected:
                raise ValueError("Verification failed for " + name)


def install(key):
    if key not in dict(candidates(disks())):
        raise ValueError("Target changed. Reload USB devices.")
    name, major, minor, *_ = key.split(":")
    device = "/dev/" + name
    temp = tempfile.mkdtemp(dir="/run")
    try:
        subprocess.run(
            [
                "/usr/bin/mount",
                "-t",
                "vfat",
                "-o",
                "nodev,noexec,nosuid,umask=077",
                device,
                temp,
            ],
            check=True,
        )
        try:
            dev = os.stat(temp).st_dev
            if (os.major(dev), os.minor(dev)) != (int(major), int(minor)):
                raise ValueError("Device changed")
            copy_files(Path("/run/live/medium"), Path(temp))
        finally:
            subprocess.run(["/usr/bin/umount", temp], check=True)

    finally:
        os.rmdir(temp)


if __name__ == "__main__":
    try:
        if sys.argv[1] == "list":
            print(json.dumps(list(candidates(disks()))))
        else:
            install(sys.argv[1])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
