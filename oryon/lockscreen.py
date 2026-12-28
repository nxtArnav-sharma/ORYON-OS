"""Branded background for swaylock. The compositor and PAM own the lock."""

import os
import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QProcess, QRect, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QMessageBox

from . import appearance, system
from .visual import Logo, pix


def available():
    return bool(
        os.getenv("ORYON_SHELL")
        and os.getenv("WAYLAND_DISPLAY")
        and not system.live()
        and shutil.which("swaylock")
    )


def background(size):
    theme = appearance.Theme()
    w, h = size.width(), size.height()
    canvas = QPixmap(w, h)
    canvas.fill(QColor("#0d1729"))
    p = QPainter(canvas)
    if not theme.contrast:
        lake = pix("lake.png").scaled(
            size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
        )
        p.drawPixmap((w - lake.width()) // 2, (h - lake.height()) // 2, lake)
        p.fillRect(canvas.rect(), QColor(5, 11, 28, 168))
    p.save()
    p.translate(w // 2 - 23, h // 2 - 211)
    Logo.draw(p, 46)
    p.restore()
    name = appearance.display_name()
    p.setPen(Qt.white)
    font = QFont("Inter")
    font.setPixelSize(28 if theme.large else 24)
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRect(0, h // 2 - 158, w, 46), Qt.AlignCenter, name)
    font.setBold(False)
    font.setPixelSize(20 if theme.large else 17)
    p.setFont(font)
    p.drawText(
        QRect(0, h // 2 + 107, w, 52),
        Qt.AlignCenter,
        "Type your login password and press Enter",
    )
    p.end()
    return canvas


def lock(desktop):
    if not available():
        QMessageBox.information(
            desktop,
            "Screen lock",
            "Use an installed Wayland session with swaylock. Check System Settings → General.",
        )
        return
    if getattr(desktop, "_locker", None) is not None:
        return
    try:
        folder = tempfile.TemporaryDirectory(dir=os.getenv("XDG_RUNTIME_DIR"))
    except OSError as error:
        QMessageBox.warning(desktop, "Screen lock", str(error))
        return
    image = str(Path(folder.name) / "lock.png")
    args = [
        "-c",
        "111729",
        "-F",
        "--inside-color",
        "101c32",
        "--ring-color",
        "79dfea",
        "--key-hl-color",
        "f0faff",
        "--indicator-radius",
        "64",
    ]
    if background(desktop.screen().size()).save(image):
        args.extend(["-i", image, "-s", "center"])
    process = QProcess(desktop)
    desktop._locker = process

    def done(ok):
        if desktop._locker is not process:
            return
        desktop._locker = None
        folder.cleanup()
        process.deleteLater()
        if not ok:
            QMessageBox.warning(
                desktop,
                "Screen lock failed",
                "This session may still be unlocked. Check swaylock and your compositor.",
            )

    process.finished.connect(
        lambda code, status: done(code == 0 and status == QProcess.NormalExit)
    )
    process.errorOccurred.connect(
        lambda error: done(False) if error == QProcess.FailedToStart else None
    )
    process.start(shutil.which("swaylock"), args)
