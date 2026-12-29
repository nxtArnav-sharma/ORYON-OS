"""Package ORYON as a self-contained Python application, without bytecode or secrets."""

import hashlib
import io
import mmap
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAPACITY = 16 * 1024**2
MARKER = b"ORYON_LIVE_APPLICATION_02"


def package(live=False):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as out:
        if live:
            out.writestr("medium", MARKER, zipfile.ZIP_STORED)
        out.writestr("__main__.py", "from oryon.__main__ import main\nmain()\n")
        out.writestr(
            "version",
            re.search(
                r'VERSION = "([^"]+)"', (ROOT / "oryon/__init__.py").read_text()
            ).group(1),
        )
        for path in sorted((ROOT / "oryon").rglob("*")):
            if path.is_file() and path.suffix in (
                ".py",
                ".svg",
                ".png",
                ".html",
                ".txt",
                ".json",
            ):
                out.write(path, path.relative_to(ROOT).as_posix())
        engine = os.getenv("ORYON_ENGINE")
        if engine:
            binary = Path(engine).read_bytes()
            if (
                not binary.startswith(b"\x7fELF\x02\x01")
                or binary[18:20] != b">\0"
                or not 4096 < len(binary) <= 10 * 1024**2
            ):
                raise ValueError("Expected a Linux x86-64 engine")
            out.writestr("native/oryon-engine", binary)
            out.writestr("native/sha256", hashlib.sha256(binary).hexdigest())
            for name in ("LICENSES.txt", "Cargo.lock"):
                path = ROOT / "native" / name
                out.write(path, "native/" + name)
        for file in ("NOTICE", "LICENSE"):
            out.write(ROOT / file, file)
    if not live:
        if len(stream.getvalue()) > 32 * 1024**2:
            raise ValueError("Exceeds signed updater size limit")
        return stream.getvalue()
    # Fixed-length ZIP member for local preview rebuilds without remaking Debian.
    with zipfile.ZipFile(stream, "a") as out:
        space = CAPACITY - len(stream.getvalue()) - 76 - 2 * len("padding")
        if space < 0:
            raise ValueError("Desktop exceeds live image slot")
        out.writestr("padding", bytes(space), zipfile.ZIP_STORED)
    assert len(stream.getvalue()) == CAPACITY
    return stream.getvalue()


def autoboot(path):
    """Set the live BIOS menu timeout in place after live-build generates its menu."""
    cfg = b"include menu.cfg\ndefault vesamenu.c32\nprompt 0\ntimeout 0\n"
    with path.open("r+b") as file, mmap.mmap(file.fileno(), 0) as iso:
        start = iso.find(cfg)
        if start < 0:
            return
        digest = hashlib.sha256(cfg).hexdigest().encode()
        pos = iso.find(digest + b"  ./isolinux/isolinux.cfg")
        if pos < 0 or start % 2048:
            raise ValueError("Unrecognized ISOLINUX layout")
        timed = cfg.replace(b"timeout 0", b"timeout 9")
        iso[start : start + len(cfg)] = timed
        iso[pos : pos + 64] = hashlib.sha256(timed).hexdigest().encode()


def enable_vm_storage(path):
    """Enable Debian live persistence on an explicit VirtualBox BIOS preview copy."""
    with path.open("r+b") as file, mmap.mmap(file.fileno(), 0) as iso:
        start = iso.find(b"label live-amd64\n\tmenu label ")
        if start < 0 or start % 2048:
            raise ValueError("Unrecognized live menu")
        cfg = iso[start : iso.find(b"\0", start, start + 2048)]
        digest = hashlib.sha256(cfg).hexdigest().encode()
        pos = iso.find(digest + b"  ./isolinux/live.cfg")
        new = cfg.replace(b"components quiet splash\n", b"components persistence \n", 1)
        if b"^Live system (amd64)" in cfg and new != cfg:
            new = new.replace(b"^Live system (amd64)", b"^ORYON OS 0.3", 1).replace(
                b"components persistence \n", b"components persistence quiet  \n", 1
            )
        if pos < 0 or new == cfg or len(new) != len(cfg):
            raise ValueError("Live menu cannot be updated")
        iso[start : start + len(cfg)] = new
        iso[pos : pos + 64] = hashlib.sha256(new).hexdigest().encode()


def preview(src, dest, persistent=False):
    """Update only the ORYON application on a copy of our own preview media."""
    data = package(True)
    if dest.exists() or src.resolve() == dest.resolve():
        raise FileExistsError(dest)
    shutil.copyfile(src, dest)
    autoboot(dest)
    if persistent:
        enable_vm_storage(dest)
    with dest.open("r+b") as file, mmap.mmap(file.fileno(), 0) as iso:
        start = iso.find(MARKER) - data.index(MARKER)
        assert start > 0 and start % 2048 == 0
        original = iso[start : start + CAPACITY]
        with zipfile.ZipFile(io.BytesIO(original)) as app:
            assert app.read("medium") == MARKER and app.testzip() is None
        digest = hashlib.sha256(original).hexdigest().encode()
        pos = iso.find(digest + b"  ./oryon.pyz")
        assert pos >= 0
        iso[start : start + CAPACITY] = data
        iso[pos : pos + 64] = hashlib.sha256(data).hexdigest().encode()


if __name__ == "__main__":
    if sys.argv[1] == "autoboot":
        autoboot(Path(sys.argv[2]))
    elif sys.argv[1] in ("preview", "persistent-vm"):
        preview(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[1] == "persistent-vm")
    else:
        Path(sys.argv[2]).write_bytes(package(sys.argv[1] == "live"))
