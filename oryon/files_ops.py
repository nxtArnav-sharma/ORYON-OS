"""Single-user file operations. No shell commands, privileged writes or forced unmounts."""

import ctypes
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import core, system, worlds

ARCHIVES = (".tar.gz", ".tar.xz", ".tar.bz2", ".zip", ".rar", ".tgz", ".tar", ".7z")
RESERVE = worlds.RESERVE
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
    limit = min(MAX_BYTES, source.stat().st_size * 250)
    with tempfile.TemporaryDirectory(dir=source.parent, prefix=".oryon-") as temp:
        stage = Path(temp) / "files"
        stage.mkdir()
        worlds.extract(source, stage, expansion_limit=limit)
        return unique_move(stage, target)


def zip_preview(path):
    """Inspect metadata only. Do not inflate archive members for a preview."""
    info = path.lstat()
    core.check(stat.S_ISREG(info.st_mode), "Choose a regular ZIP file.")
    with zipfile.ZipFile(path) as archive:
        members, size = worlds.zip_index(
            archive, min(MAX_BYTES, info.st_size * 250), True
        )
        return len(members), size, [(m.filename, m.file_size) for m in members[:200]]


@dataclass(frozen=True)
class Matches:
    paths: list[Path]
    scanned: int
    skipped: int
    limited: bool


def name_matches(name, query):
    name = name.lower()
    if "*" not in query:
        return query in name
    first, *parts, last = query.split("*")
    if not name.startswith(first):
        return False
    tail = name[len(first) :]
    for part in parts:
        if part:
            _, found, tail = tail.partition(part)
            if not found:
                return False
    return tail.endswith(last)


def compress(paths, target):
    """Create a ZIP from a private snapshot. Reuse the bounded, link-free copy engine."""
    core.check(not os.path.lexists(target), "This archive already exists.")
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".oryon-") as tmp:
        snapshot = Path(tmp) / "items"
        snapshot.mkdir()
        copy_selection(paths, snapshot)
        archive = Path(tmp) / "packed.zip"
        with zipfile.ZipFile(
            archive,
            "x",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=3,
            strict_timestamps=False,
        ) as z:

            def failed(exc):
                raise exc

            for base, dirs, files in os.walk(snapshot, onerror=failed):
                folder = Path(base)
                for name in dirs + files:
                    item = folder / name
                    child(folder, name)
                    z.write(item, item.relative_to(snapshot).as_posix())
        with zipfile.ZipFile(archive) as z:
            core.check(z.testzip() is None, "Failed to verify compressed files.")
        return unique_move(archive, target)


def search(root, query, hidden=False):
    """Search names only. Keep the same visit, depth and result limits in both paths."""
    root = Path(root).absolute()
    meta = root.lstat()
    core.check(stat.S_ISDIR(meta.st_mode), "Choose an ordinary local folder.")
    query = query.strip().lower()
    core.check(0 < len(query) <= 256, "Enter a name of up to 256 characters.")
    result = worlds._request(
        "search", {"root": str(root), "query": query, "hidden": hidden}
    )
    if result is not None:
        paths, scanned = result.get("paths"), result.get("scanned")
        skipped, limited = result.get("skipped"), result.get("limited")
        core.check(
            isinstance(paths, list)
            and len(paths) <= 200
            and type(scanned) is int
            and 0 <= scanned <= 50_000
            and type(skipped) is int
            and 0 <= skipped <= scanned + 1
            and type(limited) is bool,
            "Invalid search results.",
        )
        matches = []
        for key in paths:
            core.check(
                isinstance(key, str) and key.isprintable(), "Invalid search result."
            )
            relative = Path(key)
            core.check(
                relative.parts
                and not relative.anchor
                and ".." not in relative.parts
                and name_matches(relative.name, query)
                and (
                    hidden or not any(part.startswith(".") for part in relative.parts)
                ),
                "Invalid search result.",
            )
            matches.append(root / relative)
        return Matches(sorted(matches), scanned, skipped, limited)

    pending = [(root, 0)]
    matches = []
    scanned = skipped = 0
    limited = False
    while pending:
        folder, depth = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if scanned == 50_000 or len(matches) == 200:
                        return Matches(sorted(matches), scanned, skipped, True)
                    scanned += 1
                    if not hidden and entry.name.startswith("."):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        skipped += 1
                        continue
                    directory = stat.S_ISDIR(info.st_mode)
                    if (
                        not entry.name.isprintable()
                        or (
                            directory
                            and os.name == "posix"
                            and info.st_dev != meta.st_dev
                        )
                        or (os.name == "nt" and getattr(info, "st_reparse_tag", 0))
                        or (not directory and not stat.S_ISREG(info.st_mode))
                    ):
                        skipped += 1
                        continue
                    if name_matches(entry.name, query):
                        matches.append(Path(entry.path))
                    if directory:
                        if depth < 31:
                            pending.append((Path(entry.path), depth + 1))
                        else:
                            limited = True
        except OSError:
            skipped += 1
    return Matches(sorted(matches), scanned, skipped, limited)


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


def copy_selection(paths, folder):
    """Stage all selected items first. Never overwrite an existing destination."""
    import subprocess

    from . import native

    folder = Path(folder).resolve(strict=True)
    paths = list(map(Path, paths))
    core.check(0 < len(paths) <= 4096, "Choose between 1 and 4,096 items.")
    targets = [child(folder, p.name) for p in paths]
    core.check(len(set(targets)) == len(paths), "Two items have the same name.")
    for p, target in zip(paths, targets):
        core.check(
            p.is_absolute()
            and not p.is_symlink()
            and not folder.is_relative_to(p.resolve(strict=True)),
            "Cannot copy a link or copy a folder inside itself.",
        )
        core.check(
            not os.path.lexists(target),
            f"{target.name} already exists. Rename it before copying.",
        )
    with tempfile.TemporaryDirectory(dir=folder, prefix=".oryon-") as temp:
        stage = Path(temp)
        engine = native.executable()
        if engine:
            # Unlike a read-only request, an interrupted transfer must never be retried.
            proc = subprocess.run(
                [engine, "files", "stage-copy"],
                input=json.dumps(
                    dict(root=str(stage), sources=[str(p) for p in paths])
                ).encode(),
                capture_output=True,
                check=True,
            )
            report = json.loads(proc.stdout)
            core.check(
                "error" not in report, report.get("error", "Could not copy selection.")
            )
        else:
            for p in paths:
                copy(p, stage)
        for i, target in enumerate(targets):
            try:
                unique_move(stage / target.name, target)
            except OSError as exc:
                raise ValueError(f"{i} of {len(paths)} copied. {exc}") from exc
    return len(paths)


def usb_identity(disk):
    """Some USB bridges report SCSI or no transport. Require USB ancestry in sysfs."""
    name = disk.get("name", "")
    if not re.fullmatch(r"/dev/sd[a-z]+", name):
        return False
    try:
        parts = (
            (Path("/sys/class/block") / Path(name).name / "device")
            .resolve(strict=True)
            .parts
        )
        return any(re.fullmatch(r"usb[0-9]+", p) for p in parts)
    except (OSError, RuntimeError):
        return False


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
            "NAME,TYPE,TRAN,UUID,FSTYPE,LABEL,MOUNTPOINTS,PARTTYPE",
        )
    )
    rows = []
    for disk in data["blockdevices"]:
        if disk.get("type") == "disk" and disk.get("tran") in (None, "", "scsi"):
            disk["usb_path"] = usb_identity(disk)
    result = worlds._request("volumes", data)
    if result is not None:
        core.check(isinstance(result.get("volumes"), list), "Invalid USB device list.")
        for row in result["volumes"]:
            core.check(
                isinstance(row, list)
                and len(row) == 5
                and all(isinstance(x, str) for x in row)
                and re.fullmatch(r"/dev/sd[a-z]+[0-9]*", row[0])
                and row[1]
                and (not row[3] or row[3].startswith(("/media/", "/run/media/")))
                and (not row[4] or re.fullmatch(r"/dev/sd[a-z]+", row[4])),
                "Invalid USB volume.",
            )
            rows.append(Volume(*row))
        return rows
    for disk in data["blockdevices"]:
        if (disk.get("tran") != "usb" and not disk.get("usb_path")) or disk.get(
            "type"
        ) != "disk":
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
                or part.get("parttype")
                in ("c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "0xef")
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
    try:
        system.output(
            "udisksctl",
            *options,
            "--block-device",
            volume.device,
            "--no-user-interaction",
            timeout=45,
        )
    except RuntimeError as exc:
        raise ValueError(
            f"Could not {'unmount' if volume.mount else 'open'} {volume.label}. Check the active local login and USB services. Close open files before unmounting.\n{exc}"
        ) from exc
    import time

    for _ in range(8):
        rows = devices()
        match = next(
            (v for v in rows if v.uuid == volume.uuid and v.device == volume.device),
            None,
        )
        if (not match and volume.mount) or (
            match and bool(match.mount) != bool(volume.mount)
        ):
            return rows
        time.sleep(0.18)
    raise ValueError("The drive did not report its new mount status. Try Scan USB.")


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
