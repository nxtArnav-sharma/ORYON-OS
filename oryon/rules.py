"""Version-aware game rules, world controls and datapack commands."""

import re

from . import core as c
from . import profiles, vault

LEGACY = {
    "advance_time": "doDaylightCycle",
    "advance_weather": "doWeatherCycle",
    "allow_entering_nether_using_portals": "-",
    "block_drops": "doTileDrops",
    "block_explosion_drop_decay": "blockExplosionDropDecay",
    "command_block_output": "commandBlockOutput",
    "command_blocks_work": "commandBlocksEnabled",
    "drowning_damage": "drowningDamage",
    "elytra_movement_check": "disableElytraMovementCheck",
    "ender_pearls_vanish_on_death": "enderPearlsVanishOnDeath",
    "entity_drops": "doEntityDrops",
    "fall_damage": "fallDamage",
    "fire_damage": "fireDamage",
    "fire_spread_radius_around_player": "doFireTick",
    "forgive_dead_players": "forgiveDeadPlayers",
    "freeze_damage": "freezeDamage",
    "global_sound_events": "globalSoundEvents",
    "immediate_respawn": "doImmediateRespawn",
    "keep_inventory": "keepInventory",
    "lava_source_conversion": "lavaSourceConversion",
    "limited_crafting": "doLimitedCrafting",
    "locator_bar": "locatorBar",
    "log_admin_commands": "logAdminCommands",
    "max_block_modifications": "commandModificationBlockLimit",
    "max_command_forks": "maxCommandForkCount",
    "max_command_sequence_length": "maxCommandChainLength",
    "max_entity_cramming": "maxEntityCramming",
    "max_snow_accumulation_height": "snowAccumulationHeight",
    "mob_drops": "doMobLoot",
    "mob_explosion_drop_decay": "mobExplosionDropDecay",
    "mob_griefing": "mobGriefing",
    "natural_health_regeneration": "naturalRegeneration",
    "player_movement_check": "disablePlayerMovementCheck",
    "players_nether_portal_creative_delay": "playersNetherPortalCreativeDelay",
    "players_nether_portal_default_delay": "playersNetherPortalDefaultDelay",
    "players_sleeping_percentage": "playersSleepingPercentage",
    "projectiles_can_break_blocks": "projectilesCanBreakBlocks",
    "pvp": "-",
    "raids": "disableRaids",
    "random_tick_speed": "randomTickSpeed",
    "reduced_debug_info": "reducedDebugInfo",
    "respawn_radius": "spawnRadius",
    "send_command_feedback": "sendCommandFeedback",
    "show_advancement_messages": "announceAdvancements",
    "show_death_messages": "showDeathMessages",
    "spawn_mobs": "doMobSpawning",
    "spawn_monsters": "-",
    "spawn_patrols": "doPatrolSpawning",
    "spawn_phantoms": "doInsomnia",
    "spawn_wandering_traders": "doTraderSpawning",
    "spawn_wardens": "doWardenSpawning",
    "spawner_blocks_work": "spawnerBlocksEnabled",
    "spectators_generate_chunks": "spectatorsGenerateChunks",
    "spread_vines": "doVinesSpread",
    "tnt_explodes": "tntExplodes",
    "tnt_explosion_drop_decay": "tntExplosionDropDecay",
    "universal_anger": "universalAnger",
    "water_source_conversion": "waterSourceConversion",
}
RULES = tuple(LEGACY)


def modern(version):
    nums = tuple(map(int, re.findall(r"\d+", version)[:3]))
    return nums >= (1, 21, 11) and nums[0] < 100


def rule_list(version):
    if modern(version):
        return ["minecraft:" + k for k in RULES]
    return [x for x in LEGACY.values() if x != "-"]


def command(rule, value=""):
    c.check(
        re.fullmatch(r"[a-zA-Z0-9_:.-]{1,100}", rule)
        and (not value or re.fullmatch(r"true|false|-?\d{1,10}", value)),
        "Enter a game rule and a boolean or integer.",
    )
    return ("gamerule " + rule + " " + value).strip()


@c.exclusive
def manage(name, slot, new):
    c.stopped(name)
    store = c.path(name) / "worlds"
    c.check(
        not store.is_symlink() and slot in profiles.slots(name), "Choose a saved world."
    )
    if new:
        dest = store / new
        c.check(
            re.fullmatch(r"[A-Za-z0-9_-]{1,40}", new)
            and not dest.exists()
            and not dest.is_symlink(),
            "Use a new slot name.",
        )
        (store / slot).rename(dest)
        return "Renamed to " + new
    import shutil

    file = vault._snapshot(name, kind="before-delete")
    shutil.rmtree(store / slot)
    return "Removed slot. Full safety ZIP saved to " + str(file)


@c.exclusive
def queue(name, flag):
    c.stopped(name)
    root = c.path(name)
    c.check(flag in ("bonus", "optimize"), "Unknown launch option.")
    marker = root / flag
    if marker.exists():
        marker.unlink()
        return "Cancelled."
    if flag == "bonus":
        c.check(
            not (root / "game/world/level.dat").exists(),
            "Choose Generate new before setting a bonus chest.",
        )
    else:
        vault._snapshot(name, kind="before-upgrade")
    marker.touch(exist_ok=False)
    return "Queued for next launch."


def panel(w, layout, n, slot, info, confirm):
    from PySide6.QtWidgets import QInputDialog

    from . import level
    from .desktop import QLineEdit, btn, combo, label, row

    root = c.path(n)

    def done(result):
        w.showpage("Worlds")
        info(result)

    def edit(remove=False):
        chosen = slot.currentText()
        if not slot.currentIndex():
            return info("Choose a saved world.")
        if remove:
            if not confirm(
                "Create a verified backup, then delete the saved slot " + chosen + "?"
            ):
                return
            value = ""
        else:
            value, ok = QInputDialog.getText(w.window, "Rename world", "New slot name")
            if not ok or not value:
                return
        w.work(lambda: manage(n, chosen, value), done)

    def toggle(flag):
        if confirm(
            "Toggle this option for the next launch? Optimization takes a backup and can take a long time. Loader support varies."
        ):
            w.work(lambda: queue(n, flag), done)

    layout.addLayout(
        row(
            btn("Rename slot", edit),
            btn("Delete slot", lambda: edit(True)),
            btn(
                ("Cancel " if (root / "optimize").exists() else "") + "Optimize",
                lambda: toggle("optimize"),
            ),
            btn(
                ("Cancel " if (root / "bonus").exists() else "") + "Bonus chest",
                lambda: toggle("bonus"),
            ),
        )
    )

    def send(line):
        w.work(lambda: c.command(n, line), lambda _: w.showpage("Console"))

    layout.addLayout(
        row(
            label("Datapacks and features", "section"),
            None,
            btn("Saved world details…", lambda: level.details(w, n, info, confirm)),
        )
    )
    layout.addLayout(
        row(
            btn("Current seed", lambda: send("seed")),
            btn("Enabled", lambda: send("datapack list enabled")),
            btn("Disabled", lambda: send("datapack list available")),
            btn("New world features", lambda: w.showpage("Options")),
        )
    )
    name = QLineEdit()
    name.setPlaceholderText("Pack identifier, e.g. file/my-pack.zip")

    def pack(toggle):
        key = name.text().strip()
        if not re.fullmatch(r"[\w:./ +_-]{1,160}", key):
            return info("Enter a pack identifier from the list.")
        if confirm(f"{toggle.capitalize()} {key} on the current world?"):
            send(f'datapack {toggle} "{key}"')

    layout.addLayout(
        row(
            name,
            btn("Enable", lambda: pack("enable")),
            btn("Disable", lambda: pack("disable")),
        )
    )
    layout.addWidget(label("Live game rules", "section"))
    version = c.config(n)["version"]
    names = combo(["Namespaced (1.21.11+)", "Classic"])
    names.setCurrentIndex(0 if modern(version) else 1)
    rule = combo(rule_list(version))
    rule.setEditable(True)

    def refresh(i):
        rule.clear()
        rule.addItems(rule_list("1.21.11" if i == 0 else "1.21.1"))

    names.currentIndexChanged.connect(refresh)
    value = combo(["true", "false"])
    value.setEditable(True)

    def run(query):
        try:
            line = command(rule.currentText(), "" if query else value.currentText())
        except ValueError as e:
            return info(e)
        send(line)

    layout.addLayout(row(names, rule))
    layout.addLayout(
        row(
            value,
            btn("Read current", lambda: run(True)),
            btn("Apply", lambda: run(False), "primary"),
        )
    )
    layout.addWidget(
        label(
            "Results open in Console. Rules depend on your Java version. For new worlds, edit initial packs, terrain and seed under Options → Advanced properties.",
            "hint",
        )
    )
