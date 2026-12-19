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
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

AQUA = "#71f4ff"
TEXT = "#f4f6ff"
MUTED = "#b1b9ce"
STYLE = """
QWidget { color:#f3f5ff; font:14px 'Inter','Segoe UI','Arial'; background:transparent;}
QWidget#glassfree,QDialog,QMessageBox,QMenu,QAbstractItemView,QComboBox QAbstractItemView {background:#191d27;}
QFrame#window {background:#171b24;border:1px solid #495265;border-radius:14px;}
QFrame#bar {background:#202530;border-top-left-radius:14px;border-top-right-radius:14px;border-bottom:1px solid #3b4150;}
QFrame#dock {background:#171c29;border:1px solid #515775;border-radius:18px;}
QFrame#top {background:#101420;}
QFrame#sidebar {background:#141822;border-right:1px solid #303745;border-bottom-left-radius:14px;}
QFrame#card {background:#1d222e;border:1px solid #3a4353;border-radius:10px;}
QFrame#panel {background:#212838;border:1px solid #46516b;border-radius:12px;}
QLabel#heading {font-size:26px;font-weight:700;}
QLabel#section {font-size:19px;font-weight:650;}
QLabel#brand {font-size:23px;font-weight:750;letter-spacing:1px;}
QLabel#hint {color:#b1b9ce;font-size:13px;}
QLabel#value {font-size:18px;font-weight:650;}
QLabel#muted {font-size:12px;color:#a1acc5;}
QLabel#ok {color:#60efaf;font-weight:600;}
QLabel#error {color:#ff8e96;}
QPushButton,QComboBox,QLineEdit,QSpinBox,QListWidget,QPlainTextEdit {
background:#232939;border:1px solid #414b61;border-radius:7px;padding:8px 11px;selection-background-color:#46549b;}
QPushButton {font-weight:500;}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QPlainTextEdit:focus {border:1px solid #72d6f1;}
QPushButton:hover,QMenu::item:selected {background:#323c55;}
QPushButton:pressed {background:#445177;}
QPushButton#primary {background:#74f2fb;color:#07151e;border:1px solid #7cf8ff;font-weight:650;padding:8px 16px;}
QPushButton#primary:hover {background:#acfaff;}
QPushButton#primary:pressed {background:#39bfd0;}
QPushButton#nav,QPushButton#toplink {text-align:left;padding:10px 11px;background:transparent;border:0;}
QPushButton#toplink {padding:3px 6px;font-size:13px;}
QPushButton#nav:hover,QPushButton#toplink:hover {background:#2b3449;}
QPushButton#nav:checked,QPushButton:checked {background:#44549b;color:#ffffff;}
QPushButton:disabled {color:#8891ac;}
QPushButton#primary:disabled {background:#263445;color:#78869c;border-color:#37465c;}
QPlainTextEdit {font:13px 'DejaVu Sans Mono','Consolas';background:#0e121b;color:#cae6ef;}
QListWidget::item,QMenu::item {padding:8px 14px;}
QListWidget::item:selected {background:#44549b;}
QScrollArea,QScrollArea>QWidget>QWidget {border:0;background:transparent;}
QScrollBar:vertical {width:7px; background:transparent;}
QScrollBar::handle:vertical {background:#485269;border-radius:3px;min-height:24px;}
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
            pm.loadFromData(
                files("oryon").joinpath("assets", name + ".png").read_bytes()
            )
            p = QPainter(pm)
            p.setCompositionMode(QPainter.CompositionMode_SourceIn)
            p.fillRect(pm.rect(), QColor(color))
            p.end()
    return pm


def icon(name, color=TEXT):
    return QIcon(pix(name, color))


def frame(name="card", vertical=False, pad=14, gap=10):
    w = QFrame()
    w.setObjectName(name)
    box = (QVBoxLayout if vertical else QHBoxLayout)(w)
    box.setContentsMargins(pad, pad, pad, pad)
    box.setSpacing(gap)
    return w, box


def shadow(w):
    effect = QGraphicsDropShadowEffect(w)
    effect.setOffset(0, 6)
    effect.setBlurRadius(22)
    effect.setColor(QColor(0, 0, 0, 108))
    w.setGraphicsEffect(effect)


class Logo(QWidget):
    def __init__(self, s=42):
        super().__init__()
        self.setFixedSize(s, s)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width() / 44, self.height() / 44)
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
        p.end()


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


class DockIcon(QPushButton):
    def __init__(self, art, title, start, finish, fn):
        super().__init__()
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.art, self.start, self.finish = art, start, finish
        self.setFixedSize(56, 58)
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
        s = 46 + 6 * self.shift - 3 * self.isDown()
        p.translate((56 - s) / 2, (56 - s) / 2 - 2 * self.shift)
        p.scale(s / 48, s / 48)
        grad = QLinearGradient(0, 0, 4, 48)
        grad.setColorAt(0, QColor(self.start))
        grad.setColorAt(1, QColor(self.finish))
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor(255, 255, 255, 54), 1))
        p.drawRoundedRect(QRectF(1, 1, 46, 46), 11, 11)
        if self.art == "block":
            import random

            r = random.Random(142)
            for y in range(8):
                for x in range(8):
                    color = r.choice(
                        ["#7ec84a", "#50aa2c", "#699f2c", "#98d73b"]
                        if y < 3 or y == 3 and x % 3 == 1
                        else ["#905d3e", "#75452d", "#ae7951", "#613e32"]
                    )
                    p.fillRect(4 + 5 * x, 4 + 5 * y, 5, 5, QColor(color))
        else:
            p.drawPixmap(
                9,
                9,
                30,
                30,
                pix(self.art, "#74ffec" if self.art == "activity" else "#ffffff", 32),
            )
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
        self.value = "—"

    def sample(self, value, ratio):
        self.value = value
        self.history = (self.history + [max(0, min(1, ratio))])[-28:]
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.drawPixmap(14, 14, 20, 20, pix(self.symbol))
        p.setPen(QColor(TEXT))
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
            p.setPen(QPen(QColor(self.color), 1.7))
            p.drawPath(line)
            line.lineTo(right, 75)
            line.lineTo(x, 75)
            col = QColor(self.color)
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
        self.timer.start(2000)
        self.sample()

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
