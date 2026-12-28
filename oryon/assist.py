"""Optional local input accommodations. No keyboard grabs or global input access."""

from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QWidget

from . import appearance, updates

MODIFIERS = {
    Qt.Key_Control: Qt.ControlModifier,
    Qt.Key_Shift: Qt.ShiftModifier,
    Qt.Key_Alt: Qt.AltModifier,
}
PALETTES = {
    "Default": None,
    "Blue / amber": (("#90d7ff", "#ffc77e"), ("#004f94", "#914300")),
    "Mint / rose": (("#7ff4d5", "#ffadcb"), ("#006147", "#98104b")),
    "Monochrome": (("#ffffff", "#ffffff"), ("#111111", "#111111")),
}


def colors(light):
    """Apply status colors through existing style refreshes. No screen capture."""
    palette = PALETTES.get(appearance.preference("status-palette", "Default"))
    if palette is None:
        return ""
    ok, error = palette[int(light)]
    return (
        f"QLabel#ok {{color:{ok};font-weight:600;}}"
        f"QLabel#error {{color:{error};font-weight:700;border-bottom:2px solid {error};}}"
    )


def sensitive(widget):
    return (
        isinstance(widget, QLineEdit) and widget.echoMode() != QLineEdit.Normal
    ) or bool(widget.inputMethodHints() & (Qt.ImhHiddenText | Qt.ImhSensitiveData))


class KeyAssist(QObject):
    """One-shot modifiers and hold-to-accept for unmodified keys inside ORYON."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.replaying = False
        self.hold = QTimer(self)
        self.hold.setSingleShot(True)
        self.hold.setInterval(350)
        self.hold.timeout.connect(self.deliver)
        self.expire = QTimer(self)
        self.expire.setSingleShot(True)
        self.expire.setInterval(5000)
        self.expire.timeout.connect(self.reset)
        self.configure()

    def reset(self):
        self.hold.stop()
        self.expire.stop()
        self.pending = None
        self.tapped = None
        self.latch = Qt.NoModifier

    def configure(self):
        self.reset()
        self.app.removeEventFilter(self)
        self.sticky = updates.flag("sticky-keys")
        self.slow = updates.flag("slow-keys")
        if self.sticky or self.slow:
            self.app.installEventFilter(self)

    def deliver(self):
        pending, self.pending = self.pending, None
        if not pending:
            return
        target, key, mods, text = pending
        if (
            target is not self.app.focusWidget()
            or sensitive(target)
            or not target.isEnabled()
        ):
            return
        self.replaying = True
        try:
            self.app.sendEvent(target, QKeyEvent(QEvent.KeyPress, key, mods, text))
        finally:
            self.replaying = False

    def eventFilter(self, widget, event):
        if self.replaying:
            return False
        kind = event.type()
        if kind in (QEvent.WindowDeactivate, QEvent.FocusOut, QEvent.MouseButtonPress):
            if isinstance(widget, QWidget):
                self.reset()
            return False
        if kind == QEvent.Shortcut:
            self.reset()
            return False
        if (
            kind not in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride)
            or not isinstance(widget, QWidget)
            or widget is not self.app.focusWidget()
        ):
            return False
        if sensitive(widget):
            self.reset()
            return False
        key = event.key()
        if key in (Qt.Key_Escape, Qt.Key_Meta, Qt.Key_AltGr, Qt.Key_unknown):
            self.reset()
            return False
        if key in MODIFIERS:
            if self.sticky and not event.isAutoRepeat():
                if kind == QEvent.KeyPress:
                    self.tapped = key
                elif kind == QEvent.KeyRelease and self.tapped == key:
                    self.tapped = None
                    self.latch ^= MODIFIERS[key]
                    self.expire.start()
            return False
        if kind == QEvent.KeyRelease:
            if self.pending and self.pending[1] == key:
                if not event.isAutoRepeat():
                    self.pending = None
                    self.hold.stop()
                return True
            return False

        mods = event.modifiers()
        # Let held shortcut combinations, input-method chords and system keys pass.
        delay = self.slow and not mods and not self.latch and key < Qt.Key_F1
        if kind == QEvent.ShortcutOverride:
            if delay or self.latch:
                event.accept()
                return True
            return False
        self.tapped = None
        if event.isAutoRepeat():
            return bool(self.pending or self.latch)
        if not self.latch and not delay:
            return False
        mods |= self.latch
        self.reset()
        text = event.text()
        if mods & Qt.ShiftModifier:
            if key == Qt.Key_Tab:
                key = Qt.Key_Backtab
            if len(text) == 1 and text.isalpha():
                text = text.upper()
        self.pending = (widget, key, mods, text)
        if delay:
            self.hold.start()
        else:
            self.deliver()
        return True


def start(desktop):
    """Install a single application-level filter only if a key aid is enabled."""
    app = QApplication.instance()
    if not hasattr(app, "_oryon_keys"):
        app._oryon_keys = KeyAssist(app)
    else:
        app._oryon_keys.configure()
    return app._oryon_keys


def controls(settings, card):
    from .control_center import Toggle

    section = card(
        "Typing in ORYON",
        "Sticky Keys lets you tap Ctrl, Shift or Alt before the next key. Tap again to cancel. Slow Keys accepts a plain key after 350 ms. Password fields and external apps are unchanged.",
    )

    def save(key, on):
        updates.flag(key, on)
        start(settings)

    for title, key in (("Sticky Keys", "sticky-keys"), ("Slow Keys", "slow-keys")):
        toggle = Toggle(title)
        toggle.setChecked(updates.flag(key))
        toggle.toggled.connect(lambda on, k=key: save(k, on))
        section.addWidget(toggle)
    choice = QComboBox()
    choice.setAccessibleName("Status color palette")
    choice.addItems(list(PALETTES))
    choice.setCurrentText(appearance.preference("status-palette", "Default"))

    def apply(value):
        updates.atomic(updates.SETTINGS / "status-palette", value)
        settings.apply_text()

    choice.currentTextChanged.connect(apply)
    card(
        "Status colors",
        "Choose a pair for success and error labels in ORYON. Custom palettes also underline errors.",
    ).addWidget(choice)
