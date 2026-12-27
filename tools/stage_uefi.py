"""Stage a UEFI live tree from a verified ORYON preview without formatting."""

import hashlib
import io
import sys
import zipfile
from pathlib import Path

import pycdlib


def verify(base):
    for line in (base / "sha256sum.txt").read_text().splitlines():
        want, name = line.split("  ./", 1)
        with (base / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != want:
                raise ValueError(name)


def stage(iso, base):
    cd = pycdlib.PyCdlib()
    cd.open(str(iso))
    try:
        src = io.BytesIO()
        cd.get_file_from_iso_fp(src, rr_path="/sha256sum.txt")
        lines = src.getvalue().decode().splitlines()
        take = []
        for line in lines:
            want, name = line.split("  ./", 1)
            if (
                ".." in Path(name).parts
                or ":" in name
                or "\\" in name
                or name.startswith("/")
            ):
                raise ValueError(name)
            if (
                name.startswith((".disk/", "boot/grub/", "live/", "EFI/"))
                or name == "oryon.pyz"
            ):
                take.append(line)
        if any(
            (base / n).exists()
            for n in (".disk", "boot", "live", "EFI", "oryon.pyz", "sha256sum.txt")
        ):
            raise FileExistsError("Destination already has boot files")
        for line in sorted(
            lines, key=lambda line: line.endswith(" ./EFI/boot/bootx64.efi")
        ):
            want, name = line.split("  ./", 1)
            with cd.open_file_from_iso(rr_path="/" + name) as f:
                h = hashlib.sha256()

                def stream(dest, h=h, f=f):
                    while chunk := f.read(1024 * 1024):
                        h.update(chunk)
                        if dest:
                            dest.write(chunk)

                if line in take:
                    path = base / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("xb") as out:
                        stream(out)
                else:
                    stream(None)
                if h.hexdigest() != want:
                    raise ValueError(name)
        with (base / "sha256sum.txt").open("x", newline="\n") as out:
            out.write("\n".join(take) + "\n")
        with zipfile.ZipFile(base / "oryon.pyz") as z:
            if z.testzip() or "oryon/dualboot.py" not in z.namelist():
                raise ValueError("Application missing or damaged")
        verify(base)
        print(len(lines), "ISO checks and", len(take), "UEFI files verified")
    finally:
        cd.close()


if __name__ == "__main__":
    stage(Path(sys.argv[1]), Path(sys.argv[2]))
