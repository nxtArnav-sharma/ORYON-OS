"""Select signed per-user updates with fallback to the included application."""
import os
import subprocess
import sys
from pathlib import Path

root=Path.home()/".local/share/oryon/updates"
public=Path("/opt/oryon/release.pub")
medium=Path("/run/live/medium/oryon.pyz")
if not medium.exists():
    medium=Path("/lib/live/mount/medium/oryon.pyz")


def launch(archive):
    os.execv(sys.executable,[sys.executable,"-I",str(archive),*sys.argv[1:]])


if (root/"active").is_file():
    import re
    tag=(root/"active").read_text().strip()
    if re.fullmatch(r"\d+\.\d+\.\d+",tag):
        pkg=root/tag/"oryon.pyz"
        if pkg.is_file() and subprocess.run(["openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",str(public),"-in",str(pkg),"-sigfile",str(pkg)+".sig"],capture_output=True,check=False).returncode==0:
            launch(pkg)
if medium.is_file():
    launch(medium)
os.environ["PYTHONPATH"]="/opt/oryon"
os.execv(sys.executable,[sys.executable,"-P","-m","oryon",*sys.argv[1:]])
