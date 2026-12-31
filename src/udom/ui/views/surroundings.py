"""The panel below or right of the map: what is in sight, the quest, the gear.

Everything here comes from the state of the game, so it costs no tokens::

    .. In sight .................. [x] look .... Quest ........... [J] all ..
     Z Barrow Wight    ███░░░    3 NE           Bring the Iron Shield to Tom.
     / Rusty Spear               5 S            Go north-east, about 40 steps.
     > Stairs down               9 W
    .. Supplies .................................. Gear ........... [i] pack ..
     % Bread                       x3           / Iron Sword         Dmg 2-7
"""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING, Any

from udom.engine.items import format_item_stats, pack_piles, pile_qty
from udom.gm import quests
from udom.gm.autopilot import bearing
from udom.rules.api import chebyshev
from udom.ui.deco import WorldDeco
from udom.ui.screen import Screen
from udom.ui.views.console import put_rule, ruler
from udom.ui.views.inventory import item_color, pack_sections
from udom.ui.views.look import look_subject, look_targets
from udom.ui.views.status import _mini_bar, _vital_color, put_seg

if TYPE_CHECKING:
    from udom.engine.game import GameState

# Three rows between two rulers. With fewer rows, the map takes them.
MIN_PANEL_ROWS = 5
# What the upper part keeps before supplies and gear get a part of their own.
_UPPER_ROWS = 6
_MIN_LOWER_ROWS = 3
# From this width on, the parts stand side by side.
_TWO_COLUMNS = 70
_GAP = 2
_BAR = 6
_WAY = 6  # ``12 NE``
_SUPPLIES = ("Food and drink", "Potions, scrolls and books")

# Text, color, and whether it is dim.
_Seg = tuple[str, str, bool]
_Row = list[_Seg]


def _entry(
    glyph: str, color: str, name: str, right: str, width: int, *, bar: _Row | None = None
) -> _Row:
    """Return a row with a glyph, a name, and what stands at the right end."""
    bar_w = sum(len(text) for text, _, _ in bar or ())
    room = max(3, width - 3 - bar_w - len(right))
    if len(name) > room:
        name = name[: room - 2].rstrip() + ".."
    return [
        (glyph[:1] + " ", color, False),
        (name.ljust(room), "white", False),
        *(bar or ()),
        (" " + right, "grey", False),
    ]


def _fit(rows: list[_Row], limit: int) -> list[_Row]:
    """Return the rows, or as many as fit and the number of the others."""
    if len(rows) <= limit:
        return rows
    kept = rows[: max(0, limit - 1)]
    return [*kept, [(f"  and {len(rows) - len(kept)} more", "grey", False)]]


def _in_sight(state: GameState, rules_def: dict[str, Any], width: int, rows: int) -> list[_Row]:
    """Return creatures, then items, then places, each from near to far."""
    level = state.current_level()
    hero = state.player()
    if hero.pos is None:
        return []
    here = hero.pos[1], hero.pos[2]
    terrain = {t["id"]: t for t in rules_def.get("terrain", ())}
    life = str(rules_def.get("life_stat", "hp"))
    out: list[_Row] = []
    for x, y in look_targets(state, rules_def):
        way = bearing(x - here[0], y - here[1]).upper()
        right = f"{chebyshev(here, (x, y))} {way}".rjust(_WAY)
        actor = state.entities.actor_at(level.id, x, y)
        if actor is not None:
            most = max(1.0, float(actor.stats.get(life + "_max", actor.stats.get(life, 1))))
            left = float(actor.stats.get(life, 0)) / most
            bar: _Row = []
            if actor.faction != "peaceful":
                full, empty = _mini_bar(max(left, 1 / _BAR), _BAR)
                bar = [(full, _vital_color("hp", left), False), (empty, "grey", True)]
            out.append(_entry(actor.glyph, actor.color, actor.name, right, width, bar=bar))
            continue
        items = state.entities.at(level.id, x, y, kind="item")
        if items:
            more = f" +{len(items) - 1}" if len(items) > 1 else ""
            name = items[0].name + more
            out.append(_entry(items[0].glyph, items[0].color, name, right, width))
            continue
        tile = terrain.get(level.tile_at(x, y), {})
        exit_ = level.exit_at(x, y) if level.kind == "overworld_chunk" else None
        subject = look_subject(state, x, y, rules_def)
        name = str((exit_ or {}).get("name") or (subject[0] if subject else tile.get("name", "")))
        glyph, color = str(tile.get("glyph", "?")), str(tile.get("color", "cyan"))
        out.append(_entry(glyph, color, name, right, width))
    return _fit(out, rows) or [[("Nothing of note.", "grey", True)]]


def _quest(state: GameState, width: int, rows: int) -> list[_Row]:
    """Return the goal and the next step. If only one of them fits, the step comes first."""
    quest = quests.current_quest(state)
    if quest is None:
        text = "None. People may have work: stand next to them and press j."
        return [[(line, "grey", True)] for line in textwrap.wrap(text, width)][:rows]
    goal = quests.goal(quest)
    parts = [
        [[(line, color, False)] for line in textwrap.wrap(text, width)]
        for text, color in (
            (goal[0].upper() + goal[1:] + ".", "yellow"),
            (quests.next_step(state, quest), "cyan"),
        )
    ]
    if sum(map(len, parts)) > rows:
        parts.reverse()
    return [row for part in parts for row in part][:rows]


def _gear(state: GameState, rules_def: dict[str, Any], width: int, tick: int) -> list[_Row]:
    worn, _ = pack_piles(state.player(), state.entities)
    out: list[_Row] = []
    for (item,) in worn:
        # The name comes first, then as many stats as fit.
        stats, *others = format_item_stats(item, rules_def=rules_def).split(", ")
        for part in others:
            if len(stats) + len(part) + 2 > width - 3 - len(item.name):
                break
            stats += f", {part}"
        out.append(_entry(item.glyph, item_color(item, rules_def, tick), item.name, stats, width))
    return out


def _supplies(state: GameState, rules_def: dict[str, Any], width: int) -> list[_Row]:
    return [
        _entry(pile[0].glyph, color, pile[0].name, f"x{pile_qty(pile)}", width)
        for name, color, piles in pack_sections(state, state.player(), rules_def)
        if name in _SUPPLIES
        for pile in piles
    ]


def _put_rows(screen: Screen, x: int, y: int, rows: list[_Row], width: int) -> None:
    for i, row in enumerate(rows):
        at = x
        for text, color, dim in row:
            at = put_seg(screen, at, y + i, text, color, dim=dim, max_x=x + width)


def render_surroundings_column(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    top: int,
    left: int,
    width: int,
    rows: int,
    deco: WorldDeco | None = None,
    tick: int = 0,
) -> None:
    """Draw the same parts below each other, for the place right of the map.

    The quest comes first, since it changes least. Gear and supplies get the rows at the end.
    """
    if width >= _TWO_COLUMNS:
        render_surroundings(
            screen, state, rules_def,
            top=top, left=left, width=width, rows=rows, deco=deco, tick=tick,
        )
        return
    text_w = width - 2
    quest = _quest(state, text_w, max(1, (rows - 2) // 2))
    spare = rows - len(quest) - 2 - _UPPER_ROWS
    lower: list[tuple[str, str, list[_Row]]] = []
    supplies = _supplies(state, rules_def, text_w)
    gear = _gear(state, rules_def, text_w, tick)
    for label, hint, part, reserved in (
        ("Gear", "[b] pack", gear, min(len(supplies) + 1, spare // 2)),
        ("Supplies", "", supplies, 0),
    ):
        room = min(len(part), spare - reserved - 1)
        if part and room >= min(len(part), _MIN_LOWER_ROWS):
            lower.append((label, hint, _fit(part, room)))
            spare -= room + 1
    sight = rows - len(quest) - 2 - sum(len(part) + 1 for _, _, part in lower)
    y = top
    for label, hint, part, height in (
        ("Quest", "[J] all", quest, len(quest)),
        ("In sight", "[x] look", _in_sight(state, rules_def, text_w, sight), sight),
        *((label, hint, part, len(part)) for label, hint, part in lower),
    ):
        put_rule(screen, left, y, ruler(width, label, hint, deco), deco=deco, god=state.god_mode)
        _put_rows(screen, left + 1, y + 1, part, text_w)
        y += height + 1


def render_surroundings(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    top: int,
    left: int,
    width: int,
    rows: int,
    deco: WorldDeco | None = None,
    tick: int = 0,
) -> None:
    """Draw the panel, ``rows`` high with its ruler. What matters less is left out first."""
    left_w = (width - _GAP) // 2
    right_x = left_w + _GAP
    text_w = width - right_x - 1

    def _part(y: int, labels: tuple[str, str, str, str], *columns: list[_Row]) -> None:
        title = ruler(right_x, labels[0], labels[1], deco)
        title += ruler(width - right_x, labels[2], labels[3], deco)
        put_rule(screen, left, y, title, deco=deco, god=state.god_mode)
        for x, column, column_w in zip(
            (left + 1, left + right_x + 1), columns, (left_w - 1, text_w), strict=True
        ):
            _put_rows(screen, x, y + 1, column, column_w)

    supplies = _supplies(state, rules_def, left_w - 1)
    gear = _gear(state, rules_def, text_w, tick)
    lower = min(max(len(supplies), len(gear)), rows - 1 - _UPPER_ROWS - 1)
    if lower >= _MIN_LOWER_ROWS:
        _part(
            top + rows - lower - 1,
            ("Supplies", "", "Gear", "[b] pack"),
            _fit(supplies, lower),
            _fit(gear, lower),
        )
        rows -= lower + 1
    _part(
        top,
        ("In sight", "[x] look", "Quest", "[J] all"),
        _in_sight(state, rules_def, left_w - 1, rows - 1),
        _quest(state, text_w, rows - 1),
    )
