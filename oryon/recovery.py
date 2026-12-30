"""Only count unconfirmed starts of a newly selected signed desktop."""

import os
import shutil
import sys
from pathlib import Path

from . import updates, VERSION, native


def read(name):
    try:
        return (updates.ROOT / name).read_text().strip()
    except (OSError, UnicodeError):
        return ""


def begin():
    if (
        not os.environ.get("ORYON_SHELL")
        or read("active") != VERSION
        or not read("previous")
    ):
        return
    if read("confirmed") == VERSION:
        return
    try:
        if record():
            os.execv("/usr/local/bin/oryon", ["oryon", "gui"])
    except (OSError, ValueError, RuntimeError) as exc:
        print("Startup recovery unavailable:", exc, file=sys.stderr)


@updates._transaction()
def record():
    state = {k: read(k) for k in ("active", "confirmed", "starting", "previous")}
    if state["active"] != VERSION or state["confirmed"] == VERSION:
        return False
    step = native.request("desktop", "startup", state, timeout=0.3)
    previous = state["previous"]
    if step not in ("begin", "retry", "restore"):
        step = {VERSION + " 1": "retry", VERSION + " 2": "restore"}.get(
            state["starting"], "begin"
        )
    if (
        step == "restore"
        and state["starting"] == VERSION + " 2"
        and previous
        and previous != VERSION
    ):
        updates.restore_previous()
        updates.atomic(updates.ROOT / "recovered", VERSION)
        return True
    count = 2 if step == "retry" else 1
    updates.atomic(updates.ROOT / "starting", f"{VERSION} {count}")
    return False


def healthy(window):
    if (
        not window.isVisible()
        or not window.windowHandle()
        or not window.windowHandle().isExposed()
    ):
        return
    if read("active") == VERSION and read("confirmed") != VERSION:
        try:
            updates.atomic(updates.ROOT / "confirmed", VERSION)
            (updates.ROOT / "starting").unlink(missing_ok=True)
        except OSError as exc:
            print("Unable to confirm desktop:", exc, file=sys.stderr)


def _cmdline():
    try:
        return Path("/proc/cmdline").read_text().split()
    except (OSError, UnicodeError):
        return []


def report():
    """Allowlist diagnostics. No logs, account, serial numbers, addresses or server names."""
    import platform
    from . import system

    try:
        from PySide6.QtCore import qVersion

        qt_version = qVersion()
    except ImportError:
        qt_version = "unavailable"
    health = native.request("desktop", "health", {})

    lines = [
        "ORYON " + VERSION,
        "Kernel  " + platform.release(),
        "Qt  " + qt_version,
        "Engine  "
        + (
            "Rust " + VERSION
            if isinstance(health, dict) and health.get("version") == VERSION
            else "Compatibility mode"
        ),
        "EFI runtime  "
        + ("Compatibility mode" if "efi=noruntime" in _cmdline() else "Default"),
        "Session  " + ("Wayland" if os.getenv("WAYLAND_DISPLAY") else "Other"),
        "Profile  " + ("Live" if system.live() else "Installed"),
        "Free space  %.1f GiB" % (shutil.disk_usage(Path.home()).free / 2**30),
    ]
    for name in ("active", "previous", "confirmed", "recovered"):
        v = read(name)
        if v and (
            v == "system" or (len(v) < 24 and all(c in "0123456789." for c in v))
        ):
            lines.append(name.capitalize() + "  " + v)
    for tool in (
        "labwc",
        "swaylock",
        "swayidle",
        "wtype",
        "wdisplays",
        "wlsunset",
        "udisksctl",
        "orca",
        "nmcli",
        "bluetoothctl",
    ):
        lines.append(
            tool + "   " + ("installed" if shutil.which(tool) else "unavailable")
        )
    return "\n".join(lines)


def show(parent):
    from PySide6.QtWidgets import (
        QDialog,
        QVBoxLayout,
        QLabel,
        QPlainTextEdit,
        QPushButton,
        QApplication,
    )

    window = QDialog(parent)
    window.setWindowTitle("Desktop diagnostics")
    box = QVBoxLayout(window)
    box.addWidget(QLabel("Review before copying. Nothing is sent automatically."))
    content = QPlainTextEdit(report())
    content.setReadOnly(True)
    content.setAccessibleName("Diagnostic report")
    box.addWidget(content)
    copy = QPushButton("Copy report")
    copy.clicked.connect(
        lambda: QApplication.clipboard().setText(content.toPlainText())
    )
    box.addWidget(copy)
    window.resize(490, 500)
    window.exec()
    window.deleteLater()
