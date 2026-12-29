"""Laptop settings. Optional hardware tools run only when explicitly enabled."""

import os
import re
import shutil
from importlib.resources import files
from pathlib import Path
from PySide6.QtCore import QSize, QProcess, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QMessageBox, QPushButton
from . import appearance, system, updates


def tools(w, box, label, *names):
    from .desktop import btn

    if Path(system.APT).exists():
        box.addWidget(
            btn(
                label + "…",
                lambda: w.admin(
                    label,
                    [
                        system.APT,
                        "install",
                        "--no-remove",
                        "--no-install-recommends",
                        *names,
                    ],
                ),
            )
        )


def storage(w, card):
    if not shutil.which("udisksctl") or not Path("/usr/libexec/gvfsd-trash").exists():
        tools(
            w,
            card(
                "Removable drives and Trash",
                "Add USB controls and Trash recovery to Files.",
            ),
            "Install file services",
            "udisks2",
            "gvfs",
            "libglib2.0-bin",
        )


def connections(w, card):
    from .desktop import btn, combo, row

    if shutil.which("nmcli"):
        items = system.read("nmcli", "-t", "-f", "UUID,TYPE,NAME", "connection", "show")
        networks = combo([])
        networks.setAccessibleName("Saved Wi-Fi profiles")
        for line in items.splitlines():
            parts = line.split(":", 2)
            if (
                len(parts) == 3
                and parts[1] in ("wifi", "802-11-wireless")
                and re.fullmatch("[a-fA-F0-9-]{36}", parts[0])
            ):
                networks.addItem(parts[2], parts[0])
        if networks.count():
            box = card(
                "Saved Wi-Fi", "Enable automatic connection for a trusted network."
            )
            box.addWidget(networks)

            def reconnect():
                w.admin(
                    "Enable Wi-Fi reconnect",
                    [
                        "/usr/bin/nmcli",
                        "connection",
                        "modify",
                        "uuid",
                        networks.currentData(),
                        "connection.autoconnect",
                        "yes",
                    ],
                )

            box.addLayout(
                row(
                    btn(
                        "Connect now",
                        lambda: w.admin(
                            "Connect",
                            [
                                "/usr/bin/nmcli",
                                "--ask",
                                "connection",
                                "up",
                                "uuid",
                                networks.currentData(),
                            ],
                        ),
                    ),
                    btn("Enable auto-connect", reconnect),
                )
            )
    if shutil.which("blueman-manager"):
        card(
            "Bluetooth devices",
            "Pair and manage keyboards, mice and audio devices.",
            btn("Manage devices", lambda: w.spawn("blueman-manager")),
        )
    elif Path(system.APT).exists():
        tools(
            w,
            card(
                "Bluetooth devices", "Optional visual pairing and connection manager."
            ),
            "Install Bluetooth manager",
            "bluez",
            "blueman",
        )


def battery(path):
    def value(key):
        try:
            return (path / key).read_text().strip()
        except OSError:
            return ""

    status = value("status")
    result = [status] if status else []
    for field in ("energy_full", "charge_full"):
        try:
            full, design = int(value(field)), int(value(field + "_design"))
            if full > 0 and design > 0:
                result.append(f"Health {full / design:.0%} of design capacity")
                break
        except ValueError:
            pass
    cycles = value("cycle_count")
    if cycles.isdecimal():
        result.append(f"{cycles} cycles")
    return "   ·   ".join(result)


def power(w, card):
    from .desktop import btn, row

    for path in Path("/sys/class/power_supply").glob("BAT*"):
        detail = battery(path)
        if detail:
            card("Battery   " + path.name, detail)
    if shutil.which("powerprofilesctl"):
        current = system.read("powerprofilesctl", "get").strip()
        modes = system.read("powerprofilesctl", "list")
        box = card("Power profile", current or "Power service unavailable")

        def select(profile):
            def done(_):
                updates.flag("power-saver", profile == "power-saver")
                w.showpage("Power")

            w.work(lambda: system.output("powerprofilesctl", "set", profile), done)

        actions = [
            btn(title, lambda p=p: select(p))
            for title, p in (
                ("Battery Saver", "power-saver"),
                ("Balanced", "balanced"),
                ("Performance", "performance"),
            )
            if p + ":" in modes
        ]
        if actions:
            box.addLayout(row(*actions))
    else:
        tools(
            w,
            card("Power profiles", "Available modes depend on your hardware."),
            "Install power profiles",
            "power-profiles-daemon",
        )


def night(d, on):
    p = getattr(d, "_sunset", None)
    if p and p.state() != QProcess.NotRunning:
        if not on:
            p.terminate()
        return
    if not on:
        return
    process = d._sunset = QProcess(d)

    def failed(*_):
        if updates.flag("night-light"):
            updates.flag("night-light", False)
            QMessageBox.information(
                d,
                "Night Light",
                "The display could not start Night Light. Check gamma support and other color tools.",
            )

    process.finished.connect(failed)
    process.errorOccurred.connect(failed)
    process.start("wlsunset", ["-S", "07:00", "-s", "19:00", "-t", "4000"])


def start(d):
    from . import assist

    assist.start(d)
    if updates.flag("night-light") and shutil.which("wlsunset"):
        night(d, True)


def update_mode(d):
    if (
        updates.flag("auto-theme")
        and d.settings.theme.light != appearance.Theme().light
    ):
        d.settings.apply_text()


def display(w, card):
    box = card(
        "Night Light", "Use warmer colors between 7 PM and 7 AM on supported displays."
    )
    if shutil.which("wlsunset") and w.desktop and os.getenv("WAYLAND_DISPLAY"):
        b = QCheckBox("Warm evening colors")
        b.setChecked(updates.flag("night-light"))
        b.toggled.connect(
            lambda on: (updates.flag("night-light", on), night(w.desktop, on))
        )
        box.addWidget(b)
    elif not shutil.which("wlsunset"):
        tools(w, box, "Install Night Light", "wlsunset")


def environment(original, cursor, scale):
    marker = "# ORYON display preferences"
    lines = original.splitlines()
    old = [i for i, line in enumerate(lines) if line == marker]
    if old:
        tail = lines[old[0] + 1 :]
        if (
            len(old) > 1
            or len(tail) != 3
            or any(
                not re.fullmatch(k + r"=[0-9.]+", v)
                for k, v in zip(
                    ("XCURSOR_SIZE", "QT_SCALE_FACTOR", "GDK_DPI_SCALE"), tail
                )
            )
        ):
            raise ValueError("Custom environment settings preserved.")
        lines = lines[: old[0]]
    if any(
        re.match(r"\s*(XCURSOR_SIZE|QT_SCALE_FACTOR|GDK_DPI_SCALE)\s*=", s)
        for s in lines
    ):
        raise ValueError("Custom scaling is already configured in labwc.")
    if cursor not in (24, 32, 40, 48) or scale not in (100, 110, 125, 150):
        raise ValueError("Unsupported display setting")
    if (cursor, scale) != (24, 100):
        lines.extend(
            [
                marker,
                f"XCURSOR_SIZE={cursor}",
                f"QT_SCALE_FACTOR={scale / 100}",
                f"GDK_DPI_SCALE={scale / 100}",
            ]
        )
    return "\n".join(lines) + ("\n" if lines else "")


def access(w, card):
    from .desktop import btn, combo, row
    from . import assist
    from .control_center import Toggle

    b = Toggle("Show a visual alert for new notifications")
    b.setChecked(updates.flag("visual-alerts"))
    b.toggled.connect(lambda on: updates.flag("visual-alerts", on))
    card(
        "Visual feedback",
        "Display a brief outline around the clock. Quiet mode still applies.",
    ).addWidget(b)

    if w.desktop:
        box = card(
            "Multi-finger gestures",
            "Swipe over ORYON windows. Switch workspaces with Super+Ctrl+Left or Right. Add Shift to move the active window.",
        )
        box.addWidget(
            btn("Customize and test gestures", lambda: w.desktop.gestures.configure(w))
        )
        if not shutil.which("wtype"):
            tools(w, box, "Install swipe workspace switching", "wtype")
    if os.getenv("LABWC_PID") and os.getenv("ORYON_SHELL"):
        path = Path.home() / ".config/labwc/environment"

        def original():
            if path.is_symlink():
                raise ValueError("Custom environment link preserved.")
            return path.read_text() if path.exists() else ""

        box = card(
            "Pointer and app scale",
            "Applies after signing out to compatible apps. Super+Ctrl+M toggles magnification. Use Super+Ctrl+= or − to zoom.",
        )
        cursor = combo(["24", "32", "40", "48"])
        cursor.setAccessibleName("Pointer size")
        scale = combo(["100%", "110%", "125%", "150%"])
        scale.setAccessibleName("Scale for Qt and GTK applications")
        try:
            original_env = original()
            environment(original_env, 24, 100)
            if "# ORYON display preferences" in original_env:
                cursor.setCurrentText(
                    original_env.split("XCURSOR_SIZE=")[1].splitlines()[0]
                )
                scale.setCurrentText(
                    str(
                        round(
                            100
                            * float(
                                original_env.split("QT_SCALE_FACTOR=")[1].splitlines()[
                                    0
                                ]
                            )
                        )
                    )
                    + "%"
                )

            def apply():
                try:
                    if original_env != original():
                        raise ValueError(
                            "Display preferences changed. Refresh to continue."
                        )
                    text = environment(
                        original_env,
                        int(cursor.currentText()),
                        int(scale.currentText()[:-1]),
                    )
                    updates.atomic(path, text)
                    w.showpage("Accessibility")
                except (ValueError, OSError) as exc:
                    QMessageBox.warning(w, "Display preferences", str(exc))

            from .desktop import label

            box.addLayout(
                row(label("Cursor"), cursor, label("Scale"), scale, btn("Apply", apply))
            )
        except (OSError, ValueError, IndexError, OverflowError) as e:
            from .desktop import label

            box.addWidget(label(str(e), "hint"))
    if not shutil.which("orca"):
        tools(
            w,
            card("Spoken feedback", "Optional screen reader and speech engine."),
            "Install Orca",
            "orca",
            "speech-dispatcher",
            "speech-dispatcher-espeak-ng",
        )
    assist.controls(w, card)


SCENES = {
    "Afterglow": None,
    "Lake": None,
    "Twilight": "#603289",
    "Ember": "#b24f24",
    "Lagoon": "#04786d",
}


def wallpaper(name=None, width=None):
    name = name or appearance.preference("scene", "Afterglow")
    # The shell retains its own scaled copy. Avoid caching a second full-size
    # surface and blend variants at thumbnail resolution in the chooser.
    src = "afterglow.png" if name == "Afterglow" else "lake.png"
    pm = QPixmap()
    pm.loadFromData(files("oryon").joinpath("assets", src).read_bytes())
    if width:
        pm = pm.scaledToWidth(width, Qt.SmoothTransformation)
    overlay = SCENES.get(name)
    if overlay:
        p = QPainter(pm)
        p.setCompositionMode(QPainter.CompositionMode_Screen)
        p.setOpacity(0.52)
        p.fillRect(pm.rect(), QColor(overlay))
        p.end()
    return pm


def gallery(d, box):
    from .desktop import row

    def apply(scene):
        updates.atomic(updates.SETTINGS / "scene", scene)
        (updates.SETTINGS / "wallpaper").unlink(missing_ok=True)
        d.wall_size = QSize()
        d.update()

    buttons = []
    group = QButtonGroup(box.parentWidget())
    current = appearance.preference("scene", "Afterglow")
    custom = (updates.SETTINGS / "wallpaper").is_file()
    for scene in SCENES:
        b = QPushButton()
        group.addButton(b)
        b.setObjectName("choice")
        b.setCheckable(True)
        b.setChecked(not custom and current == scene)
        b.setToolTip(scene)
        b.setAccessibleName(scene + " landscape")
        b.setIcon(QIcon(wallpaper(scene, 220)))
        b.setIconSize(QSize(110, 62))
        b.clicked.connect(lambda _, s=scene: apply(s))
        buttons.append(b)
    for j in range(0, len(buttons), 3):
        box.addLayout(row(*buttons[j : j + 3], None))
