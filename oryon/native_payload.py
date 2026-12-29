"""Materialize the signed engine on demand. A previous release keeps its own copy."""

from functools import lru_cache
import hashlib
import os
import platform
import sys
import tempfile
import zipfile
from pathlib import Path
from . import VERSION


def extract(archive, folder):
    with zipfile.ZipFile(archive) as z:
        if z.getinfo("native/oryon-engine").file_size > 10 * 1024**2:
            return None
        digest = z.read("native/sha256").decode("ascii")
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            return None
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = folder.lstat()
        if folder.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None
        path = folder / ("engine-" + digest)
        if not path.is_symlink() and path.is_file() and os.access(path, os.X_OK):
            with path.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() == digest:
                    return path
        data = z.read("native/oryon-engine")
        if hashlib.sha256(data).hexdigest() != digest:
            return None
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            temp = Path(tmp.name)
            try:
                tmp.write(data)
                tmp.flush()
                os.fchmod(tmp.fileno(), 0o700)
                os.fsync(tmp.fileno())
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        return path if os.access(path, os.X_OK) else None


@lru_cache(maxsize=1)
def executable():
    if (
        sys.platform != "linux"
        or platform.machine() != "x86_64"
        or os.geteuid() == 0
        or os.getenv("ORYON_NO_NATIVE")
    ):
        return None
    try:
        archive = getattr(__loader__, "archive", None)
        if archive:
            return extract(archive, Path.home() / ".cache/oryon/engine" / VERSION)
        engine = Path("/opt/oryon/oryon-engine")
        return engine if engine.is_file() and os.access(engine, os.X_OK) else None
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return None
