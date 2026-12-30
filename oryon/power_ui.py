"""Accessible power controls shared by System Settings and the desktop."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QVBoxLayout

from . import power, system, updates
from .visual import AQUA, frame


def glyph(action):
    pm = QPixmap(128, 128)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(
        QPen(
            QColor(AQUA if action == "reboot" else "#ffaba8"),
            10,
            Qt.SolidLine,
            Qt.RoundCap,
        )
    )
    if action == "reboot":
        p.drawArc(21, 21, 86, 86, 194 * 16, 315 * 16)
        p.drawLine(27, 42, 27, 13)
        p.drawLine(27, 42, 56, 42)
    else:
        p.drawArc(21, 24, 86, 86, 126 * 16, 288 * 16)
        p.drawLine(64, 14, 64, 62)
    p.end()
    return QIcon(pm)


def actions():
    for op, title in power.ACTIONS.items():
        yield op, title + "…", glyph(op)


def confirm(parent, action, active):
    from .desktop import row

    title = power.ACTIONS[action]
    dialog = QDialog(parent, Qt.Dialog | Qt.FramelessWindowHint)
    dialog.setWindowTitle(title + " ORYON OS")
    dialog.setAttribute(Qt.WA_TranslucentBackground)
    dialog.setStyleSheet("""
        QFrame#sheet {background:#20232e; border:1px solid #656c82; border-radius:19px;}
        QPushButton:focus, QPushButton#primary:focus {border:2px solid white; padding:7px 12px;}
    """)
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    panel, box = frame("sheet", vertical=True, pad=24, gap=12)
    outer.addWidget(panel)
    symbol = glyph(action)
    dialog.setWindowIcon(symbol)
    badge = QLabel()
    badge.setPixmap(symbol.pixmap(56, 56))
    box.addWidget(badge, alignment=Qt.AlignHCenter)
    heading = QLabel(title + " ORYON OS?")
    heading.setObjectName("section")
    box.addWidget(heading, alignment=Qt.AlignHCenter)
    detail = "Save your work. Open apps will close."
    if system.live() and not system.persistent():
        detail += " Changes in this live session will be lost."
    if active:
        names = ", ".join(active[:4])
        if len(active) > 4:
            names += f" and {len(active) - 4} more"
        detail += f"\n\nPlayers will disconnect. ORYON will save and stop these servers first.\n{names}"
        if updates.flag("shutdown-backup"):
            detail += "\nA verified backup will be kept for each. A backup failure cancels this request."
    detail += "\n\nIf Terminal asks for your login password, press Ctrl+C to cancel."
    body = QLabel(detail)
    body.setTextFormat(Qt.PlainText)
    body.setObjectName("hint")
    body.setWordWrap(True)
    body.setFixedWidth(352)
    body.setAlignment(Qt.AlignCenter)
    box.addWidget(body)
    box.addSpacing(6)
    cancel = QPushButton("Cancel")
    cancel.setAccessibleDescription("Keep this session and its servers running.")
    proceed = QPushButton(title)
    proceed.setObjectName("primary")
    proceed.setAutoDefault(False)
    proceed.setAccessibleDescription(detail)
    cancel.clicked.connect(dialog.reject)
    proceed.clicked.connect(dialog.accept)
    cancel.setDefault(True)
    cancel.setFocus()
    box.addLayout(row(cancel, proceed))
    dialog.setAccessibleDescription(detail)
    result = dialog.exec()
    dialog.deleteLater()
    return result == QDialog.Accepted


def ask(parent, action, busy):
    def available():
        if busy():
            QMessageBox.warning(parent, "Please wait", "An operation is still running.")
            return False
        return True

    def review(active):
        if available() and confirm(parent, action, active) and available():
            parent.work(lambda: power.request(action, active))

    def preflight():
        # Catch blockers before asking for a password. Execution checks again
        # under the server locks, even if nothing was running during review.
        power.check_session()
        return power.running()

    if available():
        parent.work(preflight, review)
