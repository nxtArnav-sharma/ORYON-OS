"""Run from the repository with python -m tools.test_server09 --live.

Only public metadata is requested. No game downloads, sign-in or service changes.
Set ORYON_TEST_ENGINE to exercise an uninstalled engine binary.
"""

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from oryon import content, core, hosting, native, network

JAVA = r"""
import java.net.*;
class LocalStatus {
    public static void main(String[] args) throws Exception {
        try (ServerSocket server = new ServerSocket(0,1,InetAddress.getByName("127.0.0.1"))) {
            server.setSoTimeout(6000);
            System.out.println(server.getLocalPort());
            try (Socket incoming = server.accept()) {
                incoming.setSoTimeout(2000);
                byte[] request = incoming.getInputStream().readNBytes(22);
                if (request.length != 22 || request[0] != 19 || request[21] != 0)
                    throw new IllegalArgumentException("Expected Java status request");
                byte[] data = "{\"players\":{\"online\":3}}".getBytes("UTF-8");
                var out = incoming.getOutputStream();
                out.write(new byte[]{(byte)(data.length+2),0,(byte)data.length});
                out.write(data);
            }
        }
    }
}
"""


def local_status(folder):
    if not shutil.which("java") or not shutil.which("javac"):
        print("SKIP local Java fixture requires a JDK")
        return
    source = folder / "LocalStatus.java"
    source.write_text(JAVA)
    with subprocess.Popen(
        ["java", str(source)], cwd=folder, stdout=subprocess.PIPE, text=True
    ) as proc:
        try:
            port = int(proc.stdout.readline())
            counts = list(hosting._counts([port]))
            core.check(
                proc.wait(timeout=8) == 0 and counts == [3], "Unexpected Java status"
            )
        finally:
            if proc.poll() is None:
                proc.kill()
    print("PASS local Java protocol fixture", flush=True)


def live():
    version = "1.21.4"
    failed = []

    def modrinth():
        core.create("Probe", "Fabric", version, 25565, 1024)
        found = network.search("Probe", "fabric api", "Modrinth")
        project = next(pid for title, pid in found if title.lower() == "fabric api")
        plan = content.plan("Probe", project)
        core.check(
            plan[project]["folder"] == "mods", "Expected a compatible Fabric mod"
        )

    checks = {
        kind: (lambda k=kind: network.resolve(k, version))
        for kind in ("Vanilla", "Fabric", "Paper")
    }
    checks["NeoForge"] = lambda: network.loader_url("NeoForge", version)
    checks["Modrinth"] = modrinth
    for name, check in checks.items():
        try:
            check()
            print("PASS", name, version, flush=True)
        except (OSError, ValueError, KeyError, StopIteration, TypeError) as exc:
            print("FAIL", name, type(exc).__name__, str(exc)[:120], flush=True)
            failed.append(name)
    if failed:
        raise SystemExit("Metadata failures in " + ", ".join(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Check public provider metadata online"
    )
    args = parser.parse_args()
    engine = os.getenv("ORYON_TEST_ENGINE") or native.executable()
    request = native.request

    def checked(area, action, payload, **kwargs):
        value = request(area, action, payload, **kwargs)
        if engine and value is None:
            raise RuntimeError(f"Missing native response for {area} {action}")
        return value

    print("Checking", "Rust engine" if engine else "Python fallback", flush=True)
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.object(core, "SERVERS", Path(temp) / "servers"),
        patch.object(native, "executable", return_value=engine),
        patch.object(native, "request", side_effect=checked),
    ):
        local_status(Path(temp))
        if args.live:
            live()


if __name__ == "__main__":
    main()
