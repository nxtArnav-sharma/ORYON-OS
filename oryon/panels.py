"""Small, on-demand desktop panels. No timers or services when closed."""

import time

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from . import appearance, events, updates
from .visual import app_icon, frame, icon


def panel(owner, title, subtitle):
    dialog = QDialog(owner, Qt.Dialog | Qt.FramelessWindowHint)
    dialog.setWindowTitle(title)
    dialog.setObjectName("panelSheet")
    dialog.setAttribute(Qt.WA_TranslucentBackground)
    theme = appearance.Theme()
    dialog.setStyleSheet(
        "QDialog#panelSheet { background:transparent; }" + theme.sheet()
    )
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
    rows.setProperty("symbolColor", theme.accent if theme.light else theme.bright)
    rows.setAccessibleName(title)
    rows.setIconSize(QSize(25, 25))
    rows.setSpacing(2)
    rows.setVerticalScrollMode(QListWidget.ScrollPerPixel)
    layout.addWidget(rows, 1)
    dialog.resize(min(owner.width() - 32, 500), min(owner.height() - 45, 530))
    return dialog, layout, rows


def item(rows, symbol, title, detail, action):
    row = QListWidgetItem(
        icon(symbol, rows.property("symbolColor") or "#b1b1ff"), f"{title}\n{detail}"
    )
    row.setData(Qt.AccessibleTextRole, title + ". " + detail)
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
    snapshot = events.snapshot()
    groups = events.groups(snapshot)
    filters = QHBoxLayout()
    tabs = QButtonGroup(dialog)
    for i, name in enumerate(events.FILTERS):
        chip = QPushButton(name)
        chip.setCheckable(True)
        chip.setAutoDefault(False)
        chip.setChecked(i == 0)
        chip.setAccessibleName(f"{name}, {len(groups[name])} notifications")
        chip.setStyleSheet(
            f"QPushButton {{padding:5px 8px;}} QPushButton:checked {{background:{appearance.Theme().accent};color:white;}}"
        )
        tabs.addButton(chip, i)
        filters.addWidget(chip)
    layout.insertLayout(layout.indexOf(rows), filters)
    visible = []

    def choose_group(i):
        rows.clear()
        visible[:] = [snapshot[j] for j in groups[events.FILTERS[i]]]
        for kind, subject, stamp, count in visible:
            title, target, symbol = events.KINDS[kind]
            if count > 1:
                title += f"  ×{count}"
            when = time.strftime("%d %b   %H:%M", time.localtime(stamp))
            detail = "   ·   ".join(x for x in (subject, target, when) if x)
            item(rows, symbol, title, detail, [target, subject])
        if not visible:
            item(rows, "archive", "All caught up", "No notifications here", None)
        rows.setCurrentRow(0)
        clear.setEnabled(bool(visible))
        clear.setText("Clear history" if i == 0 else "Clear visible")

    tabs.idClicked.connect(choose_group)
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
    clear.clicked.connect(lambda: (events.clear(visible), dialog.reject()))
    choose_group(0)
    footer.addWidget(clear)
    layout.addLayout(footer)
    hint = QLabel("Quiet mode keeps critical alerts visible.")
    hint.setObjectName("hint")
    layout.addWidget(hint)

    def activate(pair):
        key, subject = pair
        if key in ("Backups", "Worlds", "Console"):
            owner.server_page(subject, key)
        else:
            owner.navigate(key)

    pick(dialog, rows, activate)
    owner.clocktick()


def dock_settings(owner, parent=None):
    dialog, layout, rows = panel(
        parent or owner,
        "Dock",
        "Drag to reorder or use Alt+Up and Alt+Down. Uncheck to hide.",
    )
    rows.setSelectionMode(QListWidget.SingleSelection)
    rows.setDragDropMode(QListWidget.InternalMove)
    rows.setDefaultDropAction(Qt.MoveAction)
    labels = {key: title for key, title, *_ in owner.apps}
    for key in owner.dock_order:
        title = labels[key]
        row = QListWidgetItem(app_icon(key), title)
        row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
        row.setCheckState(
            Qt.Unchecked if updates.flag("unpinned-" + key) else Qt.Checked
        )
        row.setData(Qt.UserRole, key)
        rows.addItem(row)

    def move(step):
        old = rows.currentRow()
        if 0 <= old + step < rows.count() and old >= 0:
            rows.insertItem(old + step, rows.takeItem(old))
            rows.setCurrentRow(old + step)
            rows.setFocus()

    def reset():
        for i, key in enumerate(owner.default_order):
            idx = next(
                j for j in range(rows.count()) if rows.item(j).data(Qt.UserRole) == key
            )
            rows.insertItem(i, rows.takeItem(idx))
            rows.item(i).setCheckState(Qt.Checked)
        rows.setCurrentRow(0)

    tools = QHBoxLayout()
    for text, action in (
        ("Move left", lambda: move(-1)),
        ("Move right", lambda: move(1)),
        ("Reset order", reset),
    ):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        tools.addWidget(button)
    layout.addLayout(tools)
    QShortcut(QKeySequence("Alt+Up"), dialog, activated=lambda: move(-1))
    QShortcut(QKeySequence("Alt+Down"), dialog, activated=lambda: move(1))
    compact = QCheckBox("Compact icons")
    compact.setChecked(updates.flag("compact-dock"))
    layout.addWidget(compact)
    magnify = QCheckBox("Magnify icons on hover")
    magnify.setChecked(not updates.flag("no-magnify"))
    magnify.setEnabled(not updates.flag("reduced-motion"))
    if not magnify.isEnabled():
        magnify.setText("Magnification off while Reduce Motion is enabled")
    layout.addWidget(magnify)
    auto = QCheckBox("Automatically hide Dock  ·  Ctrl+Shift+Space to reveal")
    auto.setChecked(updates.flag("dock-autohide"))
    layout.addWidget(auto)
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
        updates.atomic(
            updates.SETTINGS / "dock-order",
            " ".join(rows.item(i).data(Qt.UserRole) for i in range(rows.count())),
        )
        updates.flag("compact-dock", compact.isChecked())
        updates.flag("no-magnify", not magnify.isChecked())
        updates.flag("dock-autohide", auto.isChecked())
        owner.apply_dock()
    dialog.deleteLater()
