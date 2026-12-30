"""Labwc media keys and session controls for ORYON laptops.

The key handler runs on demand with the standard library alone. The existing
desktop displays its feedback, so an idle session needs no extra process.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

# labwc also runs a copy as "python3 -IS media.py", outside the package.
if __package__:
    from . import native
else:
    native = None

BACKLIGHT = Path("/sys/class/backlight")
KEYS = {
    "XF86AudioRaiseVolume": "up",
    "XF86AudioLowerVolume": "down",
    "XF86AudioMute": "mute",
    "XF86AudioMicMute": "mic",
    "XF86MonBrightnessUp": "bright",
    "XF86MonBrightnessDown": "dim",
}


def _run(*cmd, timeout=3):
    try:
        p = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            env={**os.environ, "LC_ALL": "C"},
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{cmd[0]} timed out.") from exc
    if p.returncode:
        raise RuntimeError(
            (p.stderr.strip() or p.stdout.strip() or f"{cmd[0]} failed")[-400:]
        )
    return p.stdout


def _mixer(mic=False):
    # The first card can be HDMI with no adjustable volume.
    cards = [()] + [
        ("-c", card.name[4:])
        for card in sorted(Path("/proc/asound").glob("card[0-9]*"))
    ]
    for card in cards:
        for control in ("Capture", "Mic") if mic else ("Master", "Speaker", "PCM"):
            try:
                data = _run("amixer", *card, "get", control)
            except RuntimeError:
                continue
            if mic and "cswitch" in data:
                return card, control, data
            if not mic and "pvolume" in data:
                return card, control, data
    raise RuntimeError("No microphone switch." if mic else "No adjustable ALSA output.")


def _level(data):
    if native:
        result = native.request("device", "level", data, timeout=0.25)
        if (
            isinstance(result, list)
            and len(result) == 2
            and type(result[1]) is bool
            and (result[0] is None or type(result[0]) is int and 0 <= result[0] <= 100)
        ):
            return tuple(result)
    levels = (int(p) for p in re.findall(r"\[([0-9]{1,3})%\]", data))
    return next((n for n in levels if n <= 100), None), "[off]" in data


def sound():
    try:
        return _level(_mixer()[2])
    except (OSError, RuntimeError):
        return None, False


def audio(action):
    """Adjust the selected ALSA output or toggle capture on the local input."""
    card, control, data = _mixer(action == "mic")
    if action == "mute" and "pswitch" not in data:
        raise RuntimeError(f"{control} does not support mute.")
    if isinstance(action, int) and 0 <= action <= 100:
        args = (f"{action}%",)
    else:
        args = {
            "mute": ("toggle",),
            "mic": ("toggle",),
            "down": ("5%-",),
            "up": ("5%+",),
        }[action]
        if action == "up" and "pswitch" in data:
            args += ("unmute",)
    return _level(_run("amixer", *card, "set", control, *args))


def _backlight(delta):
    if native and BACKLIGHT == Path("/sys/class/backlight"):
        result = native.request("device", "backlight", delta, timeout=0.25)
        if result == []:
            raise RuntimeError("No laptop backlight detected.")
        if (
            isinstance(result, list)
            and len(result) == 3
            and isinstance(result[0], str)
            and re.fullmatch(r"[\w][\w.:+-]*", result[0])
            and type(result[1]) is int
            and int(bool(delta)) <= result[1] < 2**32
            and type(result[2]) is int
            and 0 <= result[2] <= 100
        ):
            return result
    for device in sorted(
        BACKLIGHT.glob("*"), key=lambda p: (p.name.startswith("acpi_video"), p.name)
    ):
        try:
            maximum = int((device / "max_brightness").read_text())
            current = int((device / "brightness").read_text())
        except (OSError, ValueError):
            continue
        if maximum < 1 or not 0 <= current <= maximum:
            continue
        if delta:
            step = max(1, round(abs(delta) * maximum / 100))
            floor = max(1, round(maximum * 0.05))
            current = max(floor, min(maximum, current + (step if delta > 0 else -step)))
        return device.name, current, round(current * 100 / maximum)
    raise RuntimeError("No laptop backlight detected.")


def brightness(delta=0):
    """Compute a target first. Never retry a write through the engine."""
    device, current, percent = _backlight(delta)
    if delta:
        try:
            _run(
                "busctl",
                "--system",
                "call",
                "org.freedesktop.login1",
                "/org/freedesktop/login1/session/self",
                "org.freedesktop.login1.Session",
                "SetBrightness",
                "ssu",
                "backlight",
                device,
                str(current),
            )
        except (OSError, RuntimeError) as exc:
            try:
                _run(
                    "brightnessctl",
                    "-c",
                    "backlight",
                    "-d",
                    device,
                    "set",
                    str(current),
                )
            except (OSError, RuntimeError):
                raise exc
    return percent


def _bindings(natural=False, tap=True, *, legacy=False, p5=False):
    from xml.etree import ElementTree as ET

    root = ET.Element("labwc_config")
    keyboard = ET.SubElement(root, "keyboard")
    ET.SubElement(keyboard, "default")
    for key, action in KEYS.items():
        bind = ET.SubElement(keyboard, "keybind", key=key)
        if action in ("mute", "mic"):
            bind.set("onRelease", "yes")
        ET.SubElement(
            bind,
            "action",
            name="Execute",
            command=f"/usr/bin/python3 -IS ~/.config/oryon/media.py {action}",
        )
    if not legacy:
        # Keep labwc's Alt+Tab and Super+arrow defaults. Make edge snapping
        # easier to discover when moving a window with a small trackpad.
        switcher = ET.SubElement(
            root, "windowSwitcher", show="yes", preview="yes", outlines="yes"
        )
        fields = ET.SubElement(switcher, "fields")
        ET.SubElement(fields, "field", content="trimmed_identifier", width="30%")
        ET.SubElement(fields, "field", content="title", width="70%")
        snapping = ET.SubElement(root, "snapping")
        ET.SubElement(snapping, "range").text = "14"
        overlay = ET.SubElement(snapping, "overlay")
        ET.SubElement(overlay, "enabled").text = "yes"
        delay = ET.SubElement(overlay, "delay")
        ET.SubElement(delay, "outer").text = "140"
        ET.SubElement(delay, "inner").text = "350"
        device = ET.SubElement(
            ET.SubElement(root, "libinput"), "device", category="touchpad"
        )
        ET.SubElement(device, "naturalScroll").text = "yes" if natural else "no"
        ET.SubElement(device, "tap").text = "yes" if tap else "no"
        if not p5:
            desks = ET.SubElement(root, "desktops", number="4")
            ET.SubElement(desks, "popupTime").text = "680"
            rules = ET.SubElement(root, "windowRules")
            rule = ET.SubElement(
                rules,
                "windowRule",
                identifier="org.oryonos.Desktop",
                title="ORYON OS",
                skipWindowSwitcher="yes",
            )
            ET.SubElement(rule, "action", name="ToggleOmnipresent")
            for key, action in (
                ("m", "ToggleMagnify"),
                ("equal", "ZoomIn"),
                ("minus", "ZoomOut"),
            ):
                bind = ET.SubElement(keyboard, "keybind", key="W-C-" + key)
                ET.SubElement(bind, "action", name=action)
            for key, dest in (
                ("Left", "left"),
                ("Right", "right"),
                *[(str(i), str(i)) for i in range(1, 5)],
            ):
                for prefix, action in (
                    ("W-C-", "GoToDesktop"),
                    ("W-C-S-", "SendToDesktop"),
                ):
                    bind = ET.SubElement(keyboard, "keybind", key=prefix + key)
                    ET.SubElement(bind, "action", name=action, to=dest)
    ET.indent(root)
    return "<!-- ORYON media keys -->\n" + ET.tostring(root, encoding="unicode") + "\n"


def _managed(config):
    # Only accept exact P4/P5 output. Never overwrite custom labwc rules.
    if not config.is_symlink():
        if not config.exists():
            return None, False, True
        current = config.read_text()
        if current == _bindings(legacy=True):
            return current, False, True
        natural = "<naturalScroll>yes</naturalScroll>" in current
        tap = "<tap>yes</tap>" in current
        if current in (_bindings(natural, tap), _bindings(natural, tap, p5=True)):
            return current, natural, tap
    raise RuntimeError(
        "Custom labwc configuration detected. Existing shortcuts preserved."
    )


def _install(home, natural=None, tap=None):
    from importlib.resources import files

    from .updates import atomic

    config = home / ".config/labwc/rc.xml"
    helper = home / ".config/oryon/media.py"
    current, old_natural, old_tap = _managed(config)
    natural = old_natural if natural is None else bool(natural)
    tap = old_tap if tap is None else bool(tap)
    desired = _bindings(natural, tap)
    source = files("oryon").joinpath("hotkeys.py").read_text(encoding="utf-8")
    if not helper.is_file() or helper.read_text() != source:
        atomic(helper, source)
    if current != desired:
        atomic(config, desired)
        try:
            _run("labwc", "--reconfigure")
        except (OSError, RuntimeError):
            if config.read_text() == desired:
                if current is None:
                    config.unlink()
                else:
                    atomic(config, current)
            raise
    return natural, tap


def touchpad(natural=None, tap=None):
    """Read or change the active user's managed labwc touchpad settings."""
    if natural is None and tap is None:
        return _managed(Path.home() / ".config/labwc/rc.xml")[1:]
    if not (os.environ.get("ORYON_SHELL") and os.environ.get("LABWC_PID")):
        raise RuntimeError("Touchpad settings require an ORYON desktop session.")
    return _install(Path.home(), natural, tap)


def _feedback_path():
    return Path(os.environ["XDG_RUNTIME_DIR"]) / "oryon-media"


def _hud(window):
    from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer
    from PySide6.QtWidgets import QLabel

    event = _feedback_path()
    event.touch(mode=0o600)
    watcher = QFileSystemWatcher([str(event)], window)
    hud = QLabel(window)
    hud.setAttribute(Qt.WA_TransparentForMouseEvents)
    hud.setTextFormat(Qt.PlainText)
    hud.setStyleSheet(
        "QLabel{background:#182337;color:#f5f9ff;font-size:15px;font-weight:600;"
        "border:1px solid #44536a;border-radius:19px;padding:9px 22px;}"
    )
    hud.hide()
    timer = QTimer(hud)
    timer.setSingleShot(True)
    timer.timeout.connect(hud.hide)

    def display():
        try:
            text = event.read_text()[:80]
        except OSError:
            return
        if text:
            hud.setText(text)
            hud.adjustSize()
            hud.move((window.width() - hud.width()) // 2, 54)
            hud.raise_()
            hud.show()
            timer.start(1400)

    watcher.fileChanged.connect(display)


def activate(window=None):
    if not (os.environ.get("ORYON_SHELL") and os.environ.get("LABWC_PID")):
        return
    try:
        _install(Path.home())
        if window is not None and os.environ.get("XDG_RUNTIME_DIR"):
            _hud(window)
    except (OSError, RuntimeError, UnicodeError) as exc:
        print(f"ORYON media keys: {exc}", file=sys.stderr)


def _handle(key):
    if key in ("bright", "dim"):
        return f"Brightness   {brightness(5 if key == 'bright' else -5)}%"
    volume, muted = audio(key)
    if key == "mic":
        return "Microphone muted" if muted else "Microphone on"
    return "Sound muted" if muted else f"Volume   {volume}%"


if __name__ == "__main__":
    try:
        message = _handle(sys.argv[1])
    except (OSError, RuntimeError) as error:
        message = str(error)
    if os.environ.get("XDG_RUNTIME_DIR"):
        _feedback_path().write_text(message)
