"""Non-destructive per-server settings and message controls."""

import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import core as c, lobby

STRINGS = (
    "motd",
    "resource-pack",
    "resource-pack-prompt",
    "resource-pack-sha1",
    "resource-pack-id",
    "server-ip",
    "level-seed",
    "level-type",
    "generator-settings",
    "initial-enabled-packs",
    "initial-disabled-packs",
    "region-file-compression",
    "text-filtering-config",
    "bug-report-link",
)
EXTRA = (
    "announce-player-achievements",
    "broadcast-console-to-ops",
    "broadcast-rcon-to-ops",
    "enable-jmx-monitoring",
    "enable-status",
    "enforce-secure-profile",
    "hide-online-players",
    "log-ips",
    "prevent-proxy-connections",
    "sync-chunk-writes",
    "use-native-transport",
    "accepts-transfers",
)
NUMBERS = {
    "entity-broadcast-range-percentage": (100, 10, 1000),
    "op-permission-level": (4, 1, 4),
    "function-permission-level": (2, 1, 4),
    "rate-limit": (0, 0, 1000000),
    "pause-when-empty-seconds": (60, -1, 86400),
    "max-chained-neighbor-updates": (1000000, -1, 2147483647),
}
DEFAULTS = {
    k: "true"
    if k
    in (
        "enable-status",
        "broadcast-console-to-ops",
        "broadcast-rcon-to-ops",
        "enforce-secure-profile",
        "log-ips",
        "sync-chunk-writes",
        "use-native-transport",
    )
    else "false"
    for k in EXTRA
}


def decode(value):
    return (
        re.sub(
            r"\\(u[0-9A-Fa-f]{4}|.)",
            lambda m: (
                chr(int(m[1][1:], 16))
                if m[1].startswith("u") and len(m[1]) == 5
                else {"n": "\n", "r": "\r", "t": "\t"}.get(m[1], m[1])
            ),
            value,
        )
        .encode("utf-16", "surrogatepass")
        .decode("utf-16", "replace")
    )


def encode(v):
    return json.dumps(v, ensure_ascii=True)[1:-1].replace(r"\"", '"')


def read(name):
    file = c.path(name) / "game/server.properties"
    c.check(
        not file.is_symlink()
        and not file.parent.is_symlink()
        and file.stat().st_size <= 2**20,
        "Invalid server.properties",
    )
    return file.read_bytes()


def properties(raw):
    result = {}
    for line in raw.decode("latin1").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() and not key.lstrip().startswith(("#", "!")):
            result[key.strip()] = decode(value)
    return result


def binary(path, data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def flags(args):
    out = args.split()
    c.check(
        len(out) <= 24
        and all(
            re.fullmatch(
                r"(?:-XX:[+-](?:UseG1GC|UseZGC|UseParallelGC|AlwaysPreTouch|UseStringDeduplication|DisableExplicitGC|ParallelRefProcEnabled)|-XX:(?:MaxGCPauseMillis|ParallelGCThreads|ConcGCThreads|G1HeapRegionSize|G1ReservePercent|InitiatingHeapOccupancyPercent|MaxTenuringThreshold|ActiveProcessorCount)=\d{1,9}[mMkK]?|-D(?:file.encoding|user.language|user.country|java.awt.headless)=[a-zA-Z0-9._-]+)",
                x,
            )
            for x in out
        ),
        "Unsupported JVM flag. Use the documented GC, thread or locale options.",
    )
    return out


@c.exclusive
def save(name, before, changes, data, icon, port, timezone, args, display):
    c.stopped(name)
    root = c.path(name)
    cfg = c.config(name)
    c.check(before == read(name), "Properties changed. Reopen Options.")
    c.check(
        1024 <= port <= 65535
        and all(n == name or c.config(n)["port"] != port for n in c.names()),
        "Port already assigned.",
    )
    for other in c.names():
        other_cfg = data if other == name else lobby.values(other)
        c.check(
            not other_cfg["enabled"] or other_cfg["port"] != port,
            "Port already used by a lobby.",
        )
    if timezone:
        ZoneInfo(timezone)
    flags(args)
    c.check(0 < len(display) <= 64 and display.isprintable(), "Enter a display name.")
    cfg.update(port=port, timezone=timezone, jvm=args, display=display)
    changes = dict(changes)
    prev = properties(before)
    if port != c.config(name)["port"]:
        changes["server-port"] = str(port)
    for k, v in changes.items():
        c.check(
            k in (*STRINGS, *c.OPTIONS, *EXTRA, *NUMBERS, "online-mode", "server-port")
            and len(v) <= 4096
            and "\0" not in v,
            "Invalid property.",
        )
        if k == "resource-pack" and v:
            u = urlsplit(v)
            c.check(
                u.scheme in ("http", "https") and u.hostname,
                "Enter a public HTTP or HTTPS resource pack URL.",
            )
        if k == "resource-pack-prompt" and v:
            json.loads(v)
        if k == "resource-pack-sha1" and v:
            c.check(re.fullmatch("[a-fA-F0-9]{40}", v), "Invalid resource pack SHA-1.")
    merged = prev | changes
    if merged.get("online-mode") == "false":
        changes["server-ip"] = "127.0.0.1"
    file = root / "game/server.properties"
    old = before.decode("latin1").splitlines()
    keep = [x for x in old if x.partition("=")[0].strip() not in changes]
    raw = (
        "\n".join(keep + [k + "=" + encode(v) for k, v in changes.items()]) + "\n"
    ).encode("latin1")
    targets = {root / "instance.json": json.dumps(cfg).encode()}
    if changes:
        targets[file] = raw
    if icon is not None:
        targets[root / "game/server-icon.png"] = icon or None
    originals = {}
    for path in targets:
        c.check(not path.is_symlink(), "Linked file.")
        originals[path] = path.read_bytes() if path.exists() else None
    if changes:
        binary(file.with_suffix(".properties.previous"), before)
    try:
        for path, content in targets.items():
            binary(path, content)
        lobby.apply(name, data)
    except Exception:
        for path, content in originals.items():
            binary(path, content)
        raise


LABELS = {
    "max-players": "Slots",
    "gamemode": "Gamemode",
    "white-list": "Whitelist",
    "online-mode": "Cracked",
    "pvp": "PVP",
    "enable-command-block": "Command blocks",
    "allow-flight": "Fly",
    "spawn-animals": "Animals",
    "spawn-monsters": "Monsters",
    "spawn-npcs": "NPCs",
    "allow-nether": "Nether",
    "enforce-whitelist": "Enforce whitelist",
    "player-idle-timeout": "Kick idle players after (minutes)",
}
GENERAL = (
    "max-players",
    "gamemode",
    "difficulty",
    "white-list",
    "online-mode",
    "pvp",
    "enable-command-block",
    "allow-flight",
    "spawn-animals",
    "spawn-monsters",
    "spawn-npcs",
    "allow-nether",
    "force-gamemode",
    "spawn-protection",
)


def panel(w, layout, n, info, confirm):
    from .desktop import combo, btn, row, number, label
    from PySide6.QtCore import Qt, QBuffer, QIODevice, QObject, QEvent
    from PySide6.QtGui import QPixmap, QImageReader, QColor
    from PySide6.QtWidgets import (
        QApplication,
        QFormLayout,
        QCheckBox,
        QLineEdit,
        QPlainTextEdit,
        QTabBar,
        QComboBox,
        QSpinBox,
        QFileDialog,
        QLabel,
        QStackedWidget,
        QColorDialog,
    )
    from html import escape

    data = lobby.values(n)
    cfg = c.config(n)
    before = read(n)
    original = properties(before)
    from .visual import frame

    actions = row(
        label("Options", "section"),
        None,
        btn("Edit file…", lambda: w.edit(n)),
        btn("Save changes", lambda: apply(), "primary"),
    )
    layout.addLayout(actions)
    cards = {}

    def page(heading):
        card, box = frame(vertical=True, pad=18, gap=12)
        card.setStyleSheet(
            "QCheckBox::indicator {width:18px;height:18px;border:1px solid #9298ac;border-radius:5px;background:#1c1d26;}"
            "QCheckBox::indicator:checked {background:#857cff;border:3px solid #d4cfff;}"
            "QCheckBox:focus {border:1px solid #938bff;}"
        )
        wide = label(heading, "section")
        box.addWidget(wide)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        box.addLayout(form)
        cards[heading] = card
        return form

    form = page("MOTD & server icon")
    title = QLineEdit(cfg.get("display", n))
    form.addRow("Server display name", title)
    img = QLabel()
    img.setFixedSize(64, 64)
    img.setScaledContents(True)
    img.setText("64 × 64")
    img.setAlignment(Qt.AlignCenter)
    img.setStyleSheet("border:1px dashed #9195aa;border-radius:7px;")
    icon = [None]
    path = c.path(n) / "game/server-icon.png"
    if path.is_file() and path.stat().st_size < 100000:
        img.setPixmap(QPixmap(str(path)))

    def choose():
        file = QFileDialog.getOpenFileName(
            w.window, "Choose server icon", "", "Image (*.png *.jpg *.jpeg *.webp)"
        )[0]
        if not file:
            return
        reader = QImageReader(file)
        size = reader.size()
        if not size.isValid() or size.width() * size.height() > 32000000:
            return info("Choose a smaller image.")
        image = reader.read().scaled(
            64, 64, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
        )
        if image.isNull():
            return info("Cannot open image.")
        image = image.copy(
            (image.width() - 64) // 2, (image.height() - 64) // 2, 64, 64
        )
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        image.save(buf, "PNG")
        icon[0] = bytes(buf.data())
        img.setPixmap(QPixmap.fromImage(image))

    preview = QLabel()
    preview.setStyleSheet(
        "background:#151515;color:white;font-family:monospace;padding:9px;border-radius:6px;"
    )
    preview.setWordWrap(True)
    form.addRow(row(img, preview))
    form.addRow(
        row(
            btn("Choose icon…", choose),
            btn("Remove icon", lambda: (icon.__setitem__(0, b""), img.clear())),
            None,
        )
    )
    mode = QTabBar()
    for msg in ("Online", "Offline", "Starting", "Maintenance"):
        mode.addTab(msg)
    mode.setStyleSheet(
        "QTabBar::tab {padding:8px 10px;background:#363846;} QTabBar::tab:selected {background:#5751cd;}"
    )
    messages = QStackedWidget()
    messages.setFixedHeight(78)
    fields = {}
    defaults = {}

    def preview_text(*_):
        text = messages.currentWidget().toPlainText()
        spans = []
        for part in lobby.rich(text).get("extra", []):
            style = "color:" + part.get("color", "#bbb") + ";"
            if part.get("bold"):
                style += "font-weight:bold;"
            if part.get("italic"):
                style += "font-style:italic;"
            if part.get("underlined"):
                style += "text-decoration:underline;"
            spans.append(
                '<span style="'
                + style
                + '">'
                + escape(part["text"]).replace("\n", "<br>")
                + "</span>"
            )
        preview.setText(
            "<b>"
            + escape(title.text())
            + "</b> &nbsp; 0 / "
            + escape(original.get("max-players", "20"))
            + "<br>"
            + "".join(spans)
        )

    for key in lobby.MESSAGES:
        editor = QPlainTextEdit(
            original.get("motd", n).replace("§", "&")
            if key == "online"
            else data[key + "_text"]
        )
        messages.addWidget(editor)
        fields[key] = editor
        editor.textChanged.connect(preview_text)
    defaults["online"] = fields["online"].toPlainText()
    title.textChanged.connect(preview_text)
    mode.currentChanged.connect(messages.setCurrentIndex)
    messages.currentChanged.connect(preview_text)
    form.addRow(mode)
    form.addRow(messages)

    def format_text(code):
        edit = messages.currentWidget()
        cur = edit.textCursor()
        cur.insertText(
            "&" + code + cur.selectedText() + ("&r" if cur.hasSelection() else "")
        )
        edit.setFocus()

    def color():
        picked = QColorDialog.getColor(parent=w.window)
        if picked.isValid():

            def dist(i):
                col = QColor("#" + lobby.COLORS[i])
                return sum((a - b) ** 2 for a, b in zip(col.getRgb(), picked.getRgb()))

            format_text(format(min(range(16), key=dist), "x"))

    def gradient():
        cur = messages.currentWidget().textCursor()
        value = cur.selectedText()
        if not value:
            return info("Select text to apply a gold-to-aqua gradient.")
        steps = "6ecdb39"
        cur.insertText(
            "".join(
                "&" + steps[i * (len(steps) - 1) // max(1, len(value) - 1)] + ch
                for i, ch in enumerate(value)
            )
            + "&r"
        )

    form.addRow(
        row(
            btn("Colour", color),
            btn("Bold", lambda: format_text("l")),
            btn("Italic", lambda: format_text("o")),
            btn("Gradient", gradient),
            btn("Reset", lambda: format_text("r")),
        )
    )
    form.addRow(
        label(
            "Two lines per message. Offline and starting messages require the optional lobby. Icons are center-cropped to 64 × 64.",
            "hint",
        )
    )
    preview.setTextFormat(Qt.RichText)
    preview_text()
    form = page("Join to Start")

    def check(title, flag):
        b = QCheckBox(title)
        b.setChecked(flag)
        form.addRow(b)
        return b

    enabled = check("Enable lobby", data["enabled"])
    form.addRow(
        label(
            "Connect to the lobby port to wake the server. Refreshing the server list only shows its status.",
            "hint",
        )
    )
    front = number(data["port"], 1024, 65535)
    form.addRow("Lobby port", front)
    wake = check("Start when a player joins", data["wake"])
    private = check("Private lobby for Cracked servers", data["private"])
    form.addRow(
        label(
            "Use a private network only. Whitelisted names can be impersonated. Never expose a Cracked server through a public tunnel.",
            "hint",
        )
    )
    maintenance = check(
        "Maintenance mode · decline lobby joins", data["mode"] == "maintenance"
    )
    allowed = QLineEdit(", ".join(data["names"]))
    allowed.setPlaceholderText(
        "Comma-separated names • blank uses the full whitelist in private mode"
    )
    form.addRow("Wake names", allowed)
    cooldown = number(data["cooldown"], 10, 3600)

    form.addRow("Cooldown (seconds)", cooldown)

    domain = QLineEdit(data.get("domain", ""))
    form.addRow("Server address", domain)
    form.addRow(
        label(
            "Reconnect once startup finishes. Only use Playit with authenticated accounts. Changing wake names does not change who can play.",
            "hint",
        )
    )
    playit_button = btn(
        "Playit dashboard", lambda: w.browser("https://playit.gg/account/tunnels")
    )
    form.addRow(
        row(
            btn(
                "Copy local target",
                lambda: QApplication.clipboard().setText(
                    "127.0.0.1:" + str(front.value())
                ),
            ),
            playit_button,
        )
    )
    form = page("Automatic hibernation")
    hibernate = check(
        "Save and stop the server when empty", bool(lobby.needed(data) and data["idle"])
    )
    idle = number(data["idle"] or 15, 1, 1440)
    idle.setEnabled(hibernate.isChecked())
    hibernate.toggled.connect(idle.setEnabled)
    idle.setAccessibleName("Empty minutes")
    form.addRow("Empty minutes", idle)
    form.addRow(
        label(
            "Works with or without the lobby. A player joining resets the timer. If the player count is unavailable, the server stays on.",
            "hint",
        )
    )
    controls = {}

    def add(key, spec):
        value = original.get(key, str(spec[0]))
        if isinstance(spec[0], int):
            widget = number(
                int(value) if re.fullmatch("-?[0-9]{1,10}", value) else spec[0],
                spec[1],
                spec[2],
            )
            get = lambda: str(widget.value())
        elif set(spec) == {"true", "false"}:
            widget = QCheckBox()
            inverted = key == "online-mode"
            widget.setChecked((value == "true") != inverted)
            widget.setText("On" if widget.isChecked() else "Off")
            widget.toggled.connect(
                lambda on, box=widget: box.setText("On" if on else "Off")
            )
            get = lambda: str(widget.isChecked() != inverted).lower()
        else:
            widget = combo(spec)
            widget.setCurrentText(value)
            get = widget.currentText
        widget.setToolTip(key)
        caption = LABELS.get(key, key.replace("-", " ").capitalize())
        widget.setAccessibleName(caption)
        form.addRow(caption, widget)
        controls[key] = (get, get())
        return widget

    form = page("General options")
    for key in GENERAL:
        widget = add(key, ("true", "false") if key == "online-mode" else c.OPTIONS[key])
        if key == "online-mode":
            cracked = widget
            form.addRow(
                label(
                    "Cracked turns off account verification. Changing it can switch player inventories. Use a private network.",
                    "hint",
                )
            )

    def network_controls():
        private.setEnabled(cracked.isChecked() and enabled.isChecked())
        playit_button.setEnabled(not cracked.isChecked())
        for item in (wake, maintenance, allowed, cooldown, front, domain):
            item.setEnabled(enabled.isChecked())

    cracked.toggled.connect(network_controls)
    enabled.toggled.connect(network_controls)
    network_controls()
    form = page("World & performance")
    for key, spec in c.OPTIONS.items():
        if key not in GENERAL and key != "require-resource-pack":
            add(key, spec)
    form = page("Resource pack")
    add("require-resource-pack", c.OPTIONS["require-resource-pack"])

    def line(k, title):
        x = QLineEdit(original.get(k, ""))
        form.addRow(title, x)
        controls[k] = (x.text, x.text())
        return x

    line("resource-pack", "Public ZIP URL")
    digest = line("resource-pack-sha1", "SHA-1")
    line("resource-pack-id", "Pack UUID")
    line("resource-pack-prompt", "Prompt (JSON)")

    def pack():
        file = QFileDialog.getOpenFileName(
            w.window, "Choose resource pack", "", "ZIP (*.zip)"
        )[0]
        if file:
            import hashlib, zipfile

            def checksum():
                with zipfile.ZipFile(file) as archive:
                    c.check(
                        "pack.mcmeta" in archive.namelist(),
                        "Expected pack.mcmeta in the root of the ZIP.",
                    )
                with open(file, "rb") as stream:
                    return hashlib.file_digest(stream, "sha1").hexdigest()

            w.work(checksum, digest.setText)

    form.addRow(btn("Calculate SHA-1 from local ZIP…", pack))
    form.addRow(
        label(
            "Use an HTTPS download accessible to players. Choosing a local ZIP calculates its checksum and keeps the file private.",
            "hint",
        )
    )
    form = page("Advanced properties")
    for key in EXTRA:
        add(key, (DEFAULTS[key], "false" if DEFAULTS[key] == "true" else "true"))
    for key, spec in NUMBERS.items():
        add(key, spec)
    for k in STRINGS[7:]:
        line(k, k.replace("-", " ").capitalize())
    form = page("Java & network")
    port = number(cfg["port"], 1024, 65535)
    form.addRow("Java port", port)
    timezone = QLineEdit(cfg.get("timezone", ""))
    timezone.setPlaceholderText("System default or Asia/Kolkata")
    form.addRow("Timezone", timezone)
    args = QLineEdit(cfg.get("jvm", ""))
    args.setPlaceholderText("-XX:MaxGCPauseMillis=150 -XX:+UseStringDeduplication")
    form.addRow("Extra JVM flags", args)
    form.addRow(btn("Java, memory and CPU settings", lambda: w.showpage("Hosting")))

    class ScrollGuard(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Wheel and not obj.hasFocus():
                event.ignore()
                return True
            return False

    guard = ScrollGuard(cards["General options"])
    for card in cards.values():
        for kind in (QComboBox, QSpinBox, QTabBar):
            for control in card.findChildren(kind):
                control.setFocusPolicy(Qt.StrongFocus)
                control.installEventFilter(guard)

    for section in (
        "General options",
        "Join to Start",
        "Automatic hibernation",
        "MOTD & server icon",
        "World & performance",
        "Resource pack",
        "Java & network",
        "Advanced properties",
    ):
        layout.addWidget(cards[section])

    def apply():
        changes = {k: get() for k, (get, old) in controls.items() if get() != old}
        if changes.get("online-mode") == "false" and not confirm(
            "Disable player authentication? Anyone who can connect could impersonate an operator. Use only for private, isolated testing."
        ):
            return
        for k, edit in fields.items():
            data[k + "_text"] = edit.toPlainText()
        if data["online_text"] != defaults["online"]:
            changes["motd"] = re.sub(
                r"&([0-9a-fklmnor])", r"§\1", data["online_text"], flags=re.I
            )
        data.update(
            enabled=enabled.isChecked(),
            wake=wake.isChecked(),
            private=private.isChecked() and private.isEnabled(),
            standalone_idle=hibernate.isChecked(),
            mode="maintenance" if maintenance.isChecked() else "normal",
            port=front.value(),
            domain=domain.text().strip(),
            names=[x.strip() for x in allowed.text().split(",") if x.strip()],
            cooldown=cooldown.value(),
            idle=idle.value() if hibernate.isChecked() else 0,
        )
        params = (
            n,
            before,
            changes,
            data,
            icon[0],
            port.value(),
            timezone.text().strip(),
            args.text(),
            title.text().strip(),
        )
        w.work(
            lambda: save(*params),
            lambda _: (
                w.showpage("Options"),
                info("Saved. Java properties apply on next start."),
            ),
        )

    layout.addLayout(
        row(
            label("Stop the server before saving.", "hint"),
            None,
            btn("Save changes", apply, "primary"),
        )
    )
