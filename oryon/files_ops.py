"""Single-user file operations. No shell commands, privileged writes or forced unmounts."""

import ctypes
import json
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import core, system, worlds

ARCHIVES = (".tar.gz", ".tar.xz", ".tar.bz2", ".zip", ".rar", ".tgz", ".tar", ".7z")
RESERVE = 256 * 1024**2
MAX_BYTES = 4 * 1024**3


def unique_move(source, target):
    """Publish completed work without clobbering a newer destination."""
    if os.name == "nt":
        return source.rename(target)
    libc = ctypes.CDLL(None, use_errno=True)
    # Linux renameat2(AT_FDCWD, ..., RENAME_NOREPLACE).
    if libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(target))
    return target


def child(folder, name):
    core.check(
        name
        and name not in (".", "..")
        and name.isprintable()
        and "/" not in name
        and "\\" not in name
        and ":" not in name,
        "Enter a name without path separators.",
    )
    return folder / name


def extract(source):
    """Reuse the world readers, writing only regular file contents into a private directory."""
    suffix = next((s for s in ARCHIVES if source.name.lower().endswith(s)), None)
    core.check(
        suffix and stat.S_ISREG(source.lstat().st_mode),
        "Choose a local ZIP, TAR, RAR or 7z file.",
    )
    target = child(source.parent, source.name[: -len(suffix)])
    core.check(not os.path.lexists(target), "A folder with this name already exists.")
    limit = min(
        MAX_BYTES,
        source.stat().st_size * 250,
        shutil.disk_usage(source.parent).free - RESERVE,
    )
    total = count = 0
    with tempfile.TemporaryDirectory(dir=source.parent, prefix=".oryon-") as temp:
        stage = Path(temp) / "files"
        stage.mkdir()
        for count, (key, size, reader) in enumerate(worlds.entries(source), 1):
            parts = PurePosixPath(key).parts
            core.check(
                parts
                and len(parts) <= 32
                and len(key) <= 1024
                and key.isprintable()
                and ".." not in parts
                and not key.startswith("/")
                and "\\" not in key
                and ":" not in key,
                "Unsafe archive path.",
            )
            core.check(
                count <= 50000 and isinstance(size, int) and 0 <= size <= limit - total,
                "Archive exceeds the space, file count or expansion limit.",
            )
            total += size
            file = stage.joinpath(*parts)
            file.parent.mkdir(parents=True, exist_ok=True)
            with reader() as src, file.open("xb") as dst:
                left = size
                while left:
                    data = src.read(min(left, 1024**2))
                    core.check(0 < len(data) <= left, "Archive size mismatch.")
                    dst.write(data)
                    left -= len(data)
                core.check(not src.read(1), "Invalid archive size.")
        core.check(count, "Archive has no files.")
        return unique_move(stage, target)


def copy(source, folder):
    source = Path(source)
    folder = folder.resolve(strict=True)
    core.check(
        not source.is_symlink() and source.is_absolute() and source.name,
        "Choose an ordinary local file or folder.",
    )
    target = folder / source.name
    core.check(not os.path.lexists(target), "Destination already exists.")
    core.check(
        not folder.is_relative_to(source.resolve(strict=True)),
        "Cannot copy a folder into itself.",
    )

    def plain(src, dst):
        core.check(
            stat.S_ISREG(os.lstat(src).st_mode), "Cannot copy special files or links."
        )
        return shutil.copy2(src, dst, follow_symlinks=False)

    def check_links(path, names):
        core.check(
            not any((Path(path) / n).is_symlink() for n in names),
            "Folder contains a link.",
        )
        return []

    with tempfile.TemporaryDirectory(dir=folder, prefix=".oryon-") as temp:
        stage = Path(temp) / "copy"
        if source.is_dir():
            shutil.copytree(source, stage, ignore=check_links, copy_function=plain)
        else:
            plain(source, stage)
        return unique_move(stage, target)


def trash_items():
    result = {}
    for line in system.output("gio", "trash", "--list", timeout=10).splitlines():
        uri, sep, path = line.partition("\t")
        if (
            sep
            and uri.startswith("trash:///")
            and path.startswith("/")
            and path.isprintable()
        ):
            result[uri] = Path(path)
    return result


def trash(path):
    trash_items()  # Ensure the restore backend is available first.
    core.check(
        path.is_absolute() and path.name and path.as_posix().isprintable(),
        "Unsupported trash path.",
    )
    system.output("gio", "trash", str(path), timeout=30)


def restore(uri, path):
    core.check(trash_items().get(uri) == path, "Trash changed. Refresh and try again.")
    core.check(
        not os.path.lexists(path), "Destination exists. Rename it before restoring."
    )
    system.output("gio", "trash", "--restore", uri, timeout=30)


@dataclass(frozen=True)
class Volume:
    device: str
    uuid: str
    label: str
    mount: str
    ejectable: str = ""


def devices():
    data = json.loads(
        system.output(
            "lsblk",
            "--json",
            "--paths",
            "--output",
            "NAME,TYPE,TRAN,UUID,FSTYPE,LABEL,MOUNTPOINTS",
        )
    )
    rows = []
    for disk in data["blockdevices"]:
        if disk.get("tran") != "usb" or disk.get("type") != "disk":
            continue
        parts = disk.get("children") or [disk]
        ejectable = disk.get("name", "")
        if not re.fullmatch(r"/dev/sd[a-z]+", ejectable) or any(
            (p is not disk and p.get("children"))
            or any(p.get("mountpoints") or ())
            or p.get("fstype") == "swap"
            for p in [disk, *parts]
        ):
            ejectable = ""
        for part in parts:
            device = part["name"]
            mounts = [m for m in part.get("mountpoints") or () if m]
            if (
                not re.fullmatch(r"/dev/sd[a-z]+[0-9]*", device)
                or not part.get("uuid")
                or part.get("fstype")
                not in ("exfat", "vfat", "ntfs", "ext4", "ext3", "ext2", "btrfs", "xfs")
                or part.get("children")
                or len(mounts) > 1
                or (mounts and not mounts[0].startswith(("/media/", "/run/media/")))
            ):
                continue
            rows.append(
                Volume(
                    device,
                    part["uuid"],
                    part.get("label") or Path(device).name,
                    mounts[0] if mounts else "",
                    ejectable,
                )
            )
    return rows


def eject(volume):
    core.check(
        volume.ejectable and volume in devices(),
        "Drive changed or still mounted. Refresh and try again.",
    )
    system.output(
        "udisksctl", "power-off", "--block-device", volume.ejectable, timeout=45
    )
    return devices()


def toggle_volume(volume):
    # Device names can be recycled between opening the panel and clicking Mount.
    core.check(volume in devices(), "Drive changed. Refresh and try again.")
    options = (
        ["mount", "--options", "nosuid,nodev,noexec"]
        if not volume.mount
        else ["unmount"]
    )
    system.output("udisksctl", *options, "--block-device", volume.device, timeout=45)
    return devices()


def _mount_id(path):
    if not hasattr(os, "O_PATH"):
        return None
    try:
        fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
        try:
            for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
                if line.startswith("mnt_id:"):
                    return int(line.split(":")[1])
        finally:
            os.close(fd)
    except (OSError, ValueError):
        pass
    return None


def inventory(path):
    """Measure logical size without following links or crossing filesystems."""
    from . import native

    result = native.inventory(path)
    if result is not None:
        return result
    dev = path.lstat().st_dev
    mount = _mount_id(path)
    pending = [path]
    files = size = skipped = visited = 0
    while pending:
        current = pending.pop()
        visited += 1
        meta = current.lstat()
        if meta.st_dev != dev and not (
            stat.S_ISREG(meta.st_mode)
            and mount is not None
            and _mount_id(current) == mount
        ):
            skipped += 1
        elif stat.S_ISREG(meta.st_mode):
            files += 1
            size += meta.st_size
        elif stat.S_ISDIR(meta.st_mode):
            with os.scandir(current) as entries:
                for item in entries:
                    if visited + len(pending) >= 500000:
                        raise ValueError("Too many items to measure.")
                    pending.append(Path(item.path))
        else:
            skipped += 1
    return files, size, skipped
