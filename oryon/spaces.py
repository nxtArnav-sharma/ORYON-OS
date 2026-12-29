"""Workspace overview and Dock behavior. Window pictures live only for one overview."""

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QSize
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QPushButton,
    QListWidgetItem,
    QListView,
)
from PySide6.QtGui import QIcon, QShortcut
from . import panels, updates
from .visual import app_icon
from .gestures import workspace


class Dock(QObject):
    def __init__(self, d):
        super().__init__(d)
        self.owner = d
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)
        self.edge = QPushButton("━", d)
        self.edge.setAccessibleName("Show Dock")
        self.edge.setToolTip("Show Dock  ·  Ctrl+Shift+Space")
        self.edge.setStyleSheet(
            "QPushButton {background:#222a40;color:#c9e8ff;border-radius:5px;padding:0;} QPushButton:focus {border:2px solid white;}"
        )
        self.edge.setFixedSize(88, 14)
        self.edge.clicked.connect(self.reveal)
        self.edge.installEventFilter(self)
        d.dock.installEventFilter(self)
        d.installEventFilter(self)
        QShortcut("Ctrl+Shift+Space", d, activated=self.reveal)
        self.refresh()

    def refresh(self):
        d = self.owner
        self.edge.move((d.width() - 88) // 2, d.height() - 15)
        self.auto = updates.flag("dock-autohide")
        self.edge.hide()
        self.timer.stop()
        if self.auto and not d.dock.isHidden():
            self.timer.start(1700)

    def hide(self):
        d = self.owner
        if not self.auto or (d.full and not d.window.isHidden()):
            return
        if d.dock.underMouse() or d.dock.isAncestorOf(QApplication.focusWidget()):
            self.timer.start(900)
            return
        d.dock.hide()
        self.edge.show()
        self.edge.raise_()
        d.update()

    def reveal(self):
        d = self.owner
        if d.full and not d.window.isHidden():
            return
        items = [t for t in d.tiles.values() if not t.isHidden()]
        if not items:
            return
        self.edge.hide()
        d.dock.show()
        d.dock.raise_()
        if self.sender() != self.edge or self.edge.hasFocus():
            items[0].setFocus()
        if self.auto:
            self.timer.start(1800)
        d.update()

    def eventFilter(self, obj, event):
        d = self.owner
        if obj is d and event.type() == QEvent.Resize:
            self.refresh()
        if obj is d.dock:
            if event.type() == QEvent.Show:
                self.edge.hide()
            if event.type() in (QEvent.Show, QEvent.Leave) and self.auto:
                self.timer.start(1250)
            elif event.type() == QEvent.Enter:
                self.timer.stop()
        if obj is self.edge and event.type() == QEvent.Enter:
            self.reveal()
        return False


def overview(d):
    dialog, layout, rows = panels.panel(
        d,
        "Mission Control",
        "Switch with Super + Ctrl + arrows. Add Shift to move the active window.",
    )
    rows.setAccessibleName("Open windows")
    bar = QHBoxLayout()
    for i in range(1, 5):
        b = QPushButton("Desktop " + str(i))
        b.setAutoDefault(False)
        b.clicked.connect(
            lambda _, key=str(i): (
                dialog.reject(),
                QTimer.singleShot(60, lambda: workspace(d, key)),
            )
        )
        bar.addWidget(b)
    layout.insertLayout(2, bar)
    width = min(d.width() - 32, 864)
    dialog.resize(width, min(d.height() - 35, 532))
    rows.setViewMode(QListView.IconMode)
    rows.setMovement(QListView.Static)
    rows.setResizeMode(QListView.Adjust)
    rows.setWrapping(True)
    cols = 3 if width >= 790 else 2
    card = (width - 72) // cols
    tile_width = card - 36
    tile_height = min(116, int(tile_width * 0.56))
    rows.setIconSize(QSize(tile_width, tile_height))
    rows.setGridSize(QSize(card, tile_height + 54))
    rows.setSpacing(4)
    rows.setStyleSheet("QListWidget::item {padding:6px; margin:3px;}")

    def add(title, symbol, key, win=None):
        art = app_icon(symbol)
        if win and win.isVisible() and not win.isMinimized():
            picture = win.grab().scaled(
                tile_width, tile_height, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            if not picture.isNull():
                art = QIcon(picture)
        row = QListWidgetItem(
            art, rows.fontMetrics().elidedText(title, Qt.ElideRight, tile_width)
        )
        row.setData(Qt.UserRole, key)
        row.setData(Qt.AccessibleTextRole, title)
        row.setToolTip(title)
        rows.addItem(row)

    add("Server Manager", "server", ["manager", 0], d.window)
    settings = getattr(d, "_settings", None)
    if settings and (settings.isVisible() or getattr(settings, "parked", False)):
        add("System Settings", "settings", ["settings", 0], settings)
    monitor = getattr(d, "monitor_window", None)
    if monitor and monitor.isVisible():
        add("Monitor", "activity", ["monitor", 0], monitor)
    f = getattr(d, "files_window", None)
    if f and f.isVisible():
        add("Files", "folder", ["files", 0], f)
    for handle, key, title in d.windows.items():
        add(title or key, key if key in d.tiles else "monitor", ["external", handle])
    rows.setCurrentRow(0)
    rows.setFocus()
    rows.itemActivated.connect(lambda _: dialog.accept())
    rows.itemClicked.connect(lambda _: dialog.accept())
    try:
        if dialog.exec() and rows.currentItem():
            key, handle = rows.currentItem().data(Qt.UserRole)
            if key == "manager":
                d.restore_app()
            elif key == "external":
                d.windows.activate(handle)
            elif key == "settings":
                d.open_settings(settings.view or "System")
            elif key == "monitor":
                d.open_monitor()
            else:
                d.files()
    finally:
        dialog.deleteLater()
