"""Branded background for swaylock. The compositor and PAM own the lock."""

import os
import shlex
import shutil
import stat
import tempfile
from pathlib import Path

from PySide6.QtCore import QProcess, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QCheckBox, QComboBox, QMessageBox

from . import appearance, pin, pin_service, system, updates
from .visual import Logo


def available():
    return bool(
        os.getenv("ORYON_SHELL")
        and os.getenv("WAYLAND_DISPLAY")
        and not system.live()
        and shutil.which("swaylock")
    )


def pin_installed():
    try:
        sock = Path(pin_service.ADDRESS).stat()
        return (
            stat.S_ISSOCK(sock.st_mode)
            and sock.st_uid == os.getuid()
            and pin_service.PAM.read_bytes() == pin_service.MANAGED
        )
    except OSError:
        return False


def background(size):
    theme = appearance.Theme()
    w, h = size.width(), size.height()
    canvas = QPixmap(w, h)
    canvas.fill(QColor("#0d1729"))
    p = QPainter(canvas)
    if not theme.contrast:
        from .laptop import wallpaper

        lake = wallpaper().scaled(
            size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
        )
        p.drawPixmap((w - lake.width()) // 2, (h - lake.height()) // 2, lake)
        p.fillRect(canvas.rect(), QColor(7, 9, 28, 148))
    p.save()
    p.translate(30, 24)
    Logo.draw(p, 38)
    p.restore()
    name = appearance.display_name()
    avatar = appearance.badge(theme.accent, name).pixmap(80, 80)
    p.drawPixmap(w // 2 - 40, h // 2 - 228, avatar)
    p.setPen(Qt.white)
    font = QFont("Inter")
    font.setPixelSize(28 if theme.large else 24)
    font.setBold(True)
    p.setFont(font)
    p.drawText(QRect(0, h // 2 - 145, w, 46), Qt.AlignCenter, name)
    font.setBold(False)
    font.setPixelSize(20 if theme.large else 17)
    p.setFont(font)
    p.drawText(
        QRect(0, h // 2 + 107, w, 52),
        Qt.AlignCenter,
        "Enter your PIN or login password and press Enter"
        if pin_installed()
        else "Type your login password and press Enter",
    )
    p.end()
    return canvas


def lock(desktop):
    if not available():
        QMessageBox.information(
            desktop,
            "Screen lock",
            "Use an installed Wayland session with swaylock. Check System Settings → General.",
        )
        return
    if getattr(desktop, "_locker", None) is not None:
        return
    lock_ready(desktop, lambda ready: None, warn=True)


def lock_ready(desktop, callback, warn=False):
    """Report success only on the compositor's swaylock -R acknowledgement."""
    if not available() or getattr(desktop, "_locker", None) is not None:
        callback(False)
        return
    try:
        folder = tempfile.TemporaryDirectory(dir=os.getenv("XDG_RUNTIME_DIR"))
    except OSError as error:
        callback(False)
        if warn:
            QMessageBox.warning(desktop, "Screen lock", str(error))
        return
    image = str(Path(folder.name) / "lock.png")
    args = [
        "-R",
        "1",
        "-C",
        "/dev/null",
        "-c",
        "111729",
        "-F",
        "--inside-color",
        "101c32",
        "--ring-color",
        appearance.Theme().bright.lstrip("#"),
        "--key-hl-color",
        "f0faff",
        "--indicator-radius",
        "64",
    ]
    if background(desktop.screen().size()).save(image):
        args.extend(["-i", image, "-s", "center"])
    process = QProcess(desktop)
    desktop._locker = process
    notified = False

    def notify(result):
        nonlocal notified
        if not notified:
            notified = True
            callback(result)

    def ready():
        if (
            desktop._locker is process
            and process.state() == QProcess.Running
            and bytes(process.readAllStandardOutput()) == b"\n"
        ):
            notify(True)

    def done(ok):
        if desktop._locker is not process:
            return
        desktop._locker = None
        notify(False)
        folder.cleanup()
        process.deleteLater()
        if not ok and warn:
            QMessageBox.warning(
                desktop,
                "Screen lock failed",
                "This session may still be unlocked. Check swaylock and your compositor.",
            )

    process.readyReadStandardOutput.connect(ready)
    watchdog = QTimer(process)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: notify(False))
    watchdog.start(6000)
    process.finished.connect(
        lambda code, status: done(code == 0 and status == QProcess.NormalExit)
    )
    process.errorOccurred.connect(
        lambda error: done(False) if error == QProcess.FailedToStart else None
    )
    process.start(shutil.which("swaylock"), args)


MINUTES = (0, 1, 3, 5, 10, 15, 30, 60)


def lid_closed():
    """Some desktops and firmware expose no ACPI lid state."""
    for path in Path("/proc/acpi/button/lid").glob("*/state"):
        try:
            value = path.read_text(encoding="ascii").strip().split()[-1]
            if value in ("open", "closed"):
                return value == "closed"
        except (OSError, UnicodeError, IndexError):
            continue
    return None


def idle_args(minutes, sleep):
    # swayidle waits for swaylock to confirm the session lock before releasing
    # its delay inhibitor. Never interpolate user settings into a shell script.
    command = shlex.join(
        ["/usr/bin/swaylock", "-C", "/dev/null", "-f", "-F", "-c", "101c32"]
    )
    args = ["-w", "-C", "/dev/null", "lock", command]
    if minutes in MINUTES and minutes:
        args.extend(["timeout", str(minutes * 60), command])
    if sleep:
        args.extend(["before-sleep", command])
    return args


def preferences():
    value = appearance.preference("lock-minutes", "0")
    return (
        int(value) if value in map(str, MINUTES) else 0,
        updates.flag("lock-on-sleep"),
    )


def start(desktop):
    previous = getattr(desktop, "_swayidle", None)
    desktop._swayidle = None
    if previous is not None:
        previous.terminate()
        previous.finished.connect(previous.deleteLater)
    poll = getattr(desktop, "_lid_timer", None)
    if poll:
        poll.stop()
        poll.deleteLater()
        desktop._lid_timer = None
    minutes, sleep = preferences()
    if not (minutes or sleep):
        return
    if not available() or not shutil.which("swayidle"):
        QMessageBox.warning(
            desktop,
            "Automatic lock unavailable",
            "Install swaylock and swayidle in General to enable automatic locking.",
        )
        return
    if sleep and lid_closed() is not None:
        closed = False

        def check_lid():
            nonlocal closed
            now = lid_closed()
            if now and not closed:
                lock(desktop)
            if now is not None:
                closed = now

        poll = desktop._lid_timer = QTimer(desktop)
        poll.timeout.connect(check_lid)
        poll.start(1000)
    process = desktop._swayidle = QProcess(desktop)

    def failed():
        if desktop._swayidle is process:
            desktop._swayidle = None
            process.deleteLater()
            QMessageBox.warning(
                desktop,
                "Automatic lock stopped",
                "Use Ctrl+Alt+L and check your settings before leaving this laptop unattended.",
            )

    process.finished.connect(failed)
    process.errorOccurred.connect(
        lambda error: failed() if error == QProcess.FailedToStart else None
    )
    process.start("/usr/bin/swayidle", idle_args(minutes, sleep))


def _configure(window, action):
    message = (
        "Remove the PIN and restore Debian’s standard swaylock setup?"
        if action == "remove"
        else "Set a local screen PIN? This installs a privileged verifier for this account and "
        "changes only swaylock authentication. A PIN is easier to guess than a password. "
        "Your login password still works. Re-enter it when Terminal asks, then enter your new PIN twice."
    )
    if (
        QMessageBox.question(
            window,
            "Screen PIN",
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        != QMessageBox.Yes
    ):
        return
    try:
        window.admin("Screen PIN", pin.command(action))
    except ValueError as exc:
        QMessageBox.warning(window, "Screen PIN", str(exc))


def settings(window, card, btn):
    if system.live():
        return
    if not available():
        if not shutil.which("swaylock"):
            card(
                "Screen lock",
                "Install the optional Debian screen locker for this Wayland desktop.",
                btn(
                    "Install swaylock…",
                    lambda: window.admin(
                        "Install screen locker",
                        [
                            "/usr/bin/apt-get",
                            "install",
                            "--no-install-recommends",
                            "swaylock",
                            "swayidle",
                        ],
                    ),
                ),
            )
        return
    active = pin_installed()
    screen = card(
        "Screen lock",
        "Ctrl+Alt+L locks your screen. Servers keep running.",
        btn("Lock now", lambda: lock(window.desktop or window)),
    )
    if not shutil.which("swayidle"):
        screen.addWidget(
            btn(
                "Install automatic locking…",
                lambda: window.admin(
                    "Install automatic locking",
                    [
                        "/usr/bin/apt-get",
                        "install",
                        "--no-install-recommends",
                        "swayidle",
                    ],
                ),
            )
        )
    else:
        from .desktop import label

        minutes, sleep = preferences()
        timeout = QComboBox()
        timeout.setAccessibleName("Lock after inactivity")
        timeout.addItems(["Never" if not n else f"After {n} min" for n in MINUTES])
        timeout.setCurrentIndex(MINUTES.index(minutes))
        lid = QCheckBox(
            "Lock before sleep"
            + (" and on lid close" if lid_closed() is not None else "")
        )
        lid.setChecked(sleep)

        def save():
            try:
                updates.atomic(
                    updates.SETTINGS / "lock-minutes",
                    str(MINUTES[timeout.currentIndex()]),
                )
                updates.flag("lock-on-sleep", lid.isChecked())
            except OSError as exc:
                QMessageBox.warning(window, "Automatic lock", str(exc))
                return
            if window.desktop:
                start(window.desktop)
            else:
                QMessageBox.information(
                    window,
                    "Automatic lock",
                    "Restart the desktop to apply this change.",
                )

        screen.addWidget(label("Lock after inactivity", "hint"))
        screen.addWidget(timeout)
        screen.addWidget(lid)
        screen.addWidget(btn("Apply automatic lock", save))
    if pin.package():
        pin_box = card(
            "Four-digit PIN  ·  Preview",
            "Screen unlock only. Five wrong guesses disable the PIN. Use your login password and "
            "set a new PIN here to recover. Reset the PIN after changing your password.",
            btn(
                "Reset PIN…" if active else "Set PIN…",
                lambda: _configure(window, "set"),
            ),
        )
        if active or pin_service.VERIFIER.exists():
            pin_box.addWidget(btn("Remove PIN…", lambda: _configure(window, "remove")))
    else:
        card("Four-digit PIN", "Use an installed signed update to manage a screen PIN.")
