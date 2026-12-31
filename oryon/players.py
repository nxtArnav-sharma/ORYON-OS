"""Local player records and explicit, server-scoped Minecraft operator roles."""

import base64
import ipaddress
import json
import re
import uuid
from . import core as c, network, updates


def read(path, default):
    if not path.exists():
        return default
    c.check(
        not path.is_symlink() and path.is_file() and path.stat().st_size <= 8388608,
        "Invalid player database.",
    )
    return json.loads(path.read_bytes())


def roster(n):
    game = c.path(n) / "game"
    people = {}
    for key, tag in [
        ("usercache", "Known"),
        ("whitelist", "Whitelisted"),
        ("ops", "Operator"),
        ("banned-players", "Banned"),
    ]:
        for entry in read(game / (key + ".json"), []):
            if not isinstance(entry, dict):
                continue
            try:
                uid = str(uuid.UUID(str(entry.get("uuid"))))
            except ValueError:
                continue
            person = people.setdefault(uid, {"name": uid, "tags": []})
            if re.fullmatch(r"[A-Za-z0-9_]{1,16}", str(entry.get("name", ""))):
                person["name"] = entry["name"]
            person["tags"].append(
                tag + (" " + str(entry.get("level", 4)) if key == "ops" else "")
            )
    for path in (game / "world/playerdata").glob("*.dat"):
        try:
            uid = str(uuid.UUID(path.stem))
        except ValueError:
            continue
        people.setdefault(uid, {"name": uid, "tags": ["Saved player"]})
    return people


@c.exclusive
def role(n, uid, level):
    c.stopped(n)
    c.check(level in range(5), "Unknown operator level.")
    name = roster(n)[uid]["name"]
    c.check(len(name) <= 16, "A known Java username is required.")
    file = c.path(n) / "game/ops.json"
    ops = read(file, [])
    matching = [o for o in ops if o["uuid"] == uid]
    result = [o for o in ops if o["uuid"] != uid]
    if level:
        result.append(
            dict(
                (matching or [{"bypassesPlayerLimit": False}])[0],
                uuid=uid,
                name=name,
                level=level,
            )
        )
    updates.atomic(file.with_suffix(".json.previous"), json.dumps(ops))
    updates.atomic(file, json.dumps(result, indent=2))


def skin(uid):
    data = network.get(
        "https://sessionserver.mojang.com/session/minecraft/profile/"
        + uuid.UUID(uid).hex
    )
    payload = next(p["value"] for p in data["properties"] if p["name"] == "textures")
    url = json.loads(base64.b64decode(payload))["textures"]["SKIN"]["url"]
    c.check(
        re.fullmatch(r"https?://textures\.minecraft\.net/texture/[0-9a-f]{32,80}", url),
        "Skin unavailable.",
    )
    with network.fetch(url.replace("http://", "https://")) as response:
        return response.read(262144)


def panel(w, layout, n, player, info, confirm):
    from .desktop import combo, row, btn, label, QLineEdit
    from PySide6.QtGui import QPixmap, QPainter
    from PySide6.QtCore import Qt

    layout.addWidget(label("Player records and access", "section"))
    people = roster(n)
    choices = combo([p["name"] for p in people.values()])
    choices.setEditable(True)
    roles = combo(
        [
            "Player",
            "1 · Bypass spawn protection",
            "2 · Gameplay commands",
            "3 · Moderation",
            "4 · Full server operator",
        ]
    )
    face = label("")
    face.setFixedSize(56, 56)
    details = label("No saved players yet.", "hint")

    def selected():
        i = choices.currentIndex()
        if i >= 0 and choices.currentText() == choices.itemText(i):
            return list(people)[i]

    def update(*_):
        uid = selected()
        if not uid:
            return
        record = people[uid]
        name = record["name"]
        player.setText(name if len(name) <= 16 else "")
        face.setText(name[:2].upper())
        stats = (
            read(c.path(n) / "game/world/stats" / (uid + ".json"), {})
            .get("stats", {})
            .get("minecraft:custom", {})
        )
        roles.setCurrentIndex(
            next(
                (
                    int(t[-1])
                    for t in record["tags"]
                    if re.fullmatch("Operator [1-4]", t)
                ),
                0,
            )
        )
        details.setText(
            " · ".join(record["tags"])
            + "\n"
            + uid
            + f"\n{stats.get('minecraft:play_time', 0) // 1200} min played    {stats.get('minecraft:deaths', 0)} deaths"
        )

    def save():
        uid, level = selected(), roles.currentIndex()
        if uid and confirm(
            "Change Minecraft operator access for "
            + choices.currentText()
            + "? Stop Java first."
        ):
            w.work(lambda: role(n, uid, level))

    def show(raw):
        pm = QPixmap()
        if (
            not pm.loadFromData(raw, "PNG")
            or pm.width() != 64
            or pm.height() not in (32, 64)
        ):
            return info("No compatible skin.")
        pic = pm.copy(8, 8, 8, 8)
        painter = QPainter(pic)
        painter.drawPixmap(0, 0, pm.copy(40, 8, 8, 8))
        painter.end()
        face.setPixmap(pic.scaled(56, 56, Qt.KeepAspectRatio, Qt.FastTransformation))

    def load():
        uid = selected()
        if uid and confirm("Request this UUID’s public skin from Mojang?"):
            w.work(lambda: skin(uid), show)

    choices.currentIndexChanged.connect(update)
    update()
    layout.addLayout(row(choices, btn("Load skin", load)))
    layout.addLayout(row(face, details))
    layout.addLayout(row(roles, btn("Save role", save)))
    layout.addWidget(
        label(
            "Minecraft roles apply on next launch. Keep server owner and OS credentials private.",
            "hint",
        )
    )
    ip = QLineEdit()
    ip.setPlaceholderText("IPv4 or IPv6")

    def moderate(action):
        try:
            addr = ipaddress.ip_address(ip.text().strip())
        except ValueError:
            return info("Enter a valid IP address.")
        if addr.is_loopback:
            return info("Blocking the local proxy could lock out every player.")
        if confirm(action + " " + str(addr) + "?"):
            w.work(
                lambda: c.command(n, action + " " + str(addr)),
                lambda _: w.showpage("Console"),
            )

    layout.addLayout(
        row(
            ip,
            btn("Ban IP", lambda: moderate("ban-ip")),
            btn("Pardon IP", lambda: moderate("pardon-ip")),
            btn(
                "IP bans",
                lambda: w.work(
                    lambda: c.command(n, "banlist ips"), lambda _: w.showpage("Console")
                ),
            ),
        )
    )
