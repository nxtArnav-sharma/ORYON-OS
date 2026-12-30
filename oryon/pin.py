"""Run an allowlisted account action from a verified, private package copy."""

from pathlib import Path

from . import VERSION


def package():
    path = getattr(__loader__, "archive", "")
    if path and Path(path + ".sig").is_file():
        return Path(path).absolute()
    return None


# The operator authorizes the fixed bootstrap through sudo. Stage regular files
# as the caller, then verify the *private copy* before running privileged code.
# Isolated Python (no site or PYTHONPATH), fixed key, no imports from user paths.
BOOTSTRAP = """
import os, stat, subprocess, sys, tempfile, zipfile
from pathlib import Path
os.chdir("/")
os.umask(0o077)
uid=int(os.environ["SUDO_UID"])
os.environ.clear()
os.environ["PATH"]="/usr/sbin:/usr/bin:/sbin:/bin"
path,version,action=sys.argv[1:4]
if action=="rename" and len(sys.argv)==5:
    os.environ["ORYON_LOGIN"]=sys.argv[4]
if action=="graphical" and len(sys.argv)==7:
    os.environ["ORYON_DISPLAY"]=sys.argv[4]
    os.environ["ORYON_MUTE"]="1" if sys.argv[5]=="1" else "0"
    os.environ["ORYON_SKIP_INTRO"]="1" if sys.argv[6]=="1" else "0"
if uid<1000 or uid==65534 or os.geteuid()!=0:
    raise SystemExit("Use your installed administrator account.")
if action in ("set","remove"):
    helper="oryon/pin_service.py"
elif action in ("rename","cancelrename","password","custom","graphical","console","powerpolicy","restorepolicy","quietboot","restoreboot"):
    helper="oryon/accounts.py"
else:
    raise SystemExit("Unknown account action.")
def read(p,limit):
    os.seteuid(uid)
    try:
        with os.fdopen(os.open(p,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW),"rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise SystemExit("Invalid file.")
            result=f.read(limit+1)
            if not 0<len(result)<=limit:
                raise SystemExit("Unexpected package size.")
            return result
    finally:
        os.seteuid(0)
with tempfile.TemporaryDirectory(dir="/run") as folder:
    app=Path(folder)/"package"
    sig=Path(folder)/"signature"
    app.write_bytes(read(path,32*1024*1024))
    sig.write_bytes(read(path+".sig",4096))
    subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin",
        "-inkey","/opt/oryon/release.pub","-in",str(app),"-sigfile",str(sig)],
        check=True, timeout=15)
    with zipfile.ZipFile(app) as z:
        if z.read("version").decode()!=version:
            raise SystemExit("Release version mismatch.")
        source=z.read(helper)
        payload=(z.read("oryon/assets/afterglow.png"),z.read("oryon/greeter.py")) if action=="graphical" else source
        if action=="rename":
            payload=z.read("native/oryon-engine")
        if action in ("quietboot","restoreboot"):
            payload=z.read("oryon/dualboot.py")
    scope={"__name__":"verified_service"}
    exec(compile(source,helper,"exec"),scope)
    scope["configure"](action,uid,payload)
"""


def command(action):
    pkg = package()
    if not pkg or action not in (
        "set",
        "remove",
        "rename",
        "cancelrename",
        "password",
        "custom",
        "graphical",
        "console",
        "powerpolicy",
        "restorepolicy",
        "quietboot",
        "restoreboot",
    ):
        raise ValueError("Account setup requires an installed, signed desktop update.")
    return [
        "-k",
        "--",
        "/usr/bin/python3",
        "-I",
        "-S",
        "-c",
        BOOTSTRAP,
        str(pkg),
        VERSION,
        action,
    ]
