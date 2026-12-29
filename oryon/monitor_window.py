"""On-demand desktop monitor. Never starts a server or a resident sampler."""

import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QAbstractItemView,
    QLabel,
    QHBoxLayout,
    QPushButton,
    QComboBox,
)
from . import appearance, assist, host, native
from .visual import app_icon, Monitor


def sample(previous, elapsed, proc=Path("/proc")):
    # Read names, never command-line arguments or the process environment.
    result = []
    snapshot = {}
    if not proc.is_dir() or not hasattr(os, "sysconf"):
        return result, snapshot
    hz = os.sysconf("SC_CLK_TCK")
    with os.scandir(proc) as entries:
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            try:
                line = (Path(entry.path) / "stat").read_text(errors="replace")
                name, _, tail = line.rpartition(")")
                data = tail.split()
                key = (entry.name, data[19])
                ticks = int(data[11]) + int(data[12])
                snapshot[key] = ticks
                load = (
                    max(0, ticks - previous.get(key, ticks))
                    / hz
                    / max(0.01, elapsed)
                    * 100
                )
                ram = int(data[21]) * os.sysconf("SC_PAGE_SIZE") / 2**20
                if ram > 0:
                    result.append((name.partition("(")[2], entry.name, load, ram))
            except (OSError, ValueError, IndexError):
                continue
    return result, snapshot


class MonitorWindow(QWidget):
    def __init__(self, desktop):
        super().__init__(desktop, Qt.Window)
        self.desktop = desktop
        self.setObjectName("monitorWindow")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setWindowTitle("ORYON Monitor")
        self.setWindowIcon(app_icon("activity"))
        self.setAttribute(Qt.WA_DeleteOnClose)
        area = self.screen().availableGeometry()
        self.resize(min(846, area.width() - 30), min(563, area.height() - 110))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        bar = QHBoxLayout()
        title = QLabel("System Monitor")
        title.setObjectName("heading")
        bar.addWidget(title)
        bar.addStretch()
        self.order = QComboBox()
        self.order.addItems(["Memory usage", "CPU usage"])
        self.order.setAccessibleName("Sort processes by")
        bar.addWidget(self.order)
        button = QPushButton("Storage")
        button.clicked.connect(lambda: desktop.navigate("Storage"))
        bar.addWidget(button)
        layout.addLayout(bar)
        layout.addWidget(Monitor())
        self.temps = QLabel()
        self.temps.setWordWrap(True)
        layout.addWidget(self.temps)
        self.table = QTableWidget(0, 4)
        self.table.setAccessibleName("Process activity")
        self.table.setHorizontalHeaderLabels(["Process", "PID", "CPU", "Memory (RSS)"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(3, 135)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.apply_theme()
        layout.addWidget(self.table, 1)
        tip = QLabel(
            "Top 40 processes   ·   CPU per core   ·   Shared pages can appear in multiple processes."
        )
        tip.setObjectName("hint")
        layout.addWidget(tip)
        self.snap = {}
        self.last = time.monotonic()
        self.poll = QTimer(self)
        self.poll.setInterval(2000)
        self.poll.timeout.connect(self.refresh)
        self.order.currentIndexChanged.connect(self.draw)
        QShortcut("Ctrl+W", self, activated=self.close)
        self.rows = []
        self.reader = None

    def apply_theme(self):
        theme = appearance.Theme()
        bg, header, ink, line = (
            ("#ffffff", "#e4e6f0", "#1c2030", "#c2c7d6")
            if theme.light
            else ("#20212a", "#30313c", "#edf0ff", "#464958")
        )
        if theme.contrast:
            ink = line = "#000000" if theme.light else "#ffffff"
        self.setStyleSheet(
            theme.manager()
            + assist.colors(theme.light)
            + f"""
            QWidget#monitorWindow {{ background:{theme.background}; }}
            QTableWidget {{ background:{bg};color:{ink};border:1px solid {line};border-radius:10px;
              selection-background-color:{theme.accent};selection-color:white; }}
            QHeaderView::section {{background:{header};padding:7px;color:{ink};border:0;}}
        """
        )

    def showEvent(self, event):
        self.refresh()
        if self.reader is None:
            self.reader = native.watch_monitor(self, self.native_rows)
        if self.reader is None:
            self.poll.start()
        super().showEvent(event)

    def stop(self):
        self.poll.stop()
        native.stop(self.reader)
        self.reader = None

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.stop()
        self.desktop.monitor_window = None
        self.desktop.tiles["activity"].setProperty("active", False)
        self.desktop.tiles["activity"].update()
        event.accept()

    def refresh(self):
        now = time.monotonic()
        self.rows, self.snap = sample(self.snap, now - self.last)
        self.last = now
        self.native_rows(self.rows)

    def native_rows(self, rows):
        if rows is None:
            self.reader = None
            if self.isVisible():
                self.poll.start()
            return
        self.rows = rows
        self.temps.setText("     ·     ".join(host.health()[:4]))
        self.temps.setVisible(bool(self.temps.text()))
        self.draw()

    def draw(self):
        rows = sorted(
            self.rows, key=lambda x: x[3 - self.order.currentIndex()], reverse=True
        )[:40]
        self.table.setRowCount(len(rows))
        for j, (name, pid, cpu, rss) in enumerate(rows):
            for k, text in enumerate([name, pid, f"{cpu:.1f}%", f"{rss:.1f} MiB"]):
                item = self.table.item(j, k)
                if item is None:
                    self.table.setItem(j, k, QTableWidgetItem(text))
                elif item.text() != text:
                    item.setText(text)


def show_monitor(desktop):
    if not getattr(desktop, "monitor_window", None):
        desktop.monitor_window = MonitorWindow(desktop)
    w = desktop.monitor_window
    desktop.tiles["activity"].setProperty("active", True)
    desktop.tiles["activity"].update()
    w.showNormal() if w.isMinimized() else w.show()
    w.raise_()
    w.activateWindow()
