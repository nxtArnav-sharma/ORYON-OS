"""System Settings for the native ORYON session."""

import os
import platform
import shutil
import subprocess
import time
from pathlib import Path
from zoneinfo import available_timezones

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QSlider,
)

from . import VERSION, appearance, core, host, system, updates
from .visual import frame, icon, memory


class Toggle(QCheckBox):
    """Keep native checkbox keyboard and accessibility behavior with a visible switch."""

    def __init__(self, text):
        super().__init__(text)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        return QSize(
            self.fontMetrics().horizontalAdvance(self.text()) + 54,
            max(32, self.fontMetrics().height() + 8),
        )

    def minimumSizeHint(self):
        return self.sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.55)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(
            self.rect().adjusted(2, 0, -48, 0),
            Qt.AlignVCenter | Qt.AlignLeft,
            self.text(),
        )
        x, y = self.width() - 40, (self.height() - 20) // 2
        theme = getattr(self.window(), "theme", None)
        border = self.palette().windowText().color()
        painter.setPen(QPen(border, 2) if self.hasFocus() else Qt.NoPen)
        active = theme.accent if theme else "#347dee"
        painter.setBrush(QColor(active if self.isChecked() else "#5a6070"))
        painter.drawRoundedRect(x, y, 36, 20, 10, 10)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(x + (18 if self.isChecked() else 2), y + 2, 16, 16)
        painter.end()


class ControlCenter:
    def init_controls(self):
        self.apt_result = None
        self.apt_error = ""
        self.admin_task = None
        self.inhibitor = None
        self.admin_timer = QTimer(self)
        self.admin_timer.timeout.connect(self.admin_finished)
        if self.desktop and updates.flag("stay-awake") and os.getenv("ORYON_SHELL"):
            self.awake(True)

    def awake(self, on):
        if self.inhibitor:
            self.inhibitor.stdin.close()
            self.inhibitor = None
        if on:
            try:
                self.inhibitor = subprocess.Popen(
                    [
                        "systemd-inhibit",
                        "--what=sleep:idle",
                        "--mode=block",
                        "--who=ORYON",
                        "--why=Server hosting",
                        "cat",
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                )
            except OSError as e:
                QMessageBox.warning(self, "Power", str(e))
                on = False
            QTimer.singleShot(900, self.check_inhibitor)
        updates.flag("stay-awake", on)

    def check_inhibitor(self):
        if self.inhibitor and self.inhibitor.poll() is not None:
            self.awake(False)
            if self.view == "Power":
                self.showpage("Power")
            QMessageBox.warning(
                self, "Power", "The system refused the sleep inhibitor."
            )

    def admin(self, action, args):
        if self.admin_task:
            return
        try:
            self.admin_task = subprocess.Popen(
                ["foot", "--title", action, "sudo", *args], start_new_session=True
            )
        except OSError as e:
            QMessageBox.warning(self, action, str(e))
            return
        self.admin_action = action
        self.admin_timer.start(600)
        self.showpage(self.view)

    def admin_finished(self):
        code = self.admin_task.poll()
        if code is None:
            return
        self.admin_task = None
        self.admin_timer.stop()
        if code:
            QMessageBox.warning(
                self,
                self.admin_action,
                "Operation cancelled or failed. Check permissions and the network.",
            )
        if self.admin_action in ("Upgrade Debian", "Refresh Debian"):
            self.apt_result = None
            if not code:
                self.check_apt(False)
                return
        if self.view in system.SECTIONS:
            self.showpage(self.view)

    def check_apt(self, refresh=True):
        if self.job or self.admin_task:
            return

        def run():
            try:
                return (
                    system.check_packages() if refresh else system.package_plan()
                ), ""
            except Exception as e:
                return None, str(e)

        def done(result):
            self.apt_result, self.apt_error = result
            self.showpage("Updates")

        self.work(run, done)
        self.setWindowTitle("System Settings  ·  Checking Debian packages…")

    def system_view(self, key, layout, toggle):
        from .desktop import btn, combo, label, row

        def note(s):
            layout.addWidget(label(s, "hint"))

        def card(title, desc="", *actions):
            panel, box = frame(vertical=True)
            box.addWidget(label(title, "section"))
            if desc:
                box.addWidget(label(desc, "hint"))
            if actions:
                box.addLayout(row(*actions))
            layout.addWidget(panel)
            return box

        def go(title, k):
            b = btn("  " + title, lambda: self.navigate(k))
            b.setIcon(
                icon(
                    system.SECTIONS[k],
                    self.theme.accent if self.theme.light else self.theme.bright,
                )
            )
            return b

        if self.admin_task:
            note(self.admin_action + " in progress. Follow the prompts in Terminal.")
        from . import laptop

        if key == "System":
            mem = memory()
            distro = (
                platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
                if Path("/etc/os-release").exists()
                else platform.system()
            )
            card(
                "ORYON OS   " + VERSION,
                "   ·   ".join(
                    [distro, platform.machine(), f"{os.cpu_count()} logical CPUs"]
                    + ([f"{mem[1]:.1f} GiB RAM"] if mem else [])
                ),
                go("Storage", "Storage"),
                go("Software updates", "Updates"),
            )
            appearance.profile(self, card)
            if system.persistent():
                note(
                    "Persistent live system. Keep the boot image and data disk together. This preview signs in automatically."
                )
            elif system.live():
                note(
                    "Live session. Powering off clears changes, including newly installed packages and server data."
                )
            if system.live():
                from .setup_ui import health, setup

                card(
                    "Laptop and USB setup",
                    health(),
                    btn("Open Setup Assistant", lambda: setup(self)),
                    go("Refresh", "System"),
                )
            zones = combo(sorted(available_timezones()) or ["UTC"])
            zones.setAccessibleName("Time zone")
            zone = (
                system.read("timedatectl", "show", "-p", "Timezone", "--value") or "UTC"
            )
            zones.setCurrentText(zone)
            card(
                "Date and time",
                time.strftime("%A, %d %B %Y   ·   %H:%M %Z"),
                zones,
                btn(
                    "Set time zone",
                    lambda: self.admin(
                        "Set time zone",
                        ["/usr/bin/timedatectl", "set-timezone", zones.currentText()],
                    ),
                ),
            )
            clock = toggle("Use a 12-hour clock", "clock12")
            if self.desktop:
                clock.toggled.connect(lambda _: self.desktop.clocktick())
            if not system.live():
                from . import accounts_ui

                accounts_ui.settings(self, card, btn)
                if os.getenv("ORYON_SHELL"):
                    from . import lockscreen

                    lockscreen.settings(self, card, btn)
        elif key == "Network":
            devices, ips, wifi = system.network()
            card(
                "Connections",
                "\n".join(devices) or "No NetworkManager devices detected.",
                btn(
                    "Manage connections",
                    lambda: self.admin("Manage connections", ["/usr/bin/nmtui"]),
                ),
                go("Refresh", "Network"),
            )
            card(
                "Local IPv4",
                ", ".join(ips) or "No address assigned.",
                *(
                    [
                        btn(
                            "Copy address",
                            lambda: QApplication.clipboard().setText(ips[0]),
                        )
                    ]
                    if ips
                    else []
                ),
            )
            if wifi:
                radio = system.read("nmcli", "radio", "wifi") == "enabled"

                def scanned(rows):
                    self.access_points = rows
                    self.showpage("Network")

                def switch_radio():
                    self.access_points = None
                    self.admin(
                        "Wi-Fi radio",
                        ["/usr/bin/nmcli", "radio", "wifi", "off" if radio else "on"],
                    )

                wifi_box = card(
                    "Wi-Fi",
                    "Radio " + ("enabled" if radio else "disabled"),
                    btn("Turn off" if radio else "Turn on", switch_radio),
                )
                if radio:
                    wifi_box.addWidget(
                        btn(
                            "Scan for networks",
                            lambda: self.work(system.wifi_scan, scanned),
                        )
                    )
                    networks = getattr(self, "access_points", None)
                    if networks:
                        choices = combo([])
                        choices.setAccessibleName("Available Wi-Fi networks")
                        choices.setMinimumWidth(0)
                        search = QLineEdit()
                        search.setClearButtonEnabled(True)
                        search.setAccessibleName("Filter Wi-Fi networks")
                        search.setPlaceholderText("Filter by network name")
                        wifi_box.addWidget(search)
                        wifi_box.addWidget(choices)
                        wifi_box.addWidget(
                            label(
                                "Terminal may ask for your login password, then the Wi-Fi password.",
                                "hint",
                            )
                        )

                        def connect():
                            address = choices.currentData()
                            if not address:
                                return
                            self.access_points = None
                            self.admin(
                                "Join Wi-Fi",
                                [
                                    "/usr/bin/nmcli",
                                    "--ask",
                                    "device",
                                    "wifi",
                                    "connect",
                                    address,
                                ],
                            )

                        join = btn("Connect", connect, "primary")
                        wifi_box.addWidget(join)

                        def filter_networks(text):
                            choices.clear()
                            query = text.strip().casefold()
                            for active, signal, ssid, security, address in networks:
                                if query in ssid.casefold():
                                    choices.addItem(
                                        f"{'Connected · ' if active else ''}{ssid}   ·   {signal}%   ·   {security}",
                                        address,
                                    )
                            choices.setEnabled(bool(choices.count()))
                            choices.setPlaceholderText("No matching networks")
                            if choices.count():
                                choices.setCurrentIndex(0)
                            join.setEnabled(bool(choices.count()))

                        search.textChanged.connect(filter_networks)
                        filter_networks("")
                    elif networks == []:
                        wifi_box.addWidget(
                            label(
                                "No visible networks. Try another scan or use Manage connections.",
                                "hint",
                            )
                        )
            else:
                note(
                    "No wireless adapter detected. VirtualBox normally provides wired networking."
                )
            if shutil.which("bluetoothctl"):
                layout.addWidget(
                    btn("Bluetooth console", lambda: self.spawn("foot", "bluetoothctl"))
                )
            elif Path(system.APT).exists():
                layout.addWidget(
                    btn(
                        "Install Bluetooth support…",
                        lambda: self.admin(
                            "Install Bluetooth", [system.APT, "install", "bluez"]
                        ),
                    )
                )
            laptop.connections(self, card)
            if Path("/proc/net/dev").is_file():
                for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
                    dev, _, content = line.partition(":")
                    fields = content.split()
                    if dev.strip() != "lo" and len(fields) > 8:
                        note(
                            f"{dev.strip()}    ·    Received {int(fields[0]) / 2**20:.1f} MiB    ·    Sent {int(fields[8]) / 2**20:.1f} MiB since boot"
                        )
        elif key == "Sound":
            from . import hotkeys

            volume, muted = hotkeys.sound()
            box = card(
                "Output volume",
                "ALSA output"
                if volume is not None
                else "No adjustable output detected. Check the mixer.",
            )
            if volume is not None:
                slider = QSlider(Qt.Horizontal)
                slider.setAccessibleName("Output volume")
                slider.setRange(0, 100)
                slider.setValue(volume)
                current = label(str(volume) + "%")
                timer = QTimer(slider)
                timer.setSingleShot(True)

                def set_volume():
                    value = slider.value()
                    self.work(lambda: hotkeys.audio(value), lambda _: None)

                timer.timeout.connect(set_volume)
                slider.valueChanged.connect(
                    lambda v: (current.setText(str(v) + "%"), timer.start(400))
                )
                box.addLayout(
                    row(
                        slider,
                        current,
                        btn(
                            "Unmute" if muted else "Mute",
                            lambda: self.work(lambda: hotkeys.audio("mute")),
                        ),
                    )
                )
            layout.addWidget(
                btn("Open audio mixer", lambda: self.spawn("foot", "alsamixer"))
            )
            toggle("Mute startup chime", "mute")
        elif key == "Appearance":
            appearance.appearance_page(self, card, go)
        elif key == "Accessibility":
            visual = card(
                "Vision", "Apply to ORYON desktop controls and System Settings."
            )
            for text, name in (
                ("Larger text", "large-text"),
                ("High contrast", "high-contrast"),
                ("Reduce motion", "reduced-motion"),
            ):
                switch = Toggle(text)
                switch.setChecked(updates.flag(name))
                switch.toggled.connect(lambda on, pref=name: updates.flag(pref, on))
                if name != "reduced-motion":
                    switch.toggled.connect(lambda _: self.apply_text())
                visual.addWidget(switch)
            if os.getenv("LABWC_PID") and os.getenv("ORYON_SHELL"):
                from . import hotkeys

                touchpad = card("Trackpad")
                try:
                    natural, tap = hotkeys.touchpad()
                except (OSError, RuntimeError, ValueError) as exc:
                    touchpad.addWidget(label(str(exc), "hint"))
                else:
                    for text, name, current in (
                        ("Natural scrolling", "natural", natural),
                        ("Tap to click", "tap", tap),
                    ):
                        switch = Toggle(text)
                        switch.setChecked(current)
                        switch.toggled.connect(
                            lambda on, option=name: self.work(
                                lambda: hotkeys.touchpad(**{option: on})
                            )
                        )
                        touchpad.addWidget(switch)
            card(
                "Keyboard navigation",
                "Tab and Shift+Tab     Move between controls\n"
                "Space     Press a button or toggle a switch\n"
                "Ctrl+F     Search settings\n"
                "Ctrl+Page Up / Page Down     Switch sections\n"
                "Ctrl+W     Close System Settings",
            )
            if shutil.which("orca"):
                card(
                    "Screen reader",
                    "Orca reads supported applications aloud. Speech depends on the installed voice and accessibility services.",
                    btn("Start Orca", lambda: self.spawn("orca")),
                )
            else:
                card(
                    "Screen reader",
                    "Orca is unavailable in this session. The Start Orca button appears when Orca is installed.",
                )
            laptop.access(self, card)
        elif key == "Display":
            laptop.display(self, card)
            for screen in QApplication.screens():
                size = screen.size()
                card(
                    screen.name() or "Display",
                    f"{size.width()} × {size.height()}   ·   {screen.refreshRate():.0f} Hz   ·   {screen.devicePixelRatio():.2g}× scale",
                )
            toggle("Reduce motion", "reduced-motion")
            toggle("Skip startup animation", "skip-intro")
            large = toggle("Larger desktop text", "large-text")
            large.toggled.connect(lambda _: self.apply_text())

            if shutil.which("wdisplays"):
                layout.addWidget(
                    btn(
                        "Resolution and monitor layout", lambda: self.spawn("wdisplays")
                    )
                )
            if list(Path("/sys/class/backlight").glob("*")):
                from . import hotkeys

                try:
                    brightness = f"{hotkeys.brightness(0)}%"
                except (
                    RuntimeError,
                    OSError,
                    ValueError,
                    subprocess.TimeoutExpired,
                ) as exc:
                    brightness = str(exc)
                card(
                    "Brightness",
                    brightness,
                    btn(
                        "Dim screen", lambda: self.work(lambda: hotkeys.brightness(-10))
                    ),
                    btn(
                        "Brighten screen",
                        lambda: self.work(lambda: hotkeys.brightness(10)),
                    ),
                )
            if self.desktop:
                layout.addLayout(
                    row(
                        btn("Choose wallpaper", self.desktop.wallpaper),
                        btn("Restore landscape", lambda: self.desktop.wallpaper(True)),
                        btn("Screenshot", self.desktop.screenshot),
                    )
                )
            if Path(system.APT).exists() and not shutil.which("wdisplays"):
                layout.addWidget(
                    btn(
                        "Install display tools…",
                        lambda: self.admin(
                            "Display tools",
                            [
                                system.APT,
                                "install",
                                "wdisplays",
                                "brightnessctl",
                                "grim",
                            ],
                        ),
                    )
                )
        elif key == "Power":
            batteries = laptop.power(self, card)

            sensors = host.health()
            if sensors:
                note("    ·    ".join(sensors))
            if batteries:
                safe = Toggle("Stop servers gracefully at 8% battery while discharging")
                safe.setChecked(updates.flag("critical-stop"))
                safe.toggled.connect(lambda on: self.work(lambda: host.guard(on)))
                layout.addWidget(safe)
                if safe.isChecked() and not system.live():
                    shutdown = Toggle("Request shutdown at 4% after servers stop")
                    shutdown.setChecked(updates.flag("battery-shutdown"))

                    def confirm(on):
                        if (
                            on
                            and QMessageBox.question(
                                self,
                                "Battery protection",
                                "Request shutdown at 4% while discharging? Unsaved work can be lost. This requires permission and never forces shutdown.",
                                QMessageBox.Yes | QMessageBox.Cancel,
                                QMessageBox.Cancel,
                            )
                            != QMessageBox.Yes
                        ):
                            shutdown.setChecked(False)
                            return
                        updates.flag("battery-shutdown", on)

                    shutdown.toggled.connect(confirm)
                    layout.addWidget(shutdown)

            inhibit = Toggle("Prevent automatic sleep during this session")
            inhibit.setChecked(self.inhibitor is not None)
            inhibit.toggled.connect(self.awake)
            layout.addWidget(inhibit)
            note(
                "Requests a system sleep inhibitor while ORYON runs. Closing a laptop lid may still trigger suspend."
            )
            from . import hosting_ui

            hosting_ui.power_controls(self, layout)
            if self.desktop and os.getenv("ORYON_SHELL"):
                layout.addWidget(
                    btn("Enter Hosting Mode", self.desktop.hosting_mode, "primary")
                )
            if os.getenv("ORYON_SHELL"):
                from .power_ui import actions, ask

                def request_power(action):
                    if self.desktop:
                        self.desktop.request_power(action)
                    else:
                        ask(self, action, self.busy_action)

                buttons = []
                for op, title, symbol in actions():
                    button = btn(title, lambda op=op: request_power(op))
                    button.setIcon(symbol)
                    buttons.append(button)
                layout.addLayout(row(*buttons))
        elif key == "Storage":
            laptop.storage(self, card)
            for path, title in [("/", "System"), (str(Path.home()), "Home")]:
                disk = shutil.disk_usage(path)
                box = card(
                    title,
                    f"{disk.free / 2**30:.1f} GiB free of {disk.total / 2**30:.1f} GiB   ·   {path}",
                )
                meter = QProgressBar()
                meter.setValue(round(disk.used * 100 / disk.total))
                box.addWidget(meter)
            note("System and home may share the same volume.")

            def cleaned(size):
                self.showpage("Storage")
                QMessageBox.information(
                    self,
                    "Storage",
                    f"Removed {size / 2**20:.1f} MiB of old desktop updates.",
                )

            def review(plan):
                if not plan:
                    QMessageBox.information(
                        self, "Storage", "No unused signed desktop updates found."
                    )
                    return
                size = updates.reclaim_size(plan)
                if (
                    QMessageBox.question(
                        self,
                        "Remove old desktop updates?",
                        f"Permanently remove {size / 2**20:.1f} MiB of updates and their cached engines?\n\n"
                        + ", ".join(plan)
                        + "\n\nThe running desktop, selected update and rollback version will stay.",
                        QMessageBox.Yes | QMessageBox.Cancel,
                        QMessageBox.Cancel,
                    )
                    == QMessageBox.Yes
                ):
                    self.work(lambda: updates.reclaim(plan), cleaned)

            card(
                "Old desktop updates",
                "Review unused signed versions and their cached engines. Server data and backups stay untouched.",
                btn("Review storage", lambda: self.work(updates.reclaimable, review)),
            )
            layout.addLayout(
                row(
                    btn("Home folder", lambda: self.files(Path.home())),
                    btn("Server data", lambda: self.files(core.HOME)),
                    btn("Backup folder", lambda: self.files(core.BACKUPS)),
                )
            )
        elif key == "Updates":
            self.release_card(card, toggle)

            def install():
                if any(
                    core.state(n) not in ("Stopped", "Failed") for n in core.names()
                ):
                    return QMessageBox.warning(
                        self,
                        "Stop servers first",
                        "Stop active game servers before upgrading system packages.",
                    )
                self.admin("Upgrade Debian", system.UPGRADE)

            actions = [btn("Check Debian updates", lambda: self.check_apt(), "primary")]
            actions[0].setShortcut("Alt+C")
            status = "Refresh the Debian package index to check for system updates."
            packages = []
            if self.apt_result:
                stamp, summary, packages = self.apt_result
                status = f"Checked at {stamp}   ·   {summary}"
                if packages:
                    actions.append(btn("Review and install", install))
            elif self.apt_error:
                status = self.apt_error
                actions.append(
                    btn(
                        "Retry in Terminal",
                        lambda: self.admin("Refresh Debian", system.REFRESH),
                    )
                )
            for action in actions:
                action.setEnabled(not self.admin_task)
            card("Debian system packages", status, *actions)
            if packages:
                note(
                    ", ".join(packages[:14])
                    + (" …" if len(packages) > 14 else "")
                    + ". Confirm the final list in Terminal."
                )
            if system.persistent():
                note(
                    "Package changes are saved. Updating the boot kernel requires a new boot image."
                )
            elif system.live():
                note(
                    "Live session. Package changes last until power-off. Use a newer image for permanent OS upgrades."
                )
            if Path("/run/reboot-required").exists():
                note("A system restart is required. Save your data first.")
