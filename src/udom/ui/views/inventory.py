"""Inventory list and item detail page."""

from __future__ import annotations

import textwrap
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.items import (
    equipment_with,
    food_value,
    format_equip_stat_changes,
    format_item_stats,
    is_ammo_item,
    is_expended_ammo,
    is_launcher,
    is_weapon_ammo,
    item_ammo_type,
    item_hands,
    item_qty,
    item_slot,
    pack_piles,
    pile_qty,
    place_for,
    total_matching_ammo,
)
from udom.engine.recognition import chance, is_unknown, reading_aid, reading_rank
from udom.engine.skills import player_skill_rows, ranged_skill, skill_ranks
from udom.rules.client import RulesInterface, snapshot_entity
from udom.ui.art import art_wait, current_frame, render_art
from udom.ui.cursor_glitter import glitter_frame_index
from udom.ui.keymap import menu_key
from udom.ui.mouse import click_row, hovered_row
from udom.ui.screen import Screen
from udom.ui.views.frame import FrameBox, render_fairy_frame, wait_animated_key
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState

# ``(picture, where it is from)`` for an item. ``None`` while there is no picture.
PictureSource = Callable[[Entity], tuple[dict[str, Any] | None, str]]

# The pane beside the list appears from this width on, and takes at least 2/5 of it.
_PANE_FROM = 90
_PANE_MAX = 72
_PANE_GAP = 3  # The dividing line with an empty column on both sides.

Rect = tuple[int, int, int, int]  # x, y, width, height
# The chat of an item page needs this much room. It stands beside the details if both fit.
_CHAT_MIN_W, _CHAT_MIN_H = 40, 8
_CHAT_BESIDE_FROM = 100


@dataclass(frozen=True)
class ItemPane:
    """What a list needs to show the item under the cursor beside it."""

    rules: RulesInterface
    picture_for: PictureSource | None = None
    art_style: str = "blocks"


PANE_DELAY_S = 0.5  # How long the cursor rests on an item before the pane shows it.


@dataclass
class ListView:
    """What an open list remembers besides its cursor."""

    shown: int  # The row that the pane shows.
    due: float | None = None  # When the pane turns to the row with the cursor.
    first: int = 0  # The first line on screen.
    held: bool = False  # After the mouse was used, the list only scrolls if it has to.

    def pane_row(self, cursor: int) -> int:
        if self.due is None or time.monotonic() >= self.due:
            self.shown, self.due = cursor, None
        return self.shown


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
    "book": (
        "   ________",
        "  /       /|",
        " /_______/ |",
        "|  ____ || |",
        "| |_/\\_||| |",
        "| | \\/ ||| |",
        "| |____||| /",
        "|_______|/",
    ),
    "food": ("   _____", "  /  /  \\", " /  /  / \\", "|  /  /   |", " \\_______/"),
    "tool": ("  ___", " / _ \\", " \\___/", "   |", "   |", "   |_", "   |_"),
    "treasure": ("   ____", "  /____\\", " |  $$  |", " |  $$  |", "  \\____/"),
}

_ABOUT: dict[str, str] = {
    "weapon": "A weapon for close combat. Its damage is rolled for every hit.",
    "bow": "It fires ammo from your pack with 't'. In a melee it is only a clumsy club.",
    "missile": "Ammo stays in your pack and is used by the matching weapon in your hands.",
    "shield": "Worn on the off hand. It takes part of the damage of every hit.",
    "armor": "Worn on the body. It takes part of the damage of every hit.",
    "head": "Worn on the head. It takes part of the damage of every hit.",
    "feet": "Worn on the feet.",
    "ring": "A ring that helps you for as long as you wear it.",
    "amulet": "Worn around the neck. It helps you for as long as you wear it.",
    "potion": "Drink it once. It also takes the edge off your thirst.",
    "drink": "Drink it once. It quenches your thirst.",
    "scroll": "Read it once, and its magic is spent.",
    "book": "Read it once. What it teaches stays with you.",
    "food": "Eat it once. It fills you up and heals a little.",
    "tool": "Walk into a locked door or chest to use one. It breaks if the attempt fails.",
    "treasure": "Open it to add it to your purse.",
}


# Stands for the hero's waterskin, or the water beside the hero, in place of an item id.
WATER_ROW = -1


def _template(item: Entity, rules_def: dict[str, Any]) -> dict[str, Any]:
    templates = rules_def.get("item_templates", ())
    return next((t for t in templates if t["id"] == item.template_id), {})


def _kind(item: Entity, rules_def: dict[str, Any]) -> str:
    """Return the key of an item's icon and description."""
    if "book" in item.tags:
        return "book"
    slot = item_slot(item, rules_def)
    category = str(_template(item, rules_def).get("category", ""))
    if slot in ("head", "feet"):
        return str(slot)
    if slot in ("ranged", "missile") and category == "weapon":
        return "bow"
    if category in _ICONS:
        return category
    by_slot = {"main_hand": "weapon", "off_hand": "shield", "body": "armor", "neck": "amulet"}
    if slot:
        return by_slot.get(slot, "ring" if slot.startswith("ring") else "missile")
    return {"!": "potion", "?": "scroll", "%": "food"}.get(item.glyph, "treasure")


# Sections of the pack: heading, color and the kinds of items in it.
_SECTIONS: tuple[tuple[str, str, frozenset[str]], ...] = (
    ("Weapons", "red", frozenset({"weapon", "bow"})),
    ("Ammo and throwables", "white", frozenset({"missile"})),
    (
        "Apparel",
        "cyan",
        frozenset({"shield", "armor", "head", "feet", "ring", "amulet"}),
    ),
    ("Food and drink", "green", frozenset({"food", "drink"})),
    ("Tools", "yellow", frozenset({"tool"})),
    ("Potions, scrolls and books", "magenta", frozenset({"potion", "scroll", "book"})),
)
_OTHER = ("Other", "yellow")


def _section(item: Entity, rules_def: dict[str, Any]) -> tuple[str, str]:
    kind = _kind(item, rules_def)
    return next(((name, color) for name, color, kinds in _SECTIONS if kind in kinds), _OTHER)


def item_color(item: Entity, rules_def: dict[str, Any], tick: int = 0) -> str:
    """Return the color of an item's section. Unique items shimmer."""
    return _SHIMMER[tick % 4] if item.state.get("unique") else _section(item, rules_def)[1]


EQUIPPED = "Equipped"


def pack_sections(
    state: GameState,
    owner: Entity,
    rules_def: dict[str, Any],
    *,
    item_filter: Callable[[Entity], bool] | None = None,
) -> list[tuple[str, str, list[list[Entity]]]]:
    """Return heading, color and piles of what ``owner`` wears and of each part of the pack."""
    worn, pack = pack_piles(owner, state.entities)
    if item_filter is not None:
        worn = [p for p in worn if item_filter(p[0])]
        pack = [p for p in pack if item_filter(p[0])]
    sections = [(EQUIPPED, "white", worn)]
    placed = [(_section(p[0], rules_def)[0], p) for p in pack]
    for name, color in [*((name, color) for name, color, _ in _SECTIONS), _OTHER]:
        sections.append((name, color, [p for section, p in placed if section == name]))
    return [section for section in sections if section[2]]


# Items stand this far to the right of their section title. The cursor uses the last column.
ITEM_INDENT = 2


def section_lines(
    sections: list[tuple[str, str, list[list[Entity]]]], height: int
) -> list[tuple[str, str] | int]:
    """Return the rows of a list: headings as ``(text, color)``, and items as their index.

    Empty rows part the sections if everything fits into ``height``.
    """
    airy = sum(len(part) for _, _, part in sections) + 2 * len(sections) - 1 <= height
    lines: list[tuple[str, str] | int] = []
    done = 0
    for name, tint, part in sections:
        if lines and airy:
            lines.append(("", tint))
        lines.append((name, tint))
        lines.extend(range(done, done + len(part)))
        done += len(part)
    return lines


def first_line(lines: list[tuple[str, str] | int], at: int, height: int) -> int:
    """Return the first row to show, so that item ``at`` is in the middle where possible."""
    row = lines.index(at) if at in lines else 0
    return max(0, min(row - height // 2, len(lines) - height))


def _held_line(lines: list[tuple[str, str] | int], at: int, height: int, first: int) -> int:
    """Return the first row to show, as near to ``first`` as item ``at`` allows."""
    row = lines.index(at) if at in lines else 0
    top = row - 1 if row and isinstance(lines[row - 1], tuple) and height > 1 else row
    first = max(row - height + 1, min(first, top))
    return max(0, min(first, len(lines) - height))


def draw_scrollbar(screen: Screen, x: int, top: int, height: int, first: int, total: int) -> None:
    """Draw which part of ``total`` rows is on screen. Draws nothing if all of them are."""
    if height < 2 or total <= height:
        return
    size = max(1, min(height - 1, round(height * height / total)))
    # The thumb touches an end only when the list is at that end.
    room, last = height - size, total - height
    at = round(first * room / last)
    if room > 1 and 0 < first < last:
        at = max(1, min(at, room - 1))
    for i in range(height):
        on = at <= i < at + size
        screen.put(x, top + i, "█" if on else "│", "yellow" if on else "grey", dim=not on)


def pack_ids(
    state: GameState,
    rules_def: dict[str, Any],
    *,
    item_filter: Callable[[Entity], bool] | None = None,
) -> list[int]:
    """Return one item id per inventory row, in the order of the rows."""
    sections = pack_sections(state, state.player(), rules_def, item_filter=item_filter)
    return [pile[0].id for _, _, piles in sections for pile in piles]


def render_inventory(
    screen: Screen,
    state: GameState,
    *,
    rules_def: dict[str, Any] | None = None,
    title: str = "Inventory",
    prompt: str = "[ENTER] select  [UP/DOWN] move  [ESC] close",
    cursor: int | None = None,
    tick: int = 0,
    water: str = "",
    item_filter: Callable[[Entity], bool] | None = None,
    empty_text: str = "(Your pack is empty.)",
    note: Callable[[Entity], str] | None = None,
    pane: ItemPane | None = None,
    view: ListView | None = None,
) -> list[int]:
    """Render what is worn, then the pack by section, with identical items on one row.

    Returns one item id per row.

    ``water`` adds a first row for drinking. The cursor is on it at -1.
    ``note`` returns a text to show before an item's stats.
    ``pane`` shows the item under the cursor beside the list if the screen is wide enough.
    With ``view``, it waits until the cursor rests, and the cursor follows the mouse.
    """
    player = state.entities.require(state.player_id)
    box = render_fairy_frame(
        screen, title, tick=tick, motif="tome", accent="yellow", footer=prompt
    )

    rdef = rules_def or {}
    sections = pack_sections(state, player, rdef, item_filter=item_filter)
    piles = [pile for _, _, part in sections for pile in part]
    leads = []
    for pile in piles:
        qty = pile_qty(pile)
        count = f" x{qty}" if qty > 1 else ""
        leads.append(f"{pile[0].glyph} {pile[0].name}{count}")
    pad = max(map(len, leads), default=0)
    beside = pane is not None and box.width >= _PANE_FROM and bool(piles)

    def _row(pile: list[Entity], lead: str, room: int, value: bool = True) -> str:
        """Return an item's row with as much of its stats as fits into ``room``."""

        def _stats(slot: bool, value: bool) -> str:
            stats = format_item_stats(
                pile[0], rules_def=rules_def, include_slot=slot, include_value=value
            )
            return ", ".join(filter(None, (note(pile[0]) if note else "", stats)))

        full, short, bare = _stats(True, value), _stats(True, False), _stats(False, False)
        if pile_qty(pile) > 1 and full != short:
            full += " each"
        choices = [f"{lead:<{pad}}  ({text})" for text in (full, short) if text]
        if beside:
            # The pane has all stats, so the row keeps its column and drops the last ones.
            parts = short.split(", ") if short else []
            cuts = (", ".join(parts[:n]) for n in range(len(parts), 0, -1))
            choices += [f"{lead:<{pad}}  ({text})" for text in cuts]
        else:
            choices += [f"{lead} ({text})" for text in (short, bare) if text]
        return next((c for c in choices if len(c) <= room), lead[:room])

    def _rows(room: int, value: bool = True) -> list[str]:
        return [_row(pile, lead, room, value) for pile, lead in zip(piles, leads, strict=True)]

    drink = f"~ {water}" if water else ""
    # The last column stays empty, so that no row touches the scrollbar.
    room = box.width - ITEM_INDENT - 1
    if beside:
        room = box.width - _PANE_GAP - max(36, box.width * 2 // 5) - ITEM_INDENT
    rows = _rows(room)
    if beside and rows != _rows(10_000):
        # The pane tells the value, so it is left out of all rows rather than of some.
        rows = _rows(room, value=False)
    # As wide as the widest row of the whole list, so that scrolling doesn't move it sideways.
    list_w = max(ITEM_INDENT + max(map(len, (drink[:room], *rows))), 0 if rows else len(empty_text))
    bar_x = box.left + box.width
    pane_w = min(_PANE_MAX, box.width - _PANE_GAP - list_w) if beside else 0
    box = box.centered(list_w + (_PANE_GAP + pane_w if beside else 0))
    top, height, left = box.top, box.height, box.left + ITEM_INDENT
    if beside and pane is not None:
        bar_x = box.left + list_w + 1
        for y in range(top, top + height):
            screen.put(bar_x, y, "│", "grey", dim=True)
        x, bottom = bar_x + 2, top + height
        shown = view.pane_row(cursor or 0) if view is not None else cursor or 0
        if shown == WATER_ROW:
            screen.put(x, top, "Water", "cyan", bold=True)
            draw_art_block(
                screen, None, _ICONS["drink"], "cyan", x, top + 1, pane_w, min(18, height - 1),
                art_style=pane.art_style, note="", tick=tick, pane_bottom=bottom,
            )
        else:
            item = piles[max(0, shown)][0]
            picture, about = pane.picture_for(item) if pane.picture_for else (None, "")
            draw_item_pane(
                screen, state, item, pane.rules, x, top, pane_w, bottom,
                picture=picture, note=about, art_style=pane.art_style, tick=tick,
            )
    if water:
        here = cursor == WATER_ROW
        if cursor is not None:
            click_row(screen, box.left, top, list_w, WATER_ROW - cursor)
        if view is not None:
            screen.clicks.rows.append((box.left, top, list_w, WATER_ROW))
        screen.put(left, top, drink[:room], "cyan", bold=here)
        if here:
            screen.put(left - 1, top, ">*"[tick % 2], "yellow", bold=True)
        top, height = top + 1, height - 1
    if not piles:
        screen.put(box.left, top, empty_text[: box.width], "grey")

    lines = section_lines(sections, height)
    at = max(0, cursor or 0)
    first = first_line(lines, at, height)
    if view is not None:
        if view.held:
            first = _held_line(lines, at, height, view.first)
        view.first = first
    draw_scrollbar(screen, bar_x, top, height, first, len(lines))
    for y, entry in enumerate(lines[first : first + height], top):
        if isinstance(entry, tuple):
            screen.put(box.left, y, entry[0][:list_w], entry[1], bold=True)
            continue
        here = entry == cursor
        if cursor is not None:
            click_row(screen, box.left, y, list_w, entry - cursor)
        if view is not None:
            screen.clicks.rows.append((box.left, y, list_w, entry))
        color = item_color(piles[entry][0], rdef, tick)
        screen.put(left, y, rows[entry], color, bold=here)
        if here:
            screen.put(left - 1, y, ">*"[tick % 2], "yellow", bold=True)

    screen.refresh()
    return [pile[0].id for pile in piles]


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
    item_filter: Callable[[Entity], bool] | None = None,
    empty_text: str = "(Your pack is empty.)",
    note: Callable[[Entity], str] | None = None,
    pane: ItemPane | None = None,
) -> tuple[int | None, int]:
    """Let the player choose an item. Returns ``(item_id, tick)``, or ``None`` to close.

    With ``water``, the first row offers a drink, and choosing it returns ``WATER_ROW``.
    """
    ids = pack_ids(state, rules_def, item_filter=item_filter)
    prompt = f"[ENTER] {verb}  [UP/DOWN] move  [ESC] close" if ids else "[any key] close"
    if water:
        prompt = f"[D] drink  {prompt}" if ids else "[D/ENTER] drink  [any key] close"
    first = WATER_ROW if water else 0
    if water and not ids:
        cursor = WATER_ROW
    cursor = max(first, min(cursor, len(ids) - 1))
    view = ListView(shown=cursor)
    live = bool(getattr(screen, "supports_animation", False))
    while True:
        key, tick = wait_animated_key(
            screen,
            lambda t, at=cursor: render_inventory(
                screen,
                state,
                rules_def=rules_def,
                title=title,
                prompt=prompt,
                cursor=at,
                tick=t,
                water=water,
                item_filter=item_filter,
                empty_text=empty_text,
                note=note,
                pane=pane,
                view=view,
            ),
            start_tick=tick,
            due=view.due,
        )
        key, was = menu_key(key), cursor
        if water and (key == "D" or (key == "ENTER" and cursor == WATER_ROW)):
            return WATER_ROW, tick
        if not ids or key in ("ESC", " "):
            return None, tick
        row = hovered_row(key)
        if row is not None:
            cursor, view.held = row, True
        elif key in ("DOWN", "SCROLL_DOWN"):
            cursor += 1
        elif key in ("UP", "SCROLL_UP"):
            cursor -= 1
        elif key == "ENTER":
            return ids[cursor], tick
        cursor = max(first, min(cursor, len(ids) - 1))
        if key.startswith("SCROLL_"):
            view.first += cursor - was  # After the mouse was used, its row stays under it.
        if cursor != was:
            view.due = time.monotonic() + PANE_DELAY_S if live else None


def _comparison(state: GameState, item: Entity, slot: str, rules: RulesInterface) -> str:
    """Tell what putting the item on, or taking it off, does to the hero's numbers."""
    player = state.player()
    worn = dict(player.equipment)
    before = snapshot_entity(player, state.entities)
    try:
        if worn.get(slot) == item.id:
            del player.equipment[slot]
        else:
            player.equipment = equipment_with(player, item, state.entities, rules.define())
        after = snapshot_entity(player, state.entities)
    finally:
        player.equipment = worn
    return format_equip_stat_changes(before, after, rules=rules)


def _weapon_skills(item: Entity, rdef: Mapping[str, Any]) -> dict[str, str]:
    """Return the id of the skill that counts for each way to attack with the item."""
    out: dict[str, str] = {}
    in_hand = item_slot(item, rdef) == "main_hand"
    if in_hand:
        out["Skill"] = "melee"
    thrown = _kind(item, rdef) == "missile" and not is_weapon_ammo(item, rdef)
    if thrown or is_launcher(item, rdef) or (in_hand and "throwable" in item.tags):
        out["Skill when thrown" if in_hand else "Skill"] = ranged_skill(item.tags)
    return out


def _hero_reads(state: GameState) -> int:
    hero = state.player()
    return skill_ranks(hero.state, equipment=hero.equipment, store=state.entities)["reading"]


def _detail_lines(
    state: GameState, item: Entity, rules: RulesInterface, width: int
) -> list[tuple[str, str]]:
    rdef = rules.define()
    player = state.player()
    slot = place_for(item, player.equipment, rdef)
    lines: list[tuple[str, str]] = []

    def _add(text: str, color: str) -> None:
        lines.extend((row, color) for row in textwrap.wrap(text, width) or [""])

    if is_unknown(item):
        percent = chance(state)
        _add("You don't recognize this", "yellow")
        _add("", "white")
        needed = reading_rank(item, rdef)
        if needed and not _hero_reads(state):
            _add("You can't read, so it stays a riddle. A merchant buys it as it is.", "grey")
            if aid := reading_aid(state, needed, rdef):
                _add(aid, "cyan")
        else:
            way = "Put it on" if slot else "Use it"
            _add(f"{way} to find out what it is, or sell it: a merchant knows.", "grey")
            _add(f"Your chance to recognize things: {percent}%. INT and Appraisal raise it, "
                 "and you then look at your pack again.", "grey")
        if item_qty(item) > 1:
            _add(f"Quantity: {item_qty(item)}", "cyan")
        return lines
    if needed := reading_rank(item, rdef):
        rank = _hero_reads(state)
        _add(f"Takes Reading {needed}, yours is {rank}", "cyan" if rank >= needed else "red")
        if rank < needed and (aid := reading_aid(state, needed, rdef)):
            _add(aid, "cyan")
    if item.state.get("unique"):
        _add("Unique: the only one of its kind", "magenta")
    if slot:
        worn = player.equipment.get(slot) == item.id
        place = "ring" if slot.startswith("ring") else slot.replace("_", " ")
        _add(f"{place.capitalize()}{', in use now' if worn else ''}", "cyan")
    hands = item_hands(item, rdef)
    if hands:
        _add("Two-handed: no shield" if hands == 2 else "One-handed: leaves a shield arm", "cyan")
    skills = {row["id"]: row for row in player_skill_rows(player, rdef, state.world_concept)}
    for use, skill in _weapon_skills(item, rdef).items():
        if row := skills.get(skill):
            rank = row["rank"]
            _add(f"{use}: {row['name']}, your rank {rank}", "cyan" if rank else "yellow")
    _add("", "white")
    stats = format_item_stats(item, rules_def=rdef, include_slot=False, include_value=True)
    for part in filter(None, stats.split(", ")):
        if part != f"{hands}H":
            _add(part, "white")
    if item_qty(item) > 1:
        _add(f"Quantity: {item_qty(item)}", "cyan")
    if is_launcher(item, rdef) and item_ammo_type(item, rdef):
        have = total_matching_ammo(player, item, state.entities, rdef)
        _add(f"Ammo available: {have}", "green" if have > 5 else ("yellow" if have > 0 else "red"))
    elif is_ammo_item(item, rdef):
        recov = "Consumed on fire (0% recovery)" if is_expended_ammo(item, rdef) else "Recoverable"
        _add(recov, "grey")
    about = item.state.get("desc") or _template(item, rdef).get("desc")
    _add("", "white")
    kind = _kind(item, rdef)
    fallback = _ABOUT[kind]
    if kind == "missile" and not is_weapon_ammo(item, rdef):
        fallback = "Made for throwing. Ready it with 'e' to throw it with 't' on the map."
    _add(str(about or fallback), "grey")
    if slot:
        stays = equipment_with(player, item, state.entities, rdef).values()
        gone = [i for i in player.equipment.values() if i not in stays]
        names = [e.name for i in gone if (e := state.entities.get(i)) is not None]
        if player.equipment.get(slot) == item.id:
            head = "If you take it off:"
        elif names:
            head = f"Instead of your {' and '.join(names)}:"
        else:
            head = "If you put it on:"
        _add("", "white")
        _add(head, "yellow")
        changes = _comparison(state, item, slot, rules)
        if changes.startswith("Stats unchanged"):
            changes = "Stats unchanged"
        for part in changes.split(", "):
            _add(f"  {part}", "white")
    return lines


def draw_art_block(
    screen: Screen,
    thumb: dict[str, Any] | None,
    fallback_lines: tuple[str, ...],
    fallback_color: str,
    x: int,
    y: int,
    width: int,
    max_h: int,
    *,
    art_style: str,
    note: str,
    tick: int,
    pane_bottom: int,
) -> int:
    """Draw a centered portrait or ASCII fallback inside ``(x, y, width, max_h)``."""
    art_w = max(12, width - 2)
    art_rows = (
        render_art(
            thumb,
            art_w,
            max_h,
            style=art_style,
            frame=current_frame(screen),
            wait=art_wait(screen),
        )
        if thumb is not None
        else ()
    )
    if not art_rows:
        art_rows = tuple(((line, fallback_color),) for line in fallback_lines[:max_h])
    cols = max((sum(len(t) for t, _ in row) for row in art_rows), default=0)
    ax = x + max(0, (width - cols) // 2)
    pad = min(2, max(0, (max_h - len(art_rows)) // 2))
    cur_y = y + pad
    right_edge = x + width
    for row in art_rows:
        if cur_y >= pane_bottom:
            break
        px = ax
        for text, color in row:
            room = right_edge - px
            if room <= 0:
                break
            screen.put(px, cur_y, text[:room], color)
            px += len(text)
        cur_y += 1
    if note and cur_y < pane_bottom - 1:
        dots = "." * (tick % 4) if note.endswith("...") else ""
        shown = (note.removesuffix("...") + dots)[:width]
        nx = x + max(0, (width - len(shown)) // 2)
        screen.put(nx, cur_y, shown, "grey", dim=True)
        cur_y += 1
    return cur_y


def draw_item_pane(
    screen: Screen,
    state: GameState,
    item: Entity,
    rules: RulesInterface,
    x: int,
    top: int,
    width: int,
    bottom: int,
    *,
    picture: dict[str, Any] | None = None,
    note: str = "",
    art_style: str = "blocks",
    tick: int = 0,
) -> None:
    """Draw an item's name, picture and details beside a list, above row ``bottom``."""
    rdef = rules.define()
    height = max(1, bottom - top)
    title_color = item_color(item, rdef, tick) if item.state.get("unique") else item.color
    screen.put(x, top, item.name[:width], title_color, bold=True)
    lines = _detail_lines(state, item, rules, width)
    while lines and not lines[0][0]:
        lines.pop(0)
    detail_reserve = min(len(lines), max(6, height // 2))
    y = draw_art_block(
        screen,
        picture,
        _ICONS[_kind(item, rdef)],
        item.color,
        x,
        top + 1,
        width,
        max(6, min(18, height - 2 - detail_reserve)),
        art_style=art_style,
        note=note,
        tick=tick,
        pane_bottom=bottom,
    )
    if y < bottom - 1:
        y += 1
    for i, (line, color) in enumerate(lines[: max(0, bottom - y)]):
        screen.put(x, y + i, line[:width], color)


def _chat_place(box: FrameBox, x: int, width: int, details: int, focused: bool) -> Rect | None:
    """Return where the chat fits below ``details`` rows of text, or ``None``.

    While the player types, it may cover the details, or the whole page if that is too narrow.
    """
    room = box.height - details - 1
    if width >= _CHAT_MIN_W and room >= _CHAT_MIN_H:
        return x, box.top + details + 1, width, room
    if not focused:
        return None
    if width >= _CHAT_MIN_W:
        return x, box.top, width, box.height
    return box.left, box.top, box.width, box.height


def _main_key(item: Entity, rdef: dict[str, Any]) -> str:
    """Return the key of the obvious thing to do with ``item``, or ``""`` if there is none."""
    if "consumable" in item.tags:
        return "q"
    return "e" if item_slot(item, rdef) else ""


def render_item_detail(
    screen: Screen,
    state: GameState,
    item: Entity,
    rules: RulesInterface,
    *,
    picture: dict[str, Any] | None = None,
    note: str = "",
    art_style: str = "blocks",
    tick: int = 0,
    age: int | None = None,
    flash: bool = False,
    chat: bool = False,
    chatting: bool = False,
) -> Rect | None:
    """Draw one item: picture on the left, everything known about it on the right.

    ``age`` counts the ticks since the page opened and unrolls the picture; ``None`` shows
    all of it. With ``chat``, return the place left for the chat, if there is one, and leave
    the refresh to the caller. ``chatting`` means the player is typing there.
    """
    rdef = rules.define()
    slot = place_for(item, state.player().equipment, rdef)
    worn = bool(slot) and state.player().equipment.get(slot) == item.id
    hints = []
    if slot:
        keys = "[e/j]" if _main_key(item, rdef) == "e" else "[e]"
        hints.append(f"{keys} take off" if worn else f"{keys} put on")
    if "consumable" in item.tags:
        hints.append("[e/q/j] eat" if food_value(item) else "[q/j] use")
    hints.append("[ESC] back")
    if chat:
        hints.append("[/] ask GM")
    hints += ["[t] throw", "[d] drop", "[LEFT/RIGHT] next item"]
    if chatting:
        hints = ["[ENTER] send", "[ESC] back to the item", "[PgUp/PgDn] scroll"]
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
    text_x = box.left + art_w + 2
    text_w = max(1, box.left + box.width - text_x)
    place: Rect | None = None
    if chat and text_w >= _CHAT_BESIDE_FROM:
        right = text_x + text_w
        text_w = min(48, text_w // 3)
        line_x = text_x + text_w + 1
        for y in range(box.top, box.top + box.height):
            screen.put(line_x, y, "|", "grey", dim=True)
        place = (line_x + 2, box.top, right - line_x - 2, box.height)
    lines = _detail_lines(state, item, rules, text_w)
    if chat and place is None:
        place = _chat_place(box, text_x, text_w, len(lines), chatting)
        if place is not None and place[1] == box.top:
            lines = []
        if place is not None and place[0] == box.left:
            return place
    rows = render_art(
        picture,
        art_w,
        art_h,
        style=art_style,
        frame=current_frame(screen),
        wait=art_wait(screen),
    )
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
    for i, (line, color) in enumerate(lines[: box.height]):
        screen.put(text_x, box.top + i, line[:text_w], color)
    if not chat:
        screen.refresh()
    return place


class ItemPage:
    """An item's page while the player talks to the GM on it (a ``ChatPage``)."""

    def __init__(
        self,
        screen: Screen,
        state: GameState,
        item_id: int,
        rules: RulesInterface,
        *,
        picture_for: PictureSource,
        art_style: str = "blocks",
    ) -> None:
        self.item = state.entities.require(item_id)
        self.closed = False
        self._screen, self._state, self._rules = screen, state, rules
        self._picture_for, self._art_style = picture_for, art_style
        self._picture: tuple[dict[str, Any] | None, str] = (None, "")

    def draw(self, *, focused: bool, busy: bool = False) -> Rect:
        # Looking for a picture can add chat messages, which the GM thread does as well.
        if not busy:
            self._picture = self._picture_for(self.item)
        picture, note = self._picture
        place = render_item_detail(
            self._screen,
            self._state,
            self.item,
            self._rules,
            picture=picture,
            note=note,
            art_style=self._art_style,
            tick=glitter_frame_index(self._screen),
            chat=True,
            chatting=True,
        )
        assert place is not None
        return place

    def refresh(self) -> bool:
        """Go on with an identical item if this one is used up. False if there is none."""
        state = self._state
        if self.item.id in state.player().inventory:
            return True
        pack = (state.entities.require(i) for i in pack_ids(state, self._rules.define()))
        twin = next((e for e in pack if e.name == self.item.name), None)
        self.item = twin or self.item
        return twin is not None

    def subject(self) -> dict[str, Any]:
        lines = _detail_lines(self._state, self.item, self._rules, 1000)
        details = "; ".join(text.strip(" .") for text, _ in lines if text.strip())
        return {"id": self.item.id, "name": self.item.name, "details": details.replace(":; ", ": ")}


def run_item_detail(
    screen: Screen,
    state: GameState,
    item_id: int,
    rules: RulesInterface,
    *,
    picture_for: PictureSource,
    art_style: str = "blocks",
    tick: int = 0,
    draw_chat: Callable[[Rect], None] | None = None,
) -> tuple[str, int, int]:
    """Show an item until the player leaves or picks an action.

    Returns ``(key, item_id, tick)``. The key is ``e``, ``q``, ``t`` or ``d``, or ``""`` to
    go back. ENTER and ``j`` stand for the obvious one. With ``draw_chat``, which
    draws the GM chat, it can also be ``/`` to type there.
    """
    ids = pack_ids(state, rules.define())
    moves = {"RIGHT": 1, "DOWN": 1, "LEFT": -1, "UP": -1, "SCROLL_DOWN": 1, "SCROLL_UP": -1}
    animated = bool(getattr(screen, "supports_animation", False))
    while True:
        item = state.entities.require(item_id)
        opened = tick

        def _draw(t: int, item: Entity = item, opened: int = opened) -> None:
            picture, note = picture_for(item)
            place = render_item_detail(
                screen,
                state,
                item,
                rules,
                picture=picture,
                note=note,
                art_style=art_style,
                tick=t,
                age=t - opened if animated else None,
                chat=draw_chat is not None,
            )
            if draw_chat is not None:
                if place is not None:
                    draw_chat(place)
                screen.refresh()

        key, tick = wait_animated_key(screen, _draw, tick_ms=160, start_tick=tick)
        key = menu_key(key)
        if key == "ENTER":
            return _main_key(item, rules.define()), item_id, tick
        if key in ("ESC", " ", "i"):
            return "", item_id, tick
        if key == "e" and food_value(item):
            return "q", item_id, tick
        if key in ("/", "\t") and draw_chat is not None:
            return "/", item_id, tick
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
    art_style: str = "blocks",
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
