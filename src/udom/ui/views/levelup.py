"""Interactive level-up stat/skill picker and Character & Skills Sheet ('@')."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.skills import (
    MAX_SKILL_RANK,
    pending_points,
    player_skill_rows,
    spend_skill_point,
    spend_stat_point,
    trainable_stats,
)
from udom.rules.client import RulesInterface, snapshot_entity
from udom.ui.screen import Screen

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_levelup_stat_step(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
) -> list[dict[str, Any]]:
    """Render core stat selection screen from ``trainable_stats(rules_def)``."""
    player = state.player()
    stat_pts, skill_pts = pending_points(player)
    stats = trainable_stats(rules_def)
    screen.clear()
    lvl = int(player.stats.get("level", 1))
    screen.put(2, 0, f"=== Level {lvl} — Raise an Attribute ===", "yellow", bold=True)
    screen.put(
        2,
        1,
        f"Points remaining: {stat_pts} stat, {skill_pts} skill",
        "cyan",
    )
    for idx, sd in enumerate(stats[:26]):
        ch = chr(ord("a") + idx)
        sid = str(sd["id"])
        val = int(round(player.stats.get(sid, 0.0)))
        name = str(sd.get("name", sid))
        abbr = str(sd.get("abbr", sid.upper()))
        screen.put(4, 3 + idx, f"{ch}) {abbr:<4} {name:<16} {val}", "white")
    screen.put(0, screen.height - 1, "[a-z] raise stat  [ESC] decide later", "cyan")
    screen.refresh()
    return stats[:26]


def render_levelup_skill_step(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Render dynamic skillset picker screen (trained skills first)."""
    player = state.player()
    stat_pts, skill_pts = pending_points(player)
    rows = player_skill_rows(player, rules_def, state.world_concept)
    screen.clear()
    lvl = int(player.stats.get("level", 1))
    screen.put(2, 0, f"=== Level {lvl} — Train a Skill ===", "yellow", bold=True)
    screen.put(
        2,
        1,
        f"Points remaining: {stat_pts} stat, {skill_pts} skill  "
        f"(world & character skills included)",
        "cyan",
    )
    page_size = max(1, min(26, screen.height - 6))
    start = max(0, min(offset, max(0, len(rows) - 1)))
    visible = rows[start : start + page_size]
    for idx, sk in enumerate(visible):
        ch = chr(ord("a") + idx)
        rank = int(sk["rank"])
        gov = str(sk["governing_stat"]).upper()
        desc = f" — {sk['desc']}" if sk.get("desc") else ""
        line = f"{ch}) {sk['name']:<18} [{rank}/{MAX_SKILL_RANK}] ({gov}){desc}"
        color = "white" if rank > 0 else "grey"
        screen.put(2, 3 + idx, line[: screen.width - 4], color, bold=(rank > 0))
    hint = "[a-z] train skill  [UP/DOWN] scroll  [ESC] decide later"
    screen.put(0, screen.height - 1, hint[: screen.width], "cyan")
    screen.refresh()
    return visible


def run_levelup_picker(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
) -> None:
    """Interactively spend pending stat and skill points; ``ESC`` defers remaining points."""
    player = state.player()
    while True:
        stat_pts, _ = pending_points(player)
        if stat_pts <= 0:
            break
        stats = render_levelup_stat_step(screen, state, rules_def)
        if not stats:
            break
        key = screen.get_key()
        if key == "ESC":
            return
        if len(key) == 1 and "a" <= key <= "z":
            idx = ord(key) - ord("a")
            if 0 <= idx < len(stats):
                spend_stat_point(state, str(stats[idx]["id"]), rules_def)

    offset = 0
    while True:
        _, skill_pts = pending_points(player)
        if skill_pts <= 0:
            break
        rows = player_skill_rows(player, rules_def, state.world_concept)
        if not rows:
            break
        visible = render_levelup_skill_step(screen, state, rules_def, offset=offset)
        key = screen.get_key()
        if key == "ESC":
            return
        if key in ("DOWN", ">", "PGDN") and offset + 1 < len(rows):
            offset += 1
        elif key in ("UP", "<", "PGUP") and offset > 0:
            offset -= 1
        elif len(key) == 1 and "a" <= key <= "z":
            idx = ord(key) - ord("a")
            if 0 <= idx < len(visible):
                spend_skill_point(state, str(visible[idx]["id"]), rules_def)


def render_character_sheet(
    screen: Screen,
    state: GameState,
    rules: RulesInterface,
    offset: int = 0,
) -> None:
    """Render the hero's attributes, derived stats, abilities, and dynamic skillset."""
    rdef = rules.define()
    player = state.player()
    snap = snapshot_entity(player, state.entities)
    derived = rules.derive(snap)
    stat_pts, skill_pts = pending_points(player)
    rows = player_skill_rows(player, rdef, state.world_concept)

    lvl = int(player.stats.get("level", 1))
    xp = int(player.stats.get("xp", 0))
    xp_table = list(rdef.get("xp_table", ()))
    next_xp = f"{xp}/{xp_table[lvl]}" if lvl < len(xp_table) else f"{xp} (MAX)"

    screen.clear()
    title = (
        f"=== {player.name} — {state.player_race.title()} {state.player_class.title()} "
        f"(Lv {lvl}, XP {next_xp}) ==="
    )
    screen.put(2, 0, title[: screen.width - 4], "yellow", bold=True)

    # Core trainable stats on row 2.
    stat_chunks = [
        f"{sd.get('abbr', sd['id'][:3].upper())}:{int(round(player.stats.get(sd['id'], 0)))}"
        for sd in trainable_stats(rdef)
    ]
    screen.put(2, 2, " ".join(stat_chunks)[: screen.width - 4], "white", bold=True)

    # Derived combat numbers on row 3.
    drv_line = (
        f"Hit:{derived.get('to_hit', 0)}  Def:{derived.get('defense', 0)}  "
        f"Arm:{derived.get('armor', 0)}  "
        f"Dmg:{derived.get('dmg_min', 0)}-{derived.get('dmg_max', 0)}"
        f"  Spd:{derived.get('speed', 100)}"
    )
    screen.put(2, 3, drv_line[: screen.width - 4], "cyan")

    # Abilities on row 4.
    abilities = ", ".join(str(a) for a in player.state.get("abilities", ())) or "(none)"
    screen.put(2, 4, f"Abilities: {abilities}"[: screen.width - 4], "grey")

    screen.put(2, 6, f"--- Skills ({len(rows)}) ---", "yellow", bold=True)
    page_size = max(1, screen.height - 9)
    start = max(0, min(offset, max(0, len(rows) - 1)))
    for idx, sk in enumerate(rows[start : start + page_size]):
        rank = int(sk["rank"])
        gov = str(sk["governing_stat"]).upper()
        desc = f" — {sk['desc']}" if sk.get("desc") else ""
        line = f"  {sk['name']:<20} [{rank}/{MAX_SKILL_RANK}] ({gov}){desc}"
        screen.put(2, 7 + idx, line[: screen.width - 4], "white" if rank > 0 else "grey")

    if stat_pts > 0 or skill_pts > 0:
        footer = f"[+] spend {stat_pts} stat / {skill_pts} skill pts  [j/k] scroll  [ESC/@] close"
        screen.put(0, screen.height - 1, footer[: screen.width], "yellow", bold=True)
    else:
        screen.put(0, screen.height - 1, "[j/k] scroll  [ESC/@] close", "cyan")
    screen.refresh()


def run_character_sheet(
    screen: Screen,
    state: GameState,
    rules: RulesInterface,
) -> None:
    """Interactive Character & Skills Sheet loop with shortcut to spend pending points."""
    offset = 0
    while True:
        render_character_sheet(screen, state, rules, offset=offset)
        key = screen.get_key()
        if key in ("ESC", "q", "@"):
            return
        if key in ("+", "ENTER"):
            sp, kp = pending_points(state.player())
            if sp > 0 or kp > 0:
                run_levelup_picker(screen, state, rules.define())
                offset = 0
        elif key in ("j", "DOWN"):
            rows = player_skill_rows(state.player(), rules.define(), state.world_concept)
            if offset + 1 < len(rows):
                offset += 1
        elif key in ("k", "UP") and offset > 0:
            offset -= 1
