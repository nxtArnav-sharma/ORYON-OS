"""Collect attribution from the checked-out Cargo packages for the Linux target."""

import json
import subprocess
from pathlib import Path

NATIVE = Path(__file__).resolve().parents[1] / "native"


def generate():
    graph = json.loads(
        subprocess.check_output(
            [
                "cargo",
                "metadata",
                "--format-version",
                "1",
                "--locked",
                "--filter-platform",
                "x86_64-unknown-linux-musl",
            ],
            cwd=NATIVE,
        )
    )
    groups = {}
    for package in sorted(graph["packages"], key=lambda p: (p["name"], p["version"])):
        if package["id"] == graph["resolve"]["root"]:
            continue
        directory = Path(package["manifest_path"]).parent
        files = sorted(
            p
            for p in directory.iterdir()
            if p.name.upper().startswith(("LICENSE", "NOTICE", "COPYRIGHT"))
            and p.is_file()
        )
        if not files:
            raise ValueError(f"Missing notices for {package['name']}")
        for path in files:
            body = "\n".join(
                line.rstrip()
                for line in path.read_text("utf-8-sig").strip().splitlines()
            )
            groups.setdefault(body, []).append(
                f"{package['name']} {package['version']} ({package['license']}) / {path.name}"
            )
    out = ["Third-party notices for ORYON Engine • x86_64-unknown-linux-musl"]
    for body, packages in groups.items():
        out.append("=" * 72 + "\n" + "\n".join(packages) + "\n\n" + body)
    (NATIVE / "LICENSES.txt").write_text(
        "\n\n".join(out) + "\n", encoding="utf8", newline="\n"
    )


if __name__ == "__main__":
    generate()
