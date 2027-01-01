"""Interactive level-up stat/skill picker with live benefits panel and '@' Character Sheet."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.config import DEFAULT_FOV_RADIUS
from udom.engine.needs import NEEDS, SKIN_SIPS, levels, sips, tier
from udom.engine.skills import (
    PINNACLE_RANK,
    describe_skill_benefit,
    describe_stat_benefit,
    gear_attr_bonuses,
    pending_points,
    player_skill_rows,
    rank_tag,
    spend_skill_point,
    spend_stat_point,
    trainable_stats,
)
from udom.gods.religion import compute_divine_effects
from udom.rules.client import RulesInterface, snapshot_entity
from udom.rules.gifts import gift
from udom.ui.art import THUMB_WIDTH, art_size
from udom.ui.keymap import ROW_LETTERS, letter_row, menu_key, row_letter
from udom.ui.mouse import click_row
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.inventory import draw_art_block
from udom.ui.views.status import format_hint_bar, need_color, put_seg

if TYPE_CHECKING:
    from udom.engine.game import GameState

_TEXT_MIN = 76
_PICTURE_MIN = 28
_PICTURE_MAX = THUMB_WIDTH + 2


def _draw_detail_panel(
    screen: Screen,
    title: str,
    summary: str,
    bullets: list[str],
    *,
    x: int,
    y: int,
    width: int,
    height: int,
) -> None:
    if width < 20 or height < 3:
        return
    screen.put(x, y, f"--- {title} ---"[:width], "yellow", bold=True)
    row = y + 1
    limit = y + height
    for line in textwrap.wrap(summary, width=width):
        if row >= limit:
            return
        screen.put(x, row, line, "white")
        row += 1
    texts = [textwrap.wrap(b, width=max(10, width - 2)) for b in bullets]
    if row + sum(map(len, texts)) < limit:
        row += 1
    for wrapped in texts:
        for i, line in enumerate(wrapped):
            if row >= limit:
                return
            prefix = "* " if i == 0 else "  "
            screen.put(x, row, f"{prefix}{line}"[:width], "cyan")
            row += 1


def _compute_panel_layout(
    screen_w: int,
    screen_h: int,
) -> tuple[str, int, int, int, int, int]:
    """Return ``(mode, list_w, detail_x, detail_y, detail_w, detail_h)``."""
    if screen_w >= 100:
        list_w = max(46, int(screen_w * 0.48))
        return "side", list_w, list_w + 3, 3, screen_w - list_w - 4, max(4, screen_h - 5)
    detail_h = min(8, max(5, screen_h // 3)) + (2 if screen_h >= 24 else 0)
    detail_y = max(6, screen_h - 2 - detail_h)
    return "bottom", screen_w - 4, 2, detail_y, screen_w - 4, detail_h


def render_levelup_stat_step(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    selected: int = 0,
) -> list[dict[str, Any]]:
    """Render core attribute selection with live mechanical benefits inspector."""
    player = state.player()
    stat_pts, skill_pts = pending_points(player)
    stats = trainable_stats(rules_def)[: len(ROW_LETTERS)]
    sel = max(0, min(selected, max(0, len(stats) - 1)))

    screen.clear()
    lvl = int(player.stats.get("level", 1))
    screen.put(2, 0, f"=== Level {lvl} — Raise an Attribute ===", "yellow", bold=True)
    screen.put(
        2,
        1,
        f"Points remaining: {stat_pts} stat, {skill_pts} skill  "
        "(Choose an attribute to permanently raise by +1)",
        "cyan",
    )

    mode, list_w, dx, dy, dw, dh = _compute_panel_layout(screen.width, screen.height)
    max_list_rows = max(1, (screen.height - 5) if mode == "side" else (dy - 4))
    for idx, sd in enumerate(stats[:max_list_rows]):
        ch = row_letter(idx)
        sid = str(sd["id"])
        val = int(round(player.stats.get(sid, 0.0)))
        name = str(sd.get("name", sid))
        abbr = str(sd.get("abbr", sid.upper()))
        marker = ">" if idx == sel else " "
        # Two clicks, as a spent point is gone.
        click_row(screen, 2, 3 + idx, list_w, idx - sel)
        line = f"{marker} {ch}) {abbr:<4} {name:<14} {val:>2} -> {val + 1}"
        screen.put(
            2,
            3 + idx,
            line[:list_w],
            "yellow" if idx == sel else "white",
            bold=(idx == sel),
        )

    if mode == "side":
        for row in range(2, screen.height - 2):
            screen.put(list_w + 1, row, "|", "grey", dim=True)

    if stats:
        chosen = stats[sel]
        summary, bullets = describe_stat_benefit(chosen, rules_def, player, state.world_concept)
        _draw_detail_panel(
            screen,
            f"{chosen.get('name', chosen['id'])} Benefits",
            summary,
            bullets,
            x=dx,
            y=dy,
            width=dw,
            height=dh,
        )

    hint = format_hint_bar(
        ("[UP/DN] inspect", "[ENTER/letter] raise attribute", "[ESC] decide later"),
        screen.width,
    )
    screen.put(0, screen.height - 1, hint, "cyan")
    screen.refresh()
    return stats


def render_levelup_skill_step(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    offset: int = 0,
    selected: int = 0,
    rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Render dynamic skillset picker with live meaning & bonus inspector.

    ``rows`` are the skills in the order to show, by default the best ones first.
    """
    player = state.player()
    stat_pts, skill_pts = pending_points(player)
    if rows is None:
        rows = player_skill_rows(player, rules_def, state.world_concept, store=state.entities)
    gear_attrs = gear_attr_bonuses(player.equipment, state.entities)

    screen.clear()
    lvl = int(player.stats.get("level", 1))
    screen.put(2, 0, f"=== Level {lvl} — Train a Skill ===", "yellow", bold=True)
    subtitle = (
        f"Points remaining: {stat_pts} stat, {skill_pts} skill  "
        "(Skills boost combat, defense, vision, healing, speed & checks)"
        if screen.width >= 96
        else f"Points remaining: {stat_pts} stat, {skill_pts} skill  (Passive bonuses + d20 checks)"
    )
    screen.put(2, 1, subtitle[: screen.width - 4], "cyan")

    mode, list_w, dx, dy, dw, dh = _compute_panel_layout(screen.width, screen.height)
    room = (screen.height - 5) if mode == "side" else (dy - 4)
    max_list_rows = max(1, min(len(ROW_LETTERS), room))
    start = max(0, min(offset, max(0, len(rows) - 1)))
    visible = rows[start : start + max_list_rows]
    sel = max(0, min(selected, max(0, len(visible) - 1)))

    for idx, sk in enumerate(visible):
        ch = row_letter(idx)
        rank = int(sk["rank"])
        gov = str(sk["governing_stat"]).lower()
        gov_val = float(player.stats.get(gov, 10.0)) + gear_attrs.get(gov, 0)
        gov_mod = int((gov_val - 10.0) * 0.5)
        cur_b = gov_mod + rank
        done = int(sk.get("base_rank", rank)) >= PINNACLE_RANK
        gain = f"{cur_b:+d}" if done else f"{cur_b:+d}->{cur_b + 1:+d}"
        marker = ">" if idx == sel else " "
        # Two clicks, as a spent point is gone.
        click_row(screen, 2, 3 + idx, list_w, idx - sel)
        line = (
            f"{marker} {ch}) {sk['name']:<17} {rank_tag(sk)} "
            f"[{sk['tag']}] ({gov.upper()} {gain})"
        )
        if idx == sel:
            color, bold = "yellow", True
        elif rank > 0:
            color, bold = "white", True
        else:
            color, bold = "grey", False
        screen.put(2, 3 + idx, line[:list_w], color, bold=bold)

    if mode == "side":
        for row in range(2, screen.height - 2):
            screen.put(list_w + 1, row, "|", "grey", dim=True)

    if visible:
        chosen = visible[sel]
        meaning, bullets = describe_skill_benefit(chosen, player, store=state.entities)
        _draw_detail_panel(
            screen,
            f"{chosen['name']} — Meaning & Benefits",
            meaning,
            bullets,
            x=dx,
            y=dy,
            width=dw,
            height=dh,
        )

    hint = format_hint_bar(
        (
            "[UP/DN] inspect",
            "[ENTER/letter] train skill",
            "[ESC] decide later",
        ),
        screen.width,
    )
    screen.put(0, screen.height - 1, hint, "cyan")
    screen.refresh()
    return visible


def run_levelup_picker(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
) -> None:
    """Interactively spend pending stat and skill points; ``ESC`` defers remaining points."""
    player = state.player()
    stat_sel = 0
    while True:
        stat_pts, _ = pending_points(player)
        if stat_pts <= 0:
            break
        stats = render_levelup_stat_step(screen, state, rules_def, selected=stat_sel)
        if not stats:
            break
        stat_sel = max(0, min(stat_sel, len(stats) - 1))
        key = menu_key(screen.get_key())
        if key == "ESC":
            return
        if key in ("DOWN", "SCROLL_DOWN"):
            stat_sel = (stat_sel + 1) % len(stats)
        elif key in ("UP", "SCROLL_UP"):
            stat_sel = (stat_sel - 1) % len(stats)
        elif key in ("ENTER", " "):
            spend_stat_point(state, str(stats[stat_sel]["id"]), rules_def)
        elif (idx := letter_row(key)) is not None:
            if idx < len(stats):
                stat_sel = idx
                spend_stat_point(state, str(stats[idx]["id"]), rules_def)

    offset = 0
    sel_global = 0
    # The order stays while points are spent, so the cursor and the letters keep their skills.
    order: dict[str, int] = {}
    while True:
        _, skill_pts = pending_points(player)
        if skill_pts <= 0:
            break
        rows = player_skill_rows(player, rules_def, state.world_concept, store=state.entities)
        if not rows:
            break
        order = order or {row["id"]: i for i, row in enumerate(rows)}
        rows.sort(key=lambda row: order[row["id"]])
        sel_global = max(0, min(sel_global, len(rows) - 1))
        mode, _, _, dy, _, _ = _compute_panel_layout(screen.width, screen.height)
        room = (screen.height - 5) if mode == "side" else (dy - 4)
        page_size = max(1, min(len(ROW_LETTERS), room))
        if sel_global < offset:
            offset = sel_global
        elif sel_global >= offset + page_size:
            offset = sel_global - page_size + 1

        visible = render_levelup_skill_step(
            screen,
            state,
            rules_def,
            offset=offset,
            selected=sel_global - offset,
            rows=rows,
        )
        key = menu_key(screen.get_key())
        if key == "ESC":
            return
        if key in ("DOWN", ">", "PGDN", "SCROLL_DOWN"):
            step = page_size if key == "PGDN" else 1
            sel_global = min(len(rows) - 1, sel_global + step)
        elif key in ("UP", "<", "PGUP", "SCROLL_UP"):
            step = page_size if key == "PGUP" else 1
            sel_global = max(0, sel_global - step)
        elif key in ("ENTER", " "):
            chosen_id = str(rows[sel_global]["id"])
            spend_skill_point(state, chosen_id, rules_def)
        elif (idx := letter_row(key)) is not None:
            if idx < len(visible):
                sel_global = offset + idx
                spend_skill_point(state, str(visible[idx]["id"]), rules_def)


def render_character_sheet(
    screen: Screen,
    state: GameState,
    rules: RulesInterface,
    offset: int = 0,
    *,
    tick: int = 0,
    picture: dict[str, Any] | None = None,
    note: str = "",
    can_draw: bool = False,
    art_style: str = "blocks",
) -> None:
    """Render the hero's attributes, derived stats, abilities, and dynamic skillset.

    On a wide screen the hero's picture stands on the right, with ``note`` below it.
    """
    rdef = rules.define()
    player = state.player()
    snap = snapshot_entity(player, state.entities)
    derived = rules.derive(snap)
    stat_pts, skill_pts = pending_points(player)
    rows = player_skill_rows(player, rdef, state.world_concept, store=state.entities)
    gear_attrs = gear_attr_bonuses(player.equipment, state.entities)

    lvl = int(player.stats.get("level", 1))
    xp = int(player.stats.get("xp", 0))
    xp_table = list(rdef.get("xp_table", ()))
    next_xp = f"{xp}/{xp_table[lvl]}" if lvl < len(xp_table) else f"{xp} (MAX)"

    title = (
        f"{player.name} — {state.player_race.title()} {state.player_class.title()} "
        f"(Lv {lvl}, XP {next_xp})"
    )
    hints = ["[UP/DN] scroll", "[ESC/q/@] close"]
    spend = stat_pts > 0 or skill_pts > 0
    if can_draw:
        hints.insert(1, "[p] new picture")
    if picture is not None:
        hints.insert(1, "[v] view")
    if spend:
        hints.insert(0, f"[+] spend {stat_pts} stat / {skill_pts} skill pts")
    render_fairy_frame(
        screen,
        title,
        tick=tick,
        motif="stars",
        accent="yellow",
        footer=format_hint_bar(tuple(hints), screen.width),
        footer_color="yellow" if spend else "cyan",
    )
    skills: list[str] = []
    for sk in rows:
        rank = int(sk["rank"])
        gov = str(sk["governing_stat"]).lower()
        gov_val = float(player.stats.get(gov, 10.0)) + gear_attrs.get(gov, 0)
        bonus = int((gov_val - 10.0) * 0.5) + rank
        desc = f" — {sk['desc']}" if sk.get("desc") else ""
        skills.append(
            f"  {sk['name']:<18} {rank_tag(sk)} [{sk['tag']}] "
            f"({gov.upper()} {bonus:+d}){desc}"
        )
    # The needs take about 76 columns, and on a small screen one column more than the frame.
    width = min(screen.width - 4, max(76, *map(len, skills)))
    room = screen.width - 4
    pane = 0
    if (picture is not None or note) and room - _TEXT_MIN - 2 >= _PICTURE_MIN:
        # Long skill texts give way, but only until the picture has a fair size.
        full = art_size(picture, THUMB_WIDTH, screen.height - 6)[0] + 2
        pane = max(_PICTURE_MIN, min(full, _PICTURE_MAX, room - 2 - width))
        width = min(width, room - 2 - pane)
    left = (screen.width - width - (pane + 2 if pane else 0)) // 2
    right = left + width
    if pane:
        bottom = screen.height - 2
        draw_art_block(
            screen,
            picture,
            (),
            "grey",
            right + 2,
            2,
            pane,
            bottom - 4,
            art_style=art_style,
            note=note,
            tick=tick,
            pane_bottom=bottom,
        )

    # Core trainable stats on row 2.
    stat_chunks: list[str] = []
    for sd in trainable_stats(rdef):
        sid = str(sd["id"])
        val = int(round(player.stats.get(sid, 0)))
        gb = int(gear_attrs.get(sid, 0))
        btxt = f"({gb:+d})" if gb else ""
        stat_chunks.append(f"{sd.get('abbr', sid[:3].upper())}:{val}{btxt}")
    screen.put(left, 2, " ".join(stat_chunks)[: width], "white", bold=True)

    # Derived combat numbers on row 3.
    vis_r = min(16, DEFAULT_FOV_RADIUS + int(derived.get("fov_bonus", 0)) + gift(state, "sight"))
    crit_thr = int(derived.get("crit_threshold", 20))
    crit_txt = f"  Crit:{crit_thr}-20" if crit_thr < 20 else ""
    drv_line = (
        f"Hit:{derived.get('to_hit', 0)}  Def:{derived.get('defense', 0)}  "
        f"Arm:{derived.get('armor', 0)}  "
        f"Dmg:{derived.get('dmg_min', 0)}-{derived.get('dmg_max', 0)}  "
        f"Spd:{derived.get('speed', 100)}  "
        f"Spl:{derived.get('spell_power', 0)}  Vis:{vis_r}{crit_txt}"
    )
    screen.put(left, 3, drv_line[: width], "cyan")

    # Abilities on row 4.
    ability_names = {a["id"]: str(a["name"]) for a in rdef.get("abilities", ())}
    known = player.state.get("abilities", ())
    abilities = ", ".join(ability_names.get(a, str(a)) for a in known) or "(none)"
    screen.put(left, 4, f"Abilities: {abilities}"[: width], "grey")

    # Food, water and sleep as bars, then everything worn.
    x = left
    now = levels(player)
    for need in NEEDS:
        value = now[need.id]
        full = round(value * 8 / 100)
        color = need_color(need.id, value)
        glow = "▓" if tick % 2 and tier(value) >= 2 else "█"
        for text, col in (
            (f"{need.label} {value:.0f} ", "white"),
            (glow * full, color),
            ("░" * (8 - full), "grey"),
        ):
            x = put_seg(screen, x, 5, text, col, max_x=right)
        x += 2
    put_seg(screen, x, 5, f"Skin {sips(player)}/{SKIN_SIPS}", "blue", max_x=right)
    worn = [e.name for e in map(state.entities.get, player.equipment.values()) if e is not None]
    lines = textwrap.wrap("Wearing: " + (", ".join(worn) or "nothing"), width)[:2]
    for i, line in enumerate(lines):
        screen.put(left, 6 + i, line, "white")
    top = 7 + len(lines)
    from udom.engine.items import (
        ammo_type_label,
        is_launcher,
        item_ammo_type,
        item_qty,
        total_matching_ammo,
    )

    eq_r = state.entities.get(player.equipment.get("ranged", -1))
    eq_m = state.entities.get(player.equipment.get("missile", -1))
    if eq_r is not None and is_launcher(eq_r, rdef):
        have = total_matching_ammo(player, eq_r, state.entities, rdef)
        albl = ammo_type_label(item_ammo_type(eq_r, rdef), rdef) or "ammo"
        r_col = "red" if have == 0 else ("yellow" if have <= 5 else "green")
        screen.put(
            left,
            top,
            f"Ranged: {eq_r.name} — {have} {albl}"[: width],
            r_col,
        )
        top += 1
    elif eq_m is not None:
        screen.put(
            left,
            top,
            f"To throw: {eq_m.name} x{item_qty(eq_m)}"[: width],
            "cyan",
        )
        top += 1
    div = compute_divine_effects(state.piety, state.pantheon, state.patron_god_id)
    if div.get("summary") and top < screen.height - 4:
        faith_color = "red" if div.get("wrath_god_id") and not div.get("favor_god_id") else "cyan"
        screen.put(left, top, f"Faith: {div['summary']}"[: width], faith_color)
        top += 1

    screen.put(
        left,
        top,
        f"--- Skills ({len(rows)}) — active passive bonuses & d20 checks ---"[
            : width
        ],
        "yellow",
        bold=True,
    )
    page_size = max(1, screen.height - top - 3)
    start = max(0, min(offset, max(0, len(rows) - 1)))
    shown: list[tuple[str, str]] = []
    for sk, line in zip(rows[start:], skills[start:], strict=True):
        shown.append((line[:width], "white" if int(sk["rank"]) > 0 else "grey"))
        if int(sk.get("base_rank", sk["rank"])) >= PINNACLE_RANK and sk.get("pinnacle"):
            shown += [(f"    {t}", "yellow") for t in textwrap.wrap(sk["pinnacle"], width - 4)]
    for i, (line, color) in enumerate(shown[:page_size]):
        screen.put(left, top + 1 + i, line, color)
    screen.refresh()


def run_character_sheet(
    screen: Screen,
    state: GameState,
    rules: RulesInterface,
    *,
    picture_for: Callable[[], tuple[dict[str, Any] | None, str]] | None = None,
    renew: Callable[[], str] | None = None,
    art_style: str = "blocks",
) -> None:
    """Interactive Character & Skills Sheet loop with shortcut to spend pending points.

    ``picture_for`` returns the hero's picture and a note, and ``renew`` asks for another one.
    """
    offset = 0
    tick = 0
    said = ""
    picture: dict[str, Any] | None = None

    def _draw(t: int) -> None:
        nonlocal picture
        picture, note = picture_for() if picture_for is not None else (None, "")
        render_character_sheet(
            screen,
            state,
            rules,
            offset,
            tick=t,
            picture=picture,
            note=note,
            can_draw=renew is not None,
            art_style=art_style,
        )
        if said:
            screen.put(2, screen.height - 2, said[: screen.width - 4], "yellow")
            screen.refresh()

    while True:
        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        said, key = "", menu_key(key)
        if key in ("ESC", "q", "@"):
            return
        if key in ("+", "ENTER"):
            sp, kp = pending_points(state.player())
            if sp > 0 or kp > 0:
                run_levelup_picker(screen, state, rules.define())
                offset = 0
        elif key == "p" and renew is not None:
            said = renew()
        elif key == "v" and picture is not None:
            from udom.ui.views.gm_chat import view_illustration

            entry = {"art": picture, "text": state.player().name}
            view_illustration(screen, entry, art_style=art_style, back="back")
        elif key in ("DOWN", "SCROLL_DOWN"):
            rows = player_skill_rows(state.player(), rules.define(), state.world_concept)
            if offset + 1 < len(rows):
                offset += 1
        elif key in ("UP", "SCROLL_UP") and offset > 0:
            offset -= 1
