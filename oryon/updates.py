"""Signed, per-account application upgrades. Never write system files or restart Java."""

import os
import re
import subprocess
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

from . import VERSION, core
from . import network as net

ROOT = Path.home() / ".local/share/oryon/updates"
PUBLIC = Path("/opt/oryon/release.pub")
SETTINGS = Path.home() / ".config/oryon"


@contextmanager
def _transaction():
    """Serialize changes across Settings and CLI processes on Linux."""
    import fcntl

    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise ValueError("Another ORYON update is in progress.") from e
        yield


def _newer(version):
    active = ROOT / "active"
    current = active.read_text().strip() if active.is_file() else VERSION
    if not re.fullmatch(r"\d+\.\d+\.\d+", current):
        current = VERSION
    return all(
        tuple(map(int, version.split("."))) > tuple(map(int, old.split(".")))
        for old in (VERSION, current)
    )


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        f.write(text)
    os.replace(f.name, path)


def flag(key, enabled=None):
    path = SETTINGS / key
    if enabled is True:
        atomic(path, "1")
    elif enabled is False:
        path.unlink(missing_ok=True)
    return path.is_file()


def release():
    try:
        item = net.get(f"https://api.github.com/repos/{net.REPO}/releases/latest")
    except net.HTTPError as e:
        if e.code == 404:
            return None
        raise
    tag = item["tag_name"]
    version = tag.removeprefix("v")
    if (
        not re.fullmatch(r"\d+\.\d+\.\d+", version)
        or item.get("prerelease")
        or item.get("draft")
    ):
        return None
    if not _newer(version):
        return None
    assets = {a["name"]: a for a in item.get("assets", [])}
    if any(n not in assets for n in ("oryon.pyz", "oryon.pyz.sig")):
        return None
    return version, tag, str(item.get("body") or "")[:400]


def verify(directory, version):
    core.check(re.fullmatch(r"\d+\.\d+\.\d+", version), "Invalid update version.")
    pkg = directory / "oryon.pyz"
    result = subprocess.run(
        [
            "openssl",
            "pkeyutl",
            "-verify",
            "-rawin",
            "-pubin",
            "-inkey",
            str(PUBLIC),
            "-in",
            str(pkg),
            "-sigfile",
            str(pkg) + ".sig",
        ],
        capture_output=True,
        timeout=30,
    )
    core.check(
        result.returncode == 0,
        "Signature verification failed. Current version retained.",
    )
    with zipfile.ZipFile(pkg) as z:
        core.check(
            z.read("version").decode() == version and z.testzip() is None,
            "Wrong or corrupted application package.",
        )


def activate(directory, version):
    verify(directory, version)
    # Run the candidate in an isolated preview profile before touching the active pointer.
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        proc = subprocess.run(
            ["/usr/bin/python3", "-I", str(directory / "oryon.pyz"), "selftest"],
            env={
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "HOME": tmp,
                "ORYON_OFFLINE": "1",
                "ORYON_SHELL": "",
                "ORYON_HOME": tmp,
            },
            timeout=45,
            capture_output=True,
        )
        core.check(
            proc.returncode == 0, "Update self-test failed. Previous version retained."
        )
    dst = ROOT / version
    if dst.exists():
        verify(dst, version)
    else:
        directory.rename(dst)
    active = ROOT / "active"
    previous = active.read_text().strip() if active.is_file() else "system"
    if previous == version:
        return version
    atomic(ROOT / "previous", previous)
    for name in ("confirmed", "starting"):
        (ROOT / name).unlink(missing_ok=True)
    atomic(active, version)
    return version


@_transaction()
def install(item, progress=None):
    version, tag, _ = item
    core.check(
        tag in (version, "v" + version) and re.fullmatch(r"\d+\.\d+\.\d+", version),
        "Unknown version.",
    )
    core.check(_newer(version), "Update already selected. Restart the desktop.")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        work = Path(tmp) / "release"
        work.mkdir()
        for filename, limit in [("oryon.pyz.sig", 4096), ("oryon.pyz", 32 * 1024**2)]:
            if progress:
                progress(
                    "Downloading signature…"
                    if filename.endswith(".sig")
                    else "Downloading desktop…"
                )
            url = f"https://github.com/{net.REPO}/releases/download/{tag}/{filename}"
            with net.fetch(url) as response, (work / filename).open("xb") as target:
                data = response.read(limit + 1)
                core.check(0 < len(data) <= limit, "Invalid package size.")
                target.write(data)
        if progress:
            progress("Checking signature and testing the desktop…")
        return activate(work, version)


@_transaction()
def rollback():
    return restore_previous()


def restore_previous():
    core.check((ROOT / "previous").is_file(), "No previous release to restore.")
    previous = (ROOT / "previous").read_text().strip()
    core.check(
        previous == "system" or re.fullmatch(r"\d+\.\d+\.\d+", previous),
        "Invalid recovery target.",
    )
    if previous == "system":
        (ROOT / "active").unlink(missing_ok=True)
    else:
        verify(ROOT / previous, previous)
        atomic(ROOT / "active", previous)
    (ROOT / "previous").unlink()
    flag("automatic", False)
    return previous
