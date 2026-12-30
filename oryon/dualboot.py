"""Install a clean Debian root into an explicitly prepared pair of partitions."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
APPLE = "7c3457ef-0000-11aa-aa11-00306543ecac"
LINUX = "0fc63daf-8483-4772-8e79-3d69d8477de4"
GUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
MEDIA = Path("/run/live/medium")
BASE = Path("/run/live/rootfs/filesystem.squashfs")
SQUASH = "cced18d3faa400836627d37031817651c4e8a32a03ecaebfbb9256906fda1783"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def run(*args, data=None):
    return subprocess.run(args, input=data, capture_output=True, check=True).stdout


def plan(tree):
    disks = [
        d
        for d in tree
        if d["type"] == "disk"
        and d["tran"] in ("sata", "ata", "nvme")
        and any(p.get("parttype") == APPLE for p in d.get("children", []))
    ]
    require(
        len(disks) == 1, "Expected one internal GPT disk with an Apple APFS partition."
    )
    d = disks[0]
    require(
        d["pttype"] == "gpt"
        and not d["ro"]
        and not d["rm"]
        and re.fullmatch(r"sd[a-z]+|nvme\d+n\d+", d["name"]),
        "Unsupported internal disk.",
    )
    parts = d["children"]
    allparts = [p for disk in tree for p in disk.get("children", [])]

    def one(items, message):
        require(len(items) == 1, message)
        return items[0]

    root = one(
        [p for p in allparts if p["label"] == "ORYONROOT"],
        "Prepare one empty ext4 ORYONROOT partition first.",
    )
    boot = one(
        [p for p in allparts if p["label"] == "ORYONBOOT"],
        "Prepare a separate empty FAT32 ORYONBOOT EFI partition.",
    )
    old = one(
        [p for p in parts if p["parttype"] == ESP and p != boot],
        "Cannot uniquely identify the original EFI partition.",
    )
    require(
        root in parts and boot in parts and old["fstype"] == "vfat",
        "Both destinations must be on the APFS disk.",
    )
    require(
        root["parttype"] == LINUX
        and root["fstype"] == "ext4"
        and root["size"] >= 12 * 1024**3
        and re.fullmatch(GUID, root["uuid"] or ""),
        "Use a Linux ext4 partition of at least 12 GiB.",
    )
    require(
        boot["parttype"] == ESP
        and boot["fstype"] == "vfat"
        and boot["fsver"] == "FAT32"
        and boot["size"] >= 256 * 1024**2,
        "ORYONBOOT must be a dedicated FAT32 ESP of at least 256 MiB.",
    )
    require(
        parts.index(old) < parts.index(boot) and old["start"] < boot["start"],
        "Original EFI must precede ORYONBOOT.",
    )
    for p in parts:
        require(
            p["type"] == "part"
            and not any(p["mountpoints"])
            and not p.get("children")
            and not p["ro"],
            "An internal partition is mounted, read-only or in use.",
        )
        require(
            re.fullmatch(GUID, p["partuuid"] or "")
            and sum(a["partuuid"] == p["partuuid"] for a in allparts) == 1,
            "Ambiguous partition identity.",
        )
    for p in [boot, root]:
        require(
            p["uuid"] and sum(a["uuid"] == p["uuid"] for a in allparts) == 1,
            "Duplicate filesystem ID.",
        )
    return d, old, boot, root


def identity(d):
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()


COLUMNS = "NAME,TYPE,TRAN,RO,RM,SIZE,FSTYPE,FSVER,LABEL,UUID,MOUNTPOINTS,MODEL,MAJ:MIN,PTTYPE,PARTTYPE,PARTUUID,START"


def inspect():
    require(
        Path("/sys/firmware/efi").is_dir() and MEDIA.is_mount() and BASE.is_mount(),
        "Start from the ORYON USB in UEFI mode.",
    )
    tree = json.loads(
        run(
            "/usr/bin/lsblk",
            "-bJ",
            "-o",
            COLUMNS,
        )
    )["blockdevices"]
    d, old, boot, root = plan(tree)
    run("/usr/sbin/sfdisk", "--verify", "/dev/" + d["name"])
    return d, old, boot, root


@contextmanager
def mounted(p, write=False):
    dev = Path("/dev/disk/by-partuuid") / p["partuuid"]

    def check():
        info = dev.stat()
        require(
            stat.S_ISBLK(info.st_mode)
            and dev.resolve().name == p["name"]
            and f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}" == p["maj:min"],
            "Device changed. Restart setup.",
        )

    check()
    folder = Path(tempfile.mkdtemp(dir="/run"))
    try:
        opts = "nodev,nosuid,noexec," + (
            "rw" if write else ("ro,noload" if p["fstype"] == "ext4" else "ro")
        )
        run("/usr/bin/mount", "-t", p["fstype"], "-o", opts, str(dev), str(folder))
        try:
            check()
            require(folder.stat().st_dev == dev.stat().st_rdev, "Unexpected mount.")
            yield folder
        finally:
            run("/usr/bin/umount", str(folder))
    finally:
        folder.rmdir()


def empty(folder, root=False):
    for item in folder.iterdir():
        require(
            root
            and item.name == "lost+found"
            and not item.is_symlink()
            and item.is_dir()
            and not any(item.iterdir()),
            "Reserved volume contains files. Nothing will be overwritten.",
        )


def preflight():
    d, old, boot, root = inspect()
    with mounted(old) as oc:
        require(
            (oc / "EFI/OC/OpenCore.efi").is_file()
            and (oc / "EFI/OC/config.plist").is_file(),
            "OpenCore was not found on the original EFI partition.",
        )
    with mounted(boot) as b, mounted(root) as r:
        empty(b)
        empty(r, True)
    return d, boot, root


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def install_app(source, app, expected):
    shutil.copyfile(source, app)
    # Live sessions use umask 077. A normal user must be able to launch this file.
    app.chmod(0o644)
    require(
        digest(app) == expected and app.stat().st_mode & stat.S_IROTH,
        "Desktop verification failed.",
    )


def boot_menu(uid):
    require(re.fullmatch(GUID, uid, re.IGNORECASE), "Invalid ORYONROOT identifier.")
    text = f"search --no-floppy --fs-uuid --set=root {uid}\nset default=0\nset timeout_style=hidden\nset timeout=2\n"
    for title, options in (
        (
            "Installed system",
            "quiet loglevel=3 systemd.show_status=error rd.systemd.show_status=error",
        ),
        ("OpenCore compatibility", "quiet efi=noruntime"),
        ("Basic graphics", "nomodeset"),
        ("OpenCore compatibility + basic graphics", "nomodeset efi=noruntime"),
    ):
        text += (
            f"menuentry 'ORYON OS   |   {title}' {{\n"
            f" linux /vmlinuz root=UUID={uid} ro {options} noresume systemd.gpt_auto=0\n"
            " initrd /initrd.img\n}\n"
        )
    return text


MENU_PATHS = ("boot/grub/grub.cfg", "EFI/debian/grub.cfg", "EFI/boot/grub.cfg")


def installed_boot(tree, cmdline, root_device):
    """Reuse installer checks, allowing only the current root to be mounted."""
    import copy

    snapshot = copy.deepcopy(tree)
    roots = [
        p
        for disk in snapshot
        for p in disk.get("children", [])
        if p.get("label") == "ORYONROOT"
    ]
    require(len(roots) == 1, "Expected one ORYONROOT.")
    root = roots[0]
    require(
        root["mountpoints"] == ["/"]
        and root["maj:min"] == root_device
        and "root=UUID=" + root["uuid"] in cmdline.split(),
        "Boot into the installed ORYON desktop first.",
    )
    root["mountpoints"] = [None]
    _, _, boot, verified = plan(snapshot)
    require(root == verified, "Unexpected system volume.")
    return boot, root["uuid"]


def quiet_menu(original, uid, cmdline):
    require(re.fullmatch(GUID, uid), "Invalid root ID.")
    # P3 had just two options. Allow its documented EFI workaround including
    # the extra space inserted by the field repair. Never remove that option.
    installed = "menuentry 'ORYON OS   |   Installed system' {"
    basic = "menuentry 'ORYON OS   |   Basic graphics' {"
    prefix = f"search --no-floppy --fs-uuid --set=root {uid}\n"
    old = f"{prefix}set timeout=5\n"
    for title, option in [(installed, "quiet"), (basic, "nomodeset")]:
        old += f"{title}\n linux /vmlinuz root=UUID={uid} ro {option} noresume systemd.gpt_auto=0\n initrd /initrd.img\n}}\n"
    previous = (
        boot_menu(uid)
        .replace(
            "set default=0\nset timeout_style=hidden\nset timeout=2", "set timeout=6"
        )
        .replace(
            "quiet loglevel=3 systemd.show_status=error rd.systemd.show_status=error",
            "quiet",
        )
    )
    valid = [old, previous, boot_menu(uid)] + [
        old.replace(" noresume", space + "efi=noruntime noresume")
        for space in (" ", "  ")
    ]
    require(original in valid, "Unrecognized or customized menu. Left unchanged.")
    compatibility = (
        "efi=noruntime" in cmdline.split()
        or "efi=noruntime" in original.split("initrd", 1)[0]
    )
    updated = boot_menu(uid)
    if compatibility:
        updated = updated.replace(
            "quiet loglevel", "quiet efi=noruntime loglevel", 1
        ).replace("nomodeset noresume", "nomodeset efi=noruntime noresume")
    return updated


def menu_files(folder):
    require(
        (folder / ".disk/info").read_bytes() == b"ORYON OS P3\n"
        and not (folder / "EFI/OC").exists()
        and not (folder / "EFI/APPLE").exists(),
        "Expected a dedicated ORYON boot volume.",
    )
    return [folder / name for name in MENU_PATHS]


def menu_update(folder, uid, cmdline, restore, apply=False):
    paths = menu_files(folder)
    copies = [p.with_suffix(".cfg.oryon-original") for p in paths]
    require(
        all(p.is_file() and p.stat().st_size < 8192 for p in paths)
        and all(
            not p.exists() or (p.is_file() and p.stat().st_size < 8192) for p in copies
        ),
        "Unexpected boot menu files.",
    )
    old = paths[0].read_bytes()
    require(
        len(old) < 8192 and all(p.read_bytes() == old for p in paths),
        "Boot menu copies do not match.",
    )
    if restore:
        new = copies[0].read_bytes()
        require(
            all(p.read_bytes() == new for p in copies)
            and old
            in (
                quiet_menu(new.decode(), uid, "").encode(),
                quiet_menu(new.decode(), uid, "efi=noruntime").encode(),
            ),
            "Menu was customized after setup. Restore stopped.",
        )
    else:
        new = quiet_menu(old.decode(), uid, cmdline).encode()
        require(
            all(not p.exists() or p.read_bytes() == old for p in copies),
            "A different backup already exists.",
        )
    require(new != old, "Menu already set.")
    if not apply:
        return old, new
    if not restore:
        for p in copies:
            if not p.exists():
                with p.open("xb") as f:
                    f.write(old)
                    f.flush()
                    os.fsync(f.fileno())
            require(p.read_bytes() == old, "Backup failed.")

    def replace(path, data):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            try:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
                f.close()
                require(temp.read_bytes() == data, "Staging failed.")
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)

    changed = []
    try:
        for path in paths:
            replace(path, new)
            changed.append(path)
            require(path.read_bytes() == new, "Menu verification failed.")
    except BaseException:
        for path in reversed(changed):
            replace(path, old)
        raise
    return old, new


def adjust_startup(restore):
    def target():
        tree = json.loads(run("/usr/bin/lsblk", "-bJ", "-o", COLUMNS))["blockdevices"]
        cmdline = Path("/proc/cmdline").read_text()
        device = os.stat("/").st_dev
        boot, uid = installed_boot(
            tree, cmdline, f"{os.major(device)}:{os.minor(device)}"
        )
        return boot, uid, cmdline

    boot, uid, cmdline = target()
    with mounted(boot) as folder:
        before, after = menu_update(folder, uid, cmdline, restore)
    print(
        "ORYONBOOT", boot["name"], "·", "Restore menu" if restore else "Quiet startup"
    )
    print(after.decode())
    require(input("Type ORYONBOOT to save this menu: ") == "ORYONBOOT", "Cancelled.")
    require(target() == (boot, uid, cmdline), "Disk changed. Cancelled.")
    with mounted(boot, write=True) as folder:
        require(
            menu_update(folder, uid, cmdline, restore) == (before, after),
            "Menu changed. Cancelled.",
        )
        menu_update(folder, uid, cmdline, restore, apply=True)
        os.sync()
    print("Boot menu saved. Press Esc as ORYON starts for recovery options.")


def valid_password(password):
    return 1 <= len(password.encode("utf-8")) <= 128 and password.isprintable()


def valid_login(name):
    return bool(re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", name)) and name not in (
        "root",
        "daemon",
        "nobody",
        "bin",
        "sys",
        "sync",
        "www-data",
    )


def deploy(key, password, login="user"):
    require(valid_login(login), "Invalid login name.")
    if login != "user":
        entries = (BASE / "etc/passwd").read_text().splitlines()
        require(
            not any(line.startswith(login + ":") for line in entries)
            and not os.path.lexists(BASE / "home" / login),
            "Login name already exists.",
        )
    require(
        valid_password(password),
        "Use 1 to 128 bytes of printable text.",
    )
    print("Checking live image and partition identities", flush=True)
    require(
        digest(MEDIA / "live/filesystem.squashfs") == SQUASH, "Unexpected base system."
    )
    checks = {
        n: h
        for h, n in (
            line.split("  ./", 1)
            for line in (MEDIA / "sha256sum.txt").read_text().splitlines()
        )
    }
    for name in ["oryon.pyz", "EFI/boot/bootx64.efi", "EFI/boot/grubx64.efi"]:
        require(digest(MEDIA / name) == checks[name], "Source verification failed.")
    d, boot, root = preflight()
    require(identity(d) == key, "Disk layout changed. Restart setup.")
    with mounted(root, True) as r, mounted(boot, True) as b:
        empty(r, True)
        empty(b)
        print("Installing Debian and ORYON on ORYONROOT", flush=True)
        run("/usr/bin/cp", "-ax", str(BASE) + "/.", str(r))
        print("Creating the local account and configuring startup", flush=True)
        uid = root["uuid"]
        (r / "etc/fstab").write_text(
            f"UUID={uid} / ext4 defaults,errors=remount-ro 0 1\n"
        )
        (r / "etc/hostname").write_text("oryon\n")
        (r / "etc/hostname").chmod(0o644)
        (r / "etc/hosts").write_text(
            "127.0.0.1 localhost\n127.0.1.1 oryon\n::1 localhost\n"
        )
        (r / "etc/machine-id").write_text("")
        app = r / "opt/oryon/installed.pyz"
        install_app(MEDIA / "oryon.pyz", app, checks["oryon.pyz"])
        launcher = r / "opt/oryon/launch.py"
        code = launcher.read_text()
        require("if medium.is_file():" in code, "Unrecognized launcher.")
        launcher.write_text(
            code.replace(
                "if medium.is_file():",
                'launch(Path("/opt/oryon/installed.pyz"))\nif medium.is_file():',
                1,
            )
        )
        # Use shadow-utils against the offline root, without binding /dev or firmware.
        hashed = run(
            "/usr/bin/openssl", "passwd", "-6", "-stdin", data=password.encode() + b"\n"
        ).strip()
        run("/usr/sbin/chpasswd", "-R", str(r), "-e", data=b"user:" + hashed + b"\n")
        run("/usr/sbin/usermod", "-R", str(r), "-aG", "sudo,netdev", "user")
        if login != "user":
            run(
                "/usr/sbin/usermod",
                "-R",
                str(r),
                "-l",
                login,
                "-m",
                "-d",
                "/home/" + login,
                "user",
            )
        for name in ("vmlinuz", "initrd.img"):
            require(
                any((r / "boot").glob(name + "-*")) and (r / name).is_symlink(),
                "Missing Linux boot files.",
            )
        print("Verifying boot files on the separate ORYONBOOT volume", flush=True)
        cfg = boot_menu(uid)
        for name in MENU_PATHS:
            path = b / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(cfg)
        (b / ".disk").mkdir()
        (b / ".disk/info").write_text("ORYON OS P3\n")
        os.sync()
        for name in ("EFI/boot/grubx64.efi", "EFI/boot/bootx64.efi"):
            shutil.copyfile(MEDIA / name, b / name)
            require(digest(b / name) == checks[name], "Loader verification failed.")
        os.sync()


if __name__ == "__main__":
    try:
        if sys.argv[1] == "scan":
            disk, boot, root = preflight()
            print(
                json.dumps(
                    [
                        identity(disk),
                        f"{disk['model']}  /dev/{disk['name']}\n{root['name']}   ORYONROOT   {root['size'] / 2**30:.1f} GiB     •     {boot['name']}   ORYONBOOT   {boot['size'] / 2**20:.0f} MiB",
                    ]
                )
            )
        else:
            deploy(
                sys.argv[1],
                sys.stdin.readline().rstrip("\n"),
                sys.argv[2] if len(sys.argv) > 2 else "user",
            )
    except subprocess.CalledProcessError as error:
        print(
            Path(error.cmd[0]).name
            + ": "
            + error.stderr.decode(errors="replace")[-220:],
            file=sys.stderr,
        )
        sys.exit(1)
    except (ValueError, OSError, KeyError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
