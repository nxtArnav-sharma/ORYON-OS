"""Shared native desktop artwork, controls and low-frequency resource sampling."""

import shutil
from functools import lru_cache
from importlib.resources import files
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import updates

AQUA = "#71f4ff"
TEXT = "#f4f6ff"
MUTED = "#b1b9ce"
STYLE = """
QWidget {color:#f5f6fc; font:14px 'Inter','Segoe UI','DejaVu Sans'; background:transparent;}
QWidget#glassfree,QDialog,QMessageBox,QMenu,QAbstractItemView,QComboBox QAbstractItemView {background:#20212a;}
QFrame#window {background:#20212a;border:1px solid #515261;border-radius:15px;}
QFrame#bar {background:#252631;border-top-left-radius:14px;border-top-right-radius:14px;border-bottom:1px solid #373846;}
QFrame#dock {background:#191b28;border:1px solid #474854;border-radius:22px;}
QFrame#top {background:#111525;border-bottom:1px solid #242738;}
QFrame#sidebar {background:#191a22;border-right:1px solid #343540;border-bottom-left-radius:14px;}
QFrame#divider {background:#444552;}
QFrame#card {background:#2b2c36;border:1px solid #3c3d49;border-radius:13px;}
QFrame#panel {background:#31323f;border:1px solid #444552;border-radius:12px;}
QLabel#heading {font-size:26px;font-weight:670;letter-spacing:-0.5px;}
QLabel#section {font-size:19px;font-weight:600;}
QLabel#brand {font-size:21px;font-weight:750;letter-spacing:1px;}
QLabel#caption {font-size:14px;font-weight:600;}
QLabel#group {font-size:12px;color:#acb3c8;font-weight:600;padding-left:8px;}
QLabel#hint {color:#b1b9ce;font-size:13px;}
QLabel#value {font-size:18px;font-weight:650;}
QLabel#muted {font-size:12px;color:#a1acc5;}
QLabel#ok {color:#60efaf;font-weight:600;}
QLabel#error {color:#ff8e96;}
QPushButton,QComboBox,QLineEdit,QSpinBox,QListWidget,QPlainTextEdit {
background:#1a1d26;border:1px solid #474d5e;border-radius:8px;padding:8px 11px;selection-background-color:#46549b;}
QPushButton,QComboBox {font-weight:530;background:#393b47;border-color:#484a58;}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QPlainTextEdit:focus {border:1px solid #72d6f1;}
QPushButton:hover {background:#42485c;}
QPushButton:pressed {background:#445177;}
QPushButton#primary {background:#5751cd;color:white;border:1px solid #5751cd;font-weight:610;padding:8px 16px;}
QPushButton#primary:hover {background:#5048bc;}
QPushButton#primary:pressed {background:#443aa7;}
QPushButton#nav,QPushButton#toplink {text-align:left;padding:8px 10px;background:transparent;border:0;}
QPushButton#toplink {padding:3px 6px;font-size:13px;}
QPushButton#nav:hover,QPushButton#toplink:hover {background:#343647;}
QPushButton#nav:checked,QPushButton:checked {background:#495dc1;color:#ffffff;}
QPushButton:focus {border:1px solid #8eacff;}
QPushButton:disabled {color:#8891ac;}
QPushButton#primary:disabled {background:#263445;color:#78869c;border-color:#37465c;}
QPlainTextEdit {font:13px 'DejaVu Sans Mono','Consolas';background:#0e121b;color:#cae6ef;}
QMenu {padding:6px;border:1px solid #464858;}
QMenu::item {padding:7px 22px 7px 12px;border-radius:7px;}
QMenu::item:selected {background:#465fc1;color:white;}
QMenu::separator {height:1px;background:#464a58;margin:5px 9px;}
QListWidget::item {padding:8px 14px;border-radius:6px;}
QSlider::groove:horizontal {height:6px;border-radius:3px;background:#434958;}
QSlider::sub-page:horizontal {background:#9caeff;border-radius:3px;}
QSlider::handle:horizontal {width:16px;background:white;border-radius:8px;margin:-5px 0;}
QListWidget::item:selected {background:#44549b;}
QScrollArea,QScrollArea>QWidget>QWidget {border:0;background:transparent;}
QScrollBar:vertical {width:10px; background:transparent;}
QScrollBar::handle:vertical {background:#686d84;border-radius:4px;min-height:28px;margin:0 1px;}
QScrollBar::handle:vertical:hover {background:#979ab4;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QToolTip {background:#242c3e;color:white;border:1px solid #535f76;padding:5px;}
QProgressBar {border:0;background:#2e3644;border-radius:3px;height:6px;}
QProgressBar::chunk {background:#6dedf9;border-radius:3px;}
"""


@lru_cache(maxsize=100)
def pix(name, color=TEXT, size=24):
    pm = QPixmap()
    if name.endswith(".png"):
        pm.loadFromData(files("oryon").joinpath("assets", name).read_bytes())
    else:
        svg = (
            files("oryon").joinpath("assets", name + ".svg").read_text(encoding="utf8")
        )
        svg = (
            svg.replace("currentColor", color)
            .replace('width="24"', f'width="{size * 2}"')
            .replace('height="24"', f'height="{size * 2}"')
            .replace('stroke-width="2"', 'stroke-width="1.8"')
        )
        if not pm.loadFromData(svg.encode(), "SVG"):
            # Minimal Qt installs may omit the SVG image format plugin.
            bitmap = files("oryon").joinpath("assets", name + ".png")
            if not bitmap.is_file():
                return pm
            pm.loadFromData(bitmap.read_bytes())
            p = QPainter(pm)
            p.setCompositionMode(QPainter.CompositionMode_SourceIn)
            p.fillRect(pm.rect(), QColor(color))
            p.end()
    return pm


def icon(name, color=TEXT):
    if name in ("launcher", "pictures", "block"):
        return app_icon(name)
    return QIcon(pix(name, color))


TILES = frozenset(
    (
        "folder",
        "compass",
        "terminal",
        "block",
        "activity",
        "settings",
        "circle-arrow-up",
        "trash-2",
        "launcher",
        "archive",
        "pictures",
        "lock",
    )
)


def app_icon(art):
    """Use the same alpha tiles in the Dock, app switcher and window chrome."""
    if art == "server":
        art = "block"
    if art in TILES:
        return QIcon(pix(f"tile-{art}.png"))
    return icon(art)


def frame(name="card", vertical=False, pad=14, gap=10):
    w = QFrame()
    w.setObjectName(name)
    box = (QVBoxLayout if vertical else QHBoxLayout)(w)
    box.setContentsMargins(pad, pad, pad, pad)
    box.setSpacing(gap)
    return w, box


def shadow(p, rect, radius=15):
    """Draw beneath opaque surfaces without blurring the entire widget tree."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    for i in range(12, 0, -1):
        p.setBrush(QColor(0, 0, 12, 3 + (12 - i) * 2))
        bounds = QRectF(rect).translated(0, 5).adjusted(-i, -i, i, i)
        p.drawRoundedRect(bounds, radius + i, radius + i)
    p.restore()


class Logo(QWidget):
    def __init__(self, s=42):
        super().__init__()
        self.setFixedSize(s, s)

    def paintEvent(self, e):
        p = QPainter(self)
        self.draw(p, self.width())
        p.end()

    @staticmethod
    def draw(p, size):
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 44, size / 44)
        p.translate(22, 22)
        p.rotate(-23)
        p.setPen(QPen(QColor(AQUA), 2.5))
        p.drawArc(QRectF(-21, -10, 42, 20), -110 * 16, 210 * 16)
        p.drawArc(QRectF(-21, -10, 42, 20), 127 * 16, 106 * 16)
        p.rotate(23)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(AQUA))
        path = QPainterPath()
        path.moveTo(0, -21)
        for a, b, x, y in [
            (2, -3, 14, 0),
            (2, 3, 0, 21),
            (-2, 3, -14, 0),
            (-2, -3, 0, -21),
        ]:
            path.quadTo(a, b, x, y)
        p.drawPath(path)


class Landscape(QWidget):
    def __init__(self, kind=0, height=84, width=0):
        super().__init__()
        self.kind = kind
        self.setFixedHeight(height)
        if width:
            self.setFixedWidth(width)
        else:
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, e):
        pic = pix("worlds.png")
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 7, 7)
        p.setClipPath(path)
        h = pic.height() / 2
        scale = min(pic.width() / self.width(), (h - 4) / self.height())
        w = self.width() * scale
        hh = self.height() * scale
        p.drawPixmap(
            QRectF(self.rect()),
            pic,
            QRectF((pic.width() - w) / 2, (self.kind + 0.5) * h - hh / 2, w, hh),
        )
        p.end()


def _tile(p, art):
    """Paint a 48-point app mark over the dock tile."""
    if art == "network":
        p.setPen(Qt.NoPen)
        for x, color in [
            (7, "#4bd4d4"),
            (10, "#007486"),
            (13, "#0b4257"),
            (16, "#0b1a31"),
        ]:
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, x, 48 - x * 2, 40 - x), 23 - x, 23 - x)
        p.setPen(QPen(QColor("#ccf9ff"), 1.5))
        p.drawLine(21, 29, 11, 44)
        p.drawLine(27, 29, 37, 44)
        for i in (0, 2, 5, 9):
            p.drawLine(20 - i, 30 + i, 28 + i, 30 + i)
    else:
        p.drawPixmap(7, 7, 34, 34, pix(art, "#ffffff", 36))


class DockIcon(QPushButton):
    def __init__(self, art, title, start, finish, fn):
        super().__init__()
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.art, self.start, self.finish = art, start, finish
        self.setFixedSize(56, 62)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(lambda: fn())
        self.shift = 0
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(135)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self.move_icon)

    def move_icon(self, value):
        self.shift = value
        self.update()

    def slide(self, x):
        self.anim.stop()
        if (
            updates.flag("reduced-motion")
            or updates.flag("power-saver")
            or updates.flag("no-magnify")
        ):
            self.move_icon(0)
            return
        self.anim.setStartValue(float(self.shift))
        self.anim.setEndValue(float(x))
        self.anim.start()

    def enterEvent(self, e):
        self.slide(1)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.slide(0)
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.scale(self.width() / 56, self.height() / 62)
        if self.property("active"):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#eef1ff"))
            p.drawEllipse(QRectF(26, 56, 4, 4))
        s = 46 + 8 * self.shift - 3 * self.isDown()
        if self.hasFocus() and self.window().isActiveWindow():
            s = min(s, 46)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#c0c6ff"), 2))
            p.drawRoundedRect(QRectF(1, 1, 54, 54), 14, 14)
        p.translate((56 - s) / 2, (56 - s) / 2 - self.shift)
        p.scale(s / 48, s / 48)
        if self.art in TILES:
            p.drawPixmap(0, 0, 48, 48, pix(f"tile-{self.art}.png"))
            p.end()
            return
        grad = QLinearGradient(0, 0, 4, 48)
        grad.setColorAt(0, QColor(self.start))
        grad.setColorAt(1, QColor(self.finish))
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor(255, 255, 255, 54), 1))
        p.drawRoundedRect(QRectF(1, 1, 46, 46), 11, 11)
        _tile(p, self.art)
        p.end()


def memory():
    if not Path("/proc/meminfo").exists():
        return None
    values = {
        x.split(":")[0]: int(x.split()[1])
        for x in Path("/proc/meminfo").read_text().splitlines()
    }
    return (values["MemTotal"] - values["MemAvailable"]) / 2**20, values[
        "MemTotal"
    ] / 2**20


def cpu():
    if not Path("/proc/stat").exists():
        return None
    vals = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return sum(vals), vals[3] + vals[4]


class Metric(QFrame):
    def __init__(self, title, symbol, color):
        super().__init__()
        self.setObjectName("card")
        self.setFixedHeight(87)
        self.history = []
        self.title, self.symbol, self.color = title, symbol, color
        self.setAccessibleName(title)
        self.value = "—"

    def sample(self, value, ratio):
        self.value = value
        self.setAccessibleDescription(value)
        self.history = (self.history + [max(0, min(1, ratio))])[-28:]
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        light = QApplication.instance().property("oryonLight")
        ink = "#192337" if light else TEXT
        p.drawPixmap(14, 14, 20, 20, pix(self.symbol, ink))
        p.setPen(QColor(ink))
        font = p.font()
        font.setPixelSize(14)
        p.setFont(font)
        p.drawText(42, 30, self.title)
        font.setPixelSize(17 if self.width() > 205 else 14)
        font.setBold(True)
        p.setFont(font)
        p.drawText(14, 63, self.value)
        x = max(
            24 + p.fontMetrics().horizontalAdvance(self.value), int(self.width() * 0.53)
        )
        right = self.width() - 12
        if self.history and x < right:
            line = QPainterPath()
            seq = self.history if len(self.history) > 1 else self.history * 2
            for i, v in enumerate(seq):
                pos = (x + (right - x) * i / (len(seq) - 1), 70 - 46 * v)
                if i:
                    line.lineTo(*pos)
                else:
                    line.moveTo(*pos)
            col = QColor(self.color).darker(165) if light else QColor(self.color)
            p.setPen(QPen(col, 1.7))
            p.drawPath(line)
            line.lineTo(right, 75)
            line.lineTo(x, 75)
            col.setAlpha(33)
            p.fillPath(line, col)
        p.end()


class Monitor(QWidget):
    def __init__(self):
        super().__init__()
        self.before = cpu()
        self.metrics = [
            Metric(*args)
            for args in [
                ("CPU", "cpu", "#66efe1"),
                ("Memory", "memory-stick", "#7cabff"),
                ("Disk", "hard-drive", "#b088ff"),
            ]
        ]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        for widget in self.metrics:
            layout.addWidget(widget, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sample)
        self.timer.setInterval(2000)
        self.sample()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def sample(self):
        if not self.isVisible() and self.metrics[-1].history:
            return
        now = cpu()
        if now and self.before and now[0] > self.before[0]:
            load = 1 - (now[1] - self.before[1]) / (now[0] - self.before[0])
            self.metrics[0].sample(f"{load:.0%}", load)
        self.before = now
        m = memory()
        if m:
            self.metrics[1].sample(f"{m[0]:.1f} / {m[1]:.0f} GiB", m[0] / m[1])
        disk = shutil.disk_usage(Path.home())
        self.metrics[2].sample(
            f"{disk.used / 2**30:.1f} / {disk.total / 2**30:.0f} GiB",
            disk.used / disk.total,
        )
