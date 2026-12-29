"""Per-user desktop style, read only on startup and explicit changes."""

import getpass

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QButtonGroup, QLineEdit, QMessageBox, QPushButton

from . import updates

# Selected backgrounds use white text. Brighter tones are used against dark UI.
ACCENTS = {
    "Iris": ("#5751cd", "#b1b1ff"),
    "Blue": ("#205fbc", "#88caff"),
    "Mint": ("#006c58", "#6df0c5"),
    "Violet": ("#7040c4", "#c7abff"),
    "Rose": ("#b02660", "#ff9dc6"),
    "Amber": ("#9a4900", "#ffbc76"),
    "Graphite": ("#49586f", "#bccde3"),
}


def preference(key, default):
    try:
        text = (updates.SETTINGS / key).read_text(encoding="utf8").strip()
    except (OSError, UnicodeError):
        return default
    return text if text.isprintable() and text else default


def display_name():
    return preference("display-name", getpass.getuser().capitalize())[:24]


def badge(color, text=""):
    pm = QPixmap(80, 80)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawEllipse(2, 2, 76, 76)
    if text:
        font = p.font()
        font.setPixelSize(34)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#ffffff"))
        p.drawText(pm.rect(), Qt.AlignCenter, text[0].upper()[:1])
    p.end()
    return QIcon(pm)


class Theme:
    def __init__(self):
        name = preference("accent", "Iris")
        self.name = name if name in ACCENTS else "Blue"
        self.accent, self.bright = ACCENTS[self.name]
        self.light = updates.flag("light-settings")
        if updates.flag("auto-theme"):
            from datetime import datetime

            self.light = 7 <= datetime.now().hour < 19
        self.contrast = updates.flag("high-contrast")
        self.large = updates.flag("large-text")
        self.background = "#f6f6fb" if self.light else "#20212a"
        self.border = "#acb4c2" if self.light else "#515664"
        if self.contrast:
            self.background = "#ffffff" if self.light else "#090b11"
            self.border = "#000000" if self.light else "#ffffff"

    def global_style(self, base):
        if self.large:
            for size in (14, 13, 12):
                base = base.replace(f"font:{size}px", f"font:{size + 2}px")
                base = base.replace(f"font-size:{size}px", f"font-size:{size + 2}px")
        base = base.replace("#495dc1", self.accent).replace("#465fc1", self.accent)
        base = base.replace("#44549b", self.accent).replace("#46549b", self.accent)
        base = base.replace("#6dedf9", self.bright).replace("#9caeff", self.bright)
        base = base.replace("#5751cd", self.accent)
        base = base.replace("#5048bc", QColor(self.accent).darker(111).name())
        base = base.replace("#443aa7", QColor(self.accent).darker(124).name())
        base += """
        QPushButton#nav:focus,QPushButton#toplink:focus,QPushButton#primary:focus { border:2px solid #ffffff; }
        QListWidget:focus,QSlider::handle:horizontal:focus {border:2px solid #88caff;}
        """
        if self.contrast:
            base += """
            QWidget,QLabel#muted,QLabel#hint,QLabel#group,QPlainTextEdit {color:#ffffff;}
            QFrame#window,QFrame#card,QFrame#panel,QFrame#sidebar,QMenu,QDialog {background:#090b11;border:1px solid #ffffff;}
            QPushButton,QComboBox,QLineEdit,QSpinBox,QPlainTextEdit,QListWidget {border:1px solid #ffffff;}
            QPushButton:focus,QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QPlainTextEdit:focus,QListWidget:focus {border:2px solid #ffde69;}
            QScrollBar::handle:vertical {background:#ffffff;}
            """
        return base

    def sheet(self):
        """Opaque popovers follow the same theme as Settings and Files."""
        self_bg, card, edge, text, hint, hover, focus = (
            (
                self.background,
                "#ffffff",
                "#d0d1de",
                "#1e2030",
                "#505469",
                "#e7e8f3",
                self.accent,
            )
            if self.light
            else (
                self.background,
                "#2b2c36",
                "#474856",
                "#f6f7fc",
                "#c0c2d2",
                "#393b47",
                self.bright,
            )
        )
        if self.contrast:
            edge = text = hint = "#000000" if self.light else "#ffffff"
            focus = "#00208d" if self.light else "#ffde69"
        return f"""
            QFrame#panelBody, QFrame#quickPanel {{
                background:{self_bg};border:1px solid {edge};border-radius:18px;
            }}
            QFrame#quickCard {{background:{card};border:1px solid {edge};border-radius:13px;}}
            QLabel, QCheckBox, QListWidget {{color:{text};}}
            QLabel#status,QLabel#hint {{color:{hint};}}
            QListWidget {{background:{self_bg};border:0;padding:0;outline:0;}}
            QListWidget::item {{background:{card};border:2px solid transparent;
                margin:2px 0;border-radius:10px;padding:7px 12px;}}
            QListWidget::item:hover {{background:{hover};}}
            QListWidget::item:selected {{background:{self.accent};color:white;}}
            QListWidget::item:selected:focus {{border:2px solid white;}}
            QPushButton {{background:{hover};color:{text};border:2px solid transparent;}}
            QPushButton:hover,QPushButton#primary {{color:white;background:{self.accent};}}
            QPushButton:focus,QCheckBox:focus,QListWidget:focus {{border:2px solid {focus};}}
        """

    def manager(self):
        if not self.light:
            return ""
        color = "#000000" if self.contrast else "#171c2c"
        line = "#000000" if self.contrast else "#c3ccdc"
        muted = "#111827" if self.contrast else "#43526b"
        return f"""
        QStackedWidget {{background:{self.background};border-bottom-right-radius:14px;}}
        QLabel, QCheckBox, QFrame#card {{color:{color};}}
        QLabel#hint,QLabel#group,QLabel#muted {{color:{muted};}}
        QLabel#ok {{color:#086347;}}
        QLabel#error {{color:#971c31;}}
        QFrame#card,QFrame#panel {{background:#fff; border:1px solid {line};}}
        QPushButton,QComboBox,QLineEdit,QSpinBox,QListWidget {{background:#fff;color:{color};border:1px solid {line};}}
        QPushButton:hover {{background:#dae4f5;}}
        QPushButton#primary,QPushButton:checked,QListWidget::item:selected {{color:#fff;background:{self.accent};}}
        QPushButton:disabled,QPushButton#primary:disabled {{background:#e2e6ef;color:#555f74;}}
        QPushButton:focus,QLineEdit:focus,QComboBox:focus,QSpinBox:focus {{border:2px solid {self.accent};}}
        QPlainTextEdit {{color:#dee8ff;background:#121929;}}
        """

    def panel(self, base):
        base = base.replace("#242832", "#191a22").replace("#252933", "#2b2c36")
        base = base.replace("#171b23", "#282934").replace("#363b49", "#393b47")
        base = base.replace("#2568cc", self.accent).replace("#307ce4", self.accent)
        base = base.replace("#4689f2", self.accent if self.light else self.bright)
        focus = self.accent if self.light else self.bright
        if self.light:
            base += """
            QWidget {color:#1b2230;}
            QFrame#settingsRail {background:#e3e7ef;border-right:1px solid #c8ced9;}
            QFrame#card {background:#ffffff;border:1px solid #d1d6e1;}
            QLabel#hint,QLabel#muted {color:#485568;}
            QPushButton,QLineEdit,QLineEdit#filter,QComboBox {background:#ffffff;border:1px solid #b9c1ce;}
            QPushButton:hover,QPushButton#setting:hover {background:#d3ddec;}
            QPushButton:disabled,QPushButton#primary:disabled {background:#e7eaf0;color:#586276;}
            QSlider::groove:horizontal {background:#cdd4df;}
            QSlider::handle:horizontal {border:1px solid #70778a;}
            QComboBox QAbstractItemView,QToolTip {background:#ffffff;color:#1b2230;selection-color:white;}
            """
        if self.contrast:
            foreground = "#000000" if self.light else "#ffffff"
            base += f"""
            QWidget,QLabel#hint,QLabel#muted {{color:{foreground};}}
            QFrame#card,QFrame#settingsRail {{background:{self.background};border:1px solid {foreground};}}
            QPushButton,QLineEdit,QLineEdit#filter,QComboBox {{border:1px solid {foreground};}}
            QScrollBar::handle:vertical {{background:{foreground};}}
            """
        return (
            base
            + f"""
        QPushButton#setting:checked,QPushButton#primary,QPushButton#choice:checked {{background:{self.accent};color:white;}}
        QPushButton#choice:checked:hover,QPushButton#primary:hover,QPushButton#setting:checked:hover {{background:{QColor(self.accent).darker(114).name()};}}
        QPushButton#setting:focus,QPushButton:focus,QLineEdit#filter:focus,QLineEdit:focus,QComboBox:focus,QSlider::handle:horizontal:focus {{border:2px solid {focus};}}
        QPushButton#choice:checked:focus,QPushButton#primary:focus,QPushButton#setting:checked:focus {{border:2px solid white;}}
        """
        )


def choices(panel, names, current, change, colors=False):
    from .desktop import row

    group = QButtonGroup(panel)
    buttons = []
    for name in names:
        b = QPushButton("" if colors else name)
        b.setCheckable(True)
        b.setObjectName("choice")
        b.setAccessibleName(name)
        b.setToolTip(name)
        if colors:
            b.setIcon(badge(ACCENTS[name][1]))
            b.setIconSize(QSize(23, 23))
            b.setFixedSize(43, 38)
        group.addButton(b)
        b.setChecked(current == name)
        b.clicked.connect(lambda checked=False, key=name: change(key))
        buttons.append(b)
    return row(*buttons, None)


def appearance_page(window, card, go):
    from .desktop import btn, label, row

    theme = window.theme
    mode = card(
        "Appearance",
        "Use light or dark windows, or switch at 7 am and 7 pm. The Dock and menu bar stay dark.",
    )

    def choose_mode(name):
        updates.flag("auto-theme", name == "Auto")
        updates.flag("light-settings", name == "Light")
        window.apply_text()

    mode.addLayout(
        choices(
            mode.parentWidget(),
            ["Light", "Dark", "Auto"],
            "Auto"
            if updates.flag("auto-theme")
            else "Light"
            if theme.light
            else "Dark",
            choose_mode,
        )
    )
    accent = card("Accent color")
    caption = label(theme.name, "hint")

    def choose_color(name):
        updates.atomic(updates.SETTINGS / "accent", name)
        window.apply_text()
        caption.setText(name)

    accent.addLayout(
        choices(accent.parentWidget(), ACCENTS, theme.name, choose_color, True)
    )
    accent.addWidget(caption)
    if window.desktop:
        card(
            "Dock",
            "Manage shortcuts and magnification in the desktop Dock.",
            btn("Customize Dock…", lambda: window.desktop.customize_dock(window)),
        )
        from . import laptop

        wallpaper = card("Wallpaper")
        laptop.gallery(window.desktop, wallpaper)
        wallpaper.addLayout(
            row(
                btn("Choose image…", window.desktop.wallpaper),
                btn("Restore Afterglow", lambda: window.desktop.wallpaper(True)),
            )
        )
    else:
        card(
            "Wallpaper",
            "Open Appearance from the ORYON desktop to change its wallpaper.",
        )
    card(
        "Text and contrast",
        "Adjust readability, motion and keyboard access.",
        go("Accessibility", "Accessibility"),
    )


def profile(window, card):
    from .desktop import btn, label, row

    name = display_name()
    portrait = label("")
    portrait.setPixmap(badge(window.theme.accent, name).pixmap(44, 44))
    entry = QLineEdit(name)
    entry.setAccessibleName("Desktop display name")
    entry.setMaxLength(24)
    entry.setPlaceholderText("Display name")

    def save():
        nonlocal name
        value = entry.text().strip()
        if not value or not value.isprintable():
            QMessageBox.warning(
                window, "Display name", "Enter a name without control characters."
            )
            return
        try:
            updates.atomic(updates.SETTINGS / "display-name", value)
        except (OSError, UnicodeError) as exc:
            QMessageBox.warning(window, "Display name", str(exc))
            return
        name = value
        entry.setText(value)
        button.setEnabled(False)
        window.apply_profile()
        portrait.setPixmap(badge(window.theme.accent, value).pixmap(44, 44))

    button = btn("Save", save)
    button.setAccessibleName("Save display name")
    button.setEnabled(False)
    entry.textChanged.connect(
        lambda text: button.setEnabled(bool(text.strip()) and text.strip() != name)
    )
    entry.returnPressed.connect(button.click)
    card(
        "Local profile", f"Login name   {getpass.getuser()}    ·    Display name only"
    ).addLayout(row(portrait, entry, button))
