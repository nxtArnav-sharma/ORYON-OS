"""Small, on-demand desktop panels. No timers or services when closed."""

import time

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from . import events, updates
from .visual import icon, frame


def panel(owner, title, subtitle):
    dialog = QDialog(owner, Qt.Dialog | Qt.FramelessWindowHint)
    dialog.setWindowTitle(title)
    dialog.setObjectName("panelSheet")
    dialog.setAttribute(Qt.WA_TranslucentBackground)
    dialog.setStyleSheet("""
    QDialog#panelSheet { background:transparent; }
    QFrame#panelBody { background:#1b1f2b; border:1px solid #51596f; border-radius:19px; }
    QFrame#panelBody QLabel, QFrame#panelBody QCheckBox {color:#f5f6fc;}
    QFrame#panelBody QLabel#hint {color:#c8cfe0;}
    QListWidget { background:#191d29; border:0; padding:0; outline:0; }
    QListWidget::item { background:#282e3e; margin:2px 0; border-radius:9px; padding:7px 14px; }
    QListWidget::item:selected { background:#364f89; color:#fff; }
    QListWidget::item:hover { background:#394463; }
    QListWidget:focus::item:selected, QPushButton:focus, QCheckBox:focus { border:2px solid #8ae8ff; }
    """)
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    body, layout = frame("panelBody", vertical=True)
    outer.addWidget(body)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    header = QHBoxLayout()
    heading = QLabel(title)
    heading.setObjectName("heading")
    header.addWidget(heading)
    header.addStretch()
    close = QPushButton("Esc")
    close.setAccessibleName("Close " + title)
    close.setAutoDefault(False)
    close.clicked.connect(dialog.reject)
    header.addWidget(close)
    layout.addLayout(header)
    label = QLabel(subtitle)
    label.setWordWrap(True)
    label.setObjectName("hint")
    layout.addWidget(label)
    rows = QListWidget()
    rows.setAccessibleName(title)
    rows.setIconSize(QSize(25, 25))
    rows.setSpacing(2)
    rows.setVerticalScrollMode(QListWidget.ScrollPerPixel)
    layout.addWidget(rows, 1)
    dialog.resize(min(owner.width() - 32, 500), min(owner.height() - 45, 530))
    return dialog, layout, rows


def item(rows, symbol, title, detail, action):
    row = QListWidgetItem(icon(symbol, "#9cdcff"), f"{title}\n{detail}")
    row.setData(Qt.UserRole, action)
    row.setToolTip(title + " · " + detail)
    row.setSizeHint(QSize(0, max(62, rows.fontMetrics().height() * 2 + 26)))
    rows.addItem(row)


def pick(dialog, rows, activate):
    dialog.resize(
        dialog.width(),
        min(
            dialog.height(),
            201 + max(1, rows.count()) * max(70, rows.fontMetrics().height() * 2 + 34),
        ),
    )

    def choose(row):
        if row and row.data(Qt.UserRole) is not None:
            dialog.accept()

    rows.itemActivated.connect(choose)
    rows.itemClicked.connect(choose)
    rows.setCurrentRow(0)
    rows.setFocus()
    try:
        if dialog.exec() and rows.currentItem():
            activate(rows.currentItem().data(Qt.UserRole))
    finally:
        dialog.deleteLater()


def notifications(owner):
    dialog, layout, rows = panel(owner, "Notifications", time.strftime("%A, %d %B"))
    snapshot = events.read()
    if snapshot:
        for kind, subject, stamp, count in snapshot:
            title, target, symbol = events.KINDS[kind]
            if count > 1:
                title += f"  ×{count}"
            when = time.strftime("%d %b   %H:%M", time.localtime(stamp))
            detail = "   ·   ".join(x for x in (subject, target, when) if x)
            item(rows, symbol, title, detail, [target, subject])
    else:
        item(rows, "archive", "All caught up", "No recent notifications", None)
    footer = QHBoxLayout()
    quiet = QCheckBox("Quiet mode")
    quiet.setChecked(updates.flag("quiet"))
    quiet.setToolTip("Hide routine notification dots. Critical alerts stay visible.")
    quiet.setAccessibleDescription(quiet.toolTip())
    quiet.toggled.connect(lambda value: updates.flag("quiet", value))
    footer.addWidget(quiet)
    footer.addStretch()
    clear = QPushButton("Clear history")
    clear.setAutoDefault(False)
    clear.setEnabled(bool(snapshot))
    clear.clicked.connect(lambda: (events.clear(snapshot), dialog.reject()))
    footer.addWidget(clear)
    layout.addLayout(footer)
    hint = QLabel("Quiet mode keeps critical alerts visible.")
    hint.setObjectName("hint")
    layout.addWidget(hint)
    try:
        updates.atomic(updates.SETTINGS / "activity-seen", "1")
    except OSError:
        pass

    def activate(pair):
        key, subject = pair
        if key in ("Backups", "Worlds", "Console"):
            owner.server_page(subject, key)
        else:
            owner.navigate(key)

    pick(dialog, rows, activate)
    owner.clocktick()


def overview(owner):
    dialog, layout, rows = panel(
        owner, "Windows", "Switch with the arrow keys and Enter."
    )
    item(
        rows,
        "server",
        "Server Manager",
        "Minimized" if owner.window.isHidden() else owner.view,
        ["block", 0],
    )
    if owner.settings.isVisible():
        item(rows, "settings", "System Settings", owner.settings.view, ["settings", 0])
    for handle, key, title in owner.windows.items():
        item(
            rows,
            key if key in owner.tiles else "monitor",
            title or "Window",
            "Switch to window",
            ["external", handle],
        )

    def activate(pair):
        key, handle = pair
        if key == "external":
            owner.windows.activate(handle)
        elif key == "settings":
            owner.open_settings(owner.settings.view or "System")
        else:
            owner.restore_app()

    pick(dialog, rows, activate)


def dock_settings(owner, parent=None):
    dialog, layout, rows = panel(
        parent or owner,
        "Dock",
        "Choose shortcuts. All apps remain available in search.",
    )
    rows.setSelectionMode(QListWidget.SingleSelection)
    for key, title, *_ in owner.apps:
        row = QListWidgetItem(icon("server" if key == "block" else key), title)
        row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
        row.setCheckState(
            Qt.Unchecked if updates.flag("unpinned-" + key) else Qt.Checked
        )
        row.setData(Qt.UserRole, key)
        rows.addItem(row)
    magnify = QCheckBox("Magnify icons on hover")
    magnify.setChecked(not updates.flag("no-magnify"))
    magnify.setEnabled(not updates.flag("reduced-motion"))
    if not magnify.isEnabled():
        magnify.setText("Magnification off while Reduce Motion is enabled")
    layout.addWidget(magnify)
    done = QPushButton("Apply")
    done.setObjectName("primary")
    done.setAutoDefault(False)
    layout.addWidget(done)
    done.clicked.connect(dialog.accept)
    QShortcut(QKeySequence("Ctrl+Return"), dialog, activated=dialog.accept)
    rows.setCurrentRow(0)
    rows.setFocus()
    if dialog.exec():
        for i in range(rows.count()):
            row = rows.item(i)
            updates.flag(
                "unpinned-" + row.data(Qt.UserRole), row.checkState() == Qt.Unchecked
            )
        updates.flag("no-magnify", not magnify.isChecked())
        owner.apply_dock()
    dialog.deleteLater()
