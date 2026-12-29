"""Native application identity for Qt and Wayland compositors on installed P3."""

import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

from . import updates
from .visual import Logo, pix


def artwork(settings):
    if settings:
        return pix("tile-settings.png")
    tile = QPixmap(128, 128)
    tile.fill(Qt.transparent)
    p = QPainter(tile)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#102035"))
    p.drawRoundedRect(0, 0, 128, 128, 30, 30)
    p.translate(12, 12)
    Logo.draw(p, 104)
    p.end()
    return tile


def register(data, app_id, title, mode, tile):
    icon = data / "icons/hicolor/128x128/apps" / (app_id + ".png")
    entry = data / "applications" / (app_id + ".desktop")
    text = (
        f"[Desktop Entry]\nType=Application\nName={title}\n"
        f"Exec=/usr/local/bin/oryon {mode}\nIcon={app_id}\n"
        "NoDisplay=true\nTerminal=false\nX-ORYON-Managed=true\n"
    )
    if entry.exists() and "X-ORYON-Managed=true" not in entry.read_text(
        encoding="utf8"
    ):
        return
    if not icon.exists() or (
        entry.exists()
        and not icon.is_symlink()
        and QPixmap(str(icon)).toImage() != tile.toImage()
    ):
        icon.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=icon.parent, delete=False) as temp:
            pending = Path(temp.name)
        try:
            if not tile.save(str(pending), "PNG"):
                raise OSError("Could not write ORYON icon")
            pending.replace(icon)
        finally:
            pending.unlink(missing_ok=True)
    if not entry.exists() or entry.read_text(encoding="utf8") != text:
        updates.atomic(entry, text)


def configure(app, settings):
    title = "System Settings" if settings else "ORYON OS"
    app_id = "org.oryonos." + ("Settings" if settings else "Desktop")
    app.setApplicationName(app_id)
    app.setApplicationDisplayName(title)
    app.setDesktopFileName(app_id)
    tile = artwork(settings)
    app.setWindowIcon(QIcon(tile))
    if sys.platform.startswith("linux") and os.getenv("ORYON_SHELL"):
        data = Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation))
        try:
            register(data, app_id, title, "settings" if settings else "gui", tile)
        except (OSError, UnicodeError) as exc:
            print(f"ORYON icon unavailable. {exc}", file=sys.stderr)
