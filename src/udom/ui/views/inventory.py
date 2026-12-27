"""Inventory list and item detail page."""

from __future__ import annotations

import textwrap
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.items import (
    format_equip_stat_changes,
    format_item_stats,
    item_slot,
)
from udom.rules.client import RulesInterface, snapshot_entity
from udom.ui.art import current_frame, render_art
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState

# ``(picture, where it is from)`` for an item. ``None`` while there is no picture.
PictureSource = Callable[[Entity], tuple[dict[str, Any] | None, str]]

_SHIMMER = ("magenta", "yellow", "cyan", "white")
_FLASH_FRAMES, _FLASH_MS = 6, 90
_REVEAL_ROWS_PER_TICK = 4

_ICONS: dict[str, tuple[str, ...]] = {
    "weapon": ("      /\\", "     / /", "    / /", "   / /", " \\/ /", "  \\/\\", " /  \\"),
    "bow": ("  |\\", "  | \\", "  |  \\", "--+---)->", "  |  /", "  | /", "  |/"),
    "missile": ("      __", "     /_/", "    /", "   /", "  /", "//", "/"),
    "shield": (" _______", "|   |   |", "|---+---|", "|   |   |", " \\  |  /", "  \\_|_/"),
    "armor": (" __   __", "/  \\_/  \\", "\\_|   |_/", "  | + |", "  |   |", "  |___|"),
    "head": ("   ___", "  /   \\", " /_____\\", " | - - |", " |  |  |", "  \\_|_/"),
    "feet": (" __   __", "|  | |  |", "|  | |  |", "|  \\_|  \\_", "|____)____)"),
    "ring": ("   <>", "  /--\\", " /    \\", " \\    /", "  \\__/"),
    "amulet": (" .     .", "  \\   /", "   \\ /", "   /\\", "  <  >", "   \\/"),
    "potion": ("   __", "   ||", "  /  \\", " /~~~~\\", "|      |", " \\____/"),
    "drink": ("   __", "  _||_", " |~~~~|", " |    |", " |    |", " |____|"),
    "scroll": (" _______", "(_______)", " | ~~~ |", " | ~~  |", " | ~~~ |", "(_______)"),
    "food": ("   _____", "  /  /  \\", " /  /  / \\", "|  /  /   |", " \\_______/"),
    "treasure": ("   ____", "  /____\\", " |  $$  |", " |  $$  |", "  \\____/"),
}

_ABOUT: dict[str, str] = {
    "weapon": "A weapon for close combat. Its damage is rolled for every hit.",
    "bow": "A weapon for fighting at a distance. Wield it, or throw or shoot it at a target.",
    "missile": "Made to be thrown or shot at a target you can see.",
    "shield": "Worn on the off hand. It takes part of the damage of every hit.",
    "armor": "Worn on the body. It takes part of the damage of every hit.",
    "head": "Worn on the head. It takes part of the damage of every hit.",
    "feet": "Worn on the feet.",
    "ring": "A ring that helps you for as long as you wear it.",
    "amulet": "Worn around the neck. It helps you for as long as you wear it.",
    "potion": "Drink it once. It also takes the edge off your thirst.",
    "drink": "Drink it once. It quenches your thirst.",
    "scroll": "Read it once, and its magic is spent.",
    "food": "Eat it once. It fills you up and heals a little.",
    "treasure": "Open it to add it to your purse.",
}


# Stands for the hero's waterskin, or the water beside the hero, in place of an item id.
WATER_ROW = -1


def _template(item: Entity, rules_def: dict[str, Any]) -> dict[str, Any]:
    templates = rules_def.get("item_templates", ())
    return next((t for t in templates if t["id"] == item.template_id), {})


def _kind(item: Entity, rules_def: dict[str, Any]) -> str:
    """Return the key of an item's icon and description."""
    slot = item_slot(item, rules_def)
    category = str(_template(item, rules_def).get("category", ""))
    if slot in ("head", "feet"):
        return str(slot)
    if slot == "missile" and category == "weapon":
        return "bow"
    if category in _ICONS:
        return category
    by_slot = {"main_hand": "weapon", "off_hand": "shield", "body": "armor", "neck": "amulet"}
    if slot:
        return by_slot.get(slot, "ring" if slot.startswith("ring") else "missile")
    return {"!": "potion", "?": "scroll", "%": "food"}.get(item.glyph, "treasure")


def render_inventory(
    screen: Screen,
    state: GameState,
    *,
    rules_def: dict[str, Any] | None = None,
    title: str = "Inventory",
    prompt: str = "[letter] select  [ESC] close",
    cursor: int | None = None,
    tick: int = 0,
    water: str = "",
) -> list[int]:
    """Render inventory items with stats and letter hotkeys. Returns ordered item IDs.

    ``water`` adds a first row for drinking. The cursor is on it at -1.
    """
    player = state.entities.require(state.player_id)
    box = render_fairy_frame(
        screen, title, tick=tick, motif="tome", accent="yellow", footer=prompt
    )

    equipped_by_id = {iid: slot for slot, iid in player.equipment.items()}
    item_ids = list(player.inventory)
    top, height = box.top, box.height
    if water:
        here = cursor == WATER_ROW
        screen.put(box.left, top, f"D) ~ {water}"[: box.width], "cyan", bold=here)
        if here:
            screen.put(box.left - 1, top, ">*"[tick % 2], "yellow", bold=True)
        top, height = top + 1, height - 1
    if not item_ids:
        screen.put(box.left, top, "(Your pack is empty.)", "grey")
    else:
        max_w = box.width
        first = max(0, (cursor or 0) - height + 1)
        visible_items: list[tuple[int, int, Any]] = []
        for idx, iid in enumerate(item_ids[first : first + height], first):
            item = state.entities.get(iid)
            if item is not None:
                visible_items.append((idx, iid, item))
        pad = (
            min(
                22,
                max(
                    len(
                        f"{chr(ord('a') + idx) if idx < 26 else str(idx)}) "
                        f"{item.glyph} {item.name}"
                    )
                    for idx, _, item in visible_items
                ),
            )
            if visible_items
            else 22
        )
        for idx, iid, item in visible_items:
            letter = chr(ord("a") + idx) if idx < 26 else str(idx)
            eq_slot = equipped_by_id.get(iid)
            eq_tag = f" [equipped: {eq_slot}]" if eq_slot else ""
            lead = f"{letter}) {item.glyph} {item.name}"
            full_stats = format_item_stats(
                item, rules_def=rules_def, include_slot=True, include_value=True
            )
            short_stats = format_item_stats(
                item, rules_def=rules_def, include_slot=True, include_value=False
            )
            stats_part = f"  ({full_stats})" if full_stats else ""
            line = f"{lead:<{pad}}{stats_part}{eq_tag}"
            if len(line) > max_w and short_stats:
                stats_part = f"  ({short_stats})"
                line = f"{lead:<{pad}}{stats_part}{eq_tag}"
            if len(line) > max_w and short_stats:
                eq_short = " [eq]" if eq_slot else ""
                line = f"{lead:<{pad}}  ({short_stats}){eq_short}"
            if len(line) > max_w and short_stats:
                eq_short = " [eq]" if eq_slot else ""
                line = f"{lead} ({short_stats}){eq_short}"
            if len(line) > max_w:
                eq_short = " [eq]" if eq_slot else ""
                bare = format_item_stats(
                    item, rules_def=rules_def, include_slot=False, include_value=False
                )
                if bare and len(f"{lead} ({bare}){eq_short}") <= max_w:
                    line = f"{lead} ({bare}){eq_short}"
                else:
                    line = f"{lead}{eq_short}"[:max_w]
            y = top + idx - first
            here = idx == cursor
            color = _SHIMMER[tick % 4] if item.state.get("unique") else item.color
            screen.put(box.left, y, line, color, bold=here)
            if here:
                screen.put(box.left - 1, y, ">*"[tick % 2], "yellow", bold=True)

    screen.refresh()
    return item_ids


def pick_item(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    title: str = "Inventory",
    verb: str = "details",
    cursor: int = 0,
    tick: int = 0,
    water: str = "",
) -> tuple[int | None, int]:
    """Let the player choose an item. Returns ``(item_id, tick)``, or ``None`` to close.

    With ``water``, the first row offers a drink, and choosing it returns ``WATER_ROW``.
    """
    ids = state.player().inventory
    prompt = f"[letter/ENTER] {verb}  [UP/DOWN] move  [ESC] close" if ids else "[any key] close"
    if water:
        prompt = f"[D] drink  {prompt}" if ids else "[D/ENTER] drink  [any key] close"
    first = WATER_ROW if water else 0
    if water and not ids:
        cursor = WATER_ROW
    while True:
        cursor = max(first, min(cursor, len(ids) - 1))
        key, tick = wait_animated_key(
            screen,
            lambda t, at=cursor: render_inventory(
                screen, state, rules_def=rules_def, title=title, prompt=prompt, cursor=at, tick=t,
                water=water,
            ),
            start_tick=tick,
        )
        if water and (key == "D" or (key == "ENTER" and cursor == WATER_ROW)):
            return WATER_ROW, tick
        if not ids or key in ("ESC", " "):
            return None, tick
        if key in ("DOWN", "SCROLL_DOWN"):
            cursor += 1
        elif key in ("UP", "SCROLL_UP"):
            cursor -= 1
        elif key == "ENTER":
            return ids[cursor], tick
        elif len(key) == 1 and "a" <= key <= "z" and ord(key) - ord("a") < len(ids):
            return ids[ord(key) - ord("a")], tick


def _comparison(state: GameState, item: Entity, slot: str, rules: RulesInterface) -> str:
    """Tell what putting the item on, or taking it off, does to the hero's numbers."""
    player = state.player()
    worn = dict(player.equipment)
    before = snapshot_entity(player, state.entities)
    try:
        if worn.get(slot) == item.id:
            del player.equipment[slot]
        else:
            player.equipment[slot] = item.id
        after = snapshot_entity(player, state.entities)
    finally:
        player.equipment.clear()
        player.equipment.update(worn)
    return format_equip_stat_changes(before, after, rules=rules)


def _detail_lines(
    state: GameState, item: Entity, rules: RulesInterface, width: int
) -> list[tuple[str, str]]:
    rdef = rules.define()
    player = state.player()
    slot = item_slot(item, rdef)
    lines: list[tuple[str, str]] = []

    def _add(text: str, color: str) -> None:
        lines.extend((row, color) for row in textwrap.wrap(text, width) or [""])

    if item.state.get("unique"):
        _add("Unique: the only one of its kind", "magenta")
    if slot:
        worn = player.equipment.get(slot) == item.id
        place = "ring" if slot.startswith("ring") else slot.replace("_", " ")
        _add(f"{place.capitalize()}{', in use now' if worn else ''}", "cyan")
    _add("", "white")
    stats = format_item_stats(item, rules_def=rdef, include_slot=False, include_value=True)
    for part in filter(None, stats.split(", ")):
        _add(part, "white")
    about = item.state.get("desc") or _template(item, rdef).get("desc")
    _add("", "white")
    _add(str(about or _ABOUT[_kind(item, rdef)]), "grey")
    if slot:
        old = state.entities.get(player.equipment.get(slot, -1))
        if old is None:
            head = "If you put it on:"
        elif old.id == item.id:
            head = "If you take it off:"
        else:
            head = f"Instead of your {old.name}:"
        _add("", "white")
        _add(head, "yellow")
        for part in _comparison(state, item, slot, rules).split(", "):
            _add(f"  {part}", "white")
    return lines


def render_item_detail(
    screen: Screen,
    state: GameState,
    item: Entity,
    rules: RulesInterface,
    *,
    picture: dict[str, Any] | None = None,
    note: str = "",
    art_style: str = "ascii",
    tick: int = 0,
    age: int | None = None,
    flash: bool = False,
) -> None:
    """Draw one item: picture on the left, everything known about it on the right.

    ``age`` counts the ticks since the page opened and unrolls the picture; ``None`` shows
    all of it.
    """
    rdef = rules.define()
    slot = item_slot(item, rdef)
    worn = bool(slot) and state.player().equipment.get(slot) == item.id
    hints = []
    if slot:
        hints.append("[e] take off" if worn else "[e] put on")
    if "consumable" in item.tags:
        hints.append("[q] use")
    hints += ["[ESC] back", "[t] throw", "[d] drop", "[LEFT/RIGHT] next item"]
    unique = bool(item.state.get("unique"))
    box = render_fairy_frame(
        screen,
        item.name,
        tick=tick,
        accent=_SHIMMER[tick % 4] if unique or flash else "yellow",
        footer=format_hint_bar(hints, screen.width),
    )
    art_w = max(16, min(box.width // 2 - 1, 64))
    art_h = max(1, box.height - 1)
    rows = render_art(picture, art_w, art_h, style=art_style, frame=current_frame(screen))
    if not rows:
        rows = tuple(((line, item.color),) for line in _ICONS[_kind(item, rdef)])
    width = max(sum(len(text) for text, _ in row) for row in rows)
    left = box.left + max(0, (art_w - width) // 2)
    top = box.top + max(0, (art_h - len(rows)) // 2)
    shown = len(rows) if age is None else (age + 1) * _REVEAL_ROWS_PER_TICK
    for i, row in enumerate(rows[:shown]):
        x = left
        for text, color in row:
            screen.put(x, top + i, text, _SHIMMER[(tick + i) % 4] if flash else color, bold=flash)
            x += len(text)
    if shown < len(rows):
        screen.put(left, top + shown, "~" * width, "yellow", dim=True)
    if note:
        dots = "." * (tick % 4) if note.endswith("...") else ""
        text = note.removesuffix("...") + dots
        screen.put(box.left, box.top + box.height - 1, text[:art_w], "grey")
    text_x = box.left + art_w + 2
    text_w = max(1, box.left + box.width - text_x)
    for i, (line, color) in enumerate(_detail_lines(state, item, rules, text_w)[: box.height]):
        screen.put(text_x, box.top + i, line[:text_w], color)
    screen.refresh()


def run_item_detail(
    screen: Screen,
    state: GameState,
    item_id: int,
    rules: RulesInterface,
    *,
    picture_for: PictureSource,
    art_style: str = "ascii",
    tick: int = 0,
) -> tuple[str, int, int]:
    """Show an item until the player leaves or picks an action.

    Returns ``(key, item_id, tick)``. The key is ``e``, ``q``, ``t`` or ``d``, or ``""`` to
    go back.
    """
    ids = state.player().inventory
    moves = {"RIGHT": 1, "DOWN": 1, "LEFT": -1, "UP": -1, "SCROLL_DOWN": 1, "SCROLL_UP": -1}
    animated = bool(getattr(screen, "supports_animation", False))
    while True:
        item = state.entities.require(item_id)
        opened = tick

        def _draw(t: int, item: Entity = item, opened: int = opened) -> None:
            picture, note = picture_for(item)
            render_item_detail(
                screen,
                state,
                item,
                rules,
                picture=picture,
                note=note,
                art_style=art_style,
                tick=t,
                age=t - opened if animated else None,
            )

        key, tick = wait_animated_key(screen, _draw, tick_ms=160, start_tick=tick)
        if key in ("ESC", " ", "ENTER", "i"):
            return "", item_id, tick
        if key in moves:
            item_id = ids[(ids.index(item_id) + moves[key]) % len(ids)]
        elif (
            key in ("t", "d")
            or (key == "e" and item_slot(item, rules.define()))
            or (key == "q" and "consumable" in item.tags)
        ):
            return key, item_id, tick


def flash_item(
    screen: Screen,
    state: GameState,
    item_id: int,
    rules: RulesInterface,
    *,
    picture_for: PictureSource,
    art_style: str = "ascii",
) -> None:
    """Make an item glitter for a moment after it was put on or taken off."""
    poll = getattr(screen, "poll_key", None)
    item = state.entities.get(item_id)
    if item is None or not getattr(screen, "supports_animation", False) or not callable(poll):
        return
    picture, _ = picture_for(item)
    for tick in range(_FLASH_FRAMES):
        render_item_detail(
            screen, state, item, rules, picture=picture, art_style=art_style, tick=tick, flash=True
        )
        if poll(_FLASH_MS) is not None:
            return
