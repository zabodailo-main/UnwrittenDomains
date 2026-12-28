"""Interactive tile and entity inspection view."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.actions import look_at, terrain_map
from udom.engine.entities import Entity
from udom.engine.fov import has_line_of_sight
from udom.gm.illustrator import _template_subject
from udom.gods.pantheon import altar_god_for_pos, is_altar_shattered
from udom.rules.api import chebyshev
from udom.ui.screen import Screen
from udom.ui.views.map import render_map
from udom.ui.views.status import format_hint_bar, render_status

if TYPE_CHECKING:
    from udom.engine.game import GameState

_NOTABLE_TARGET_TILES: frozenset[str] = frozenset(
    {"altar", "stairs_down", "stairs_up", "dungeon_entrance", "town_gate", "lava"}
)
_LOOK_ART_TILES: frozenset[str] = _NOTABLE_TARGET_TILES | frozenset(
    {"forest", "mountain", "swamp", "water"}
)


def look_targets(state: GameState, rules_def: dict[str, Any]) -> list[tuple[int, int]]:
    """Return visible interesting coordinates ordered by priority then distance."""
    _ = rules_def
    lvl = state.current_level()
    player = state.player()
    if player.pos is None:
        return []
    px, py = player.pos[1], player.pos[2]
    scored: dict[tuple[int, int], tuple[int, int]] = {}

    def _mark(pos: tuple[int, int], prio: int) -> None:
        if pos == (px, py) or pos not in lvl.visible:
            return
        dist = chebyshev((px, py), pos)
        cur = scored.get(pos)
        if cur is None or (prio, dist) < cur:
            scored[pos] = (prio, dist)

    for actor in state.entities.actors_on(lvl.id):
        if actor.id == player.id or actor.pos is None:
            continue
        peaceful = actor.faction == "peaceful" or "npc" in actor.tags or "merchant" in actor.tags
        _mark((actor.pos[1], actor.pos[2]), 1 if peaceful else 0)

    for it in state.entities.items_on(lvl.id):
        if it.pos is not None:
            _mark((it.pos[1], it.pos[2]), 2)

    for pos in lvl.visible:
        if pos == (px, py):
            continue
        tid = lvl.tile_at(pos[0], pos[1])
        if tid in _NOTABLE_TARGET_TILES or lvl.exit_at(pos[0], pos[1]) is not None:
            _mark(pos, 3)

    return [pos for pos, _ in sorted(scored.items(), key=lambda kv: (kv[1][0], kv[1][1], kv[0]))]


def look_subject(
    state: GameState,
    x: int,
    y: int,
    rules_def: dict[str, Any],
) -> tuple[str, str, Entity | None] | None:
    """Return ``(display_name, illustrator_subject, item_or_none)`` at ``(x, y)``."""
    lvl = state.current_level()
    player = state.player()
    if not lvl.in_bounds(x, y):
        return None
    if player.pos is not None and (x, y) == (player.pos[1], player.pos[2]):
        return None
    visible = (x, y) in lvl.visible
    seen = lvl.is_remembered(x, y)
    if not visible and not seen:
        return None

    if visible:
        actor = state.entities.actor_at(lvl.id, x, y)
        if actor is not None and actor.id != player.id:
            tpl = next(
                (t for t in rules_def.get("monster_templates", ()) if t["id"] == actor.template_id),
                None,
            )
            subject = _template_subject(tpl) if tpl is not None else f"{actor.name}: character"
            return actor.name, subject, None
        items = state.entities.at(lvl.id, x, y, kind="item")
        if items:
            it = items[0]
            return it.name, it.name, it

    tid = lvl.tile_at(x, y)
    if tid in _LOOK_ART_TILES:
        if tid == "altar":
            if is_altar_shattered(state.altar_overrides, lvl.id, x, y):
                return "Shattered Altar", "Shattered Altar: ruined stone altar", None
            god = altar_god_for_pos(
                state.pantheon, lvl.id, x, y, overrides=state.altar_overrides
            )
            if god and god.get("name"):
                name = str(god["name"])
                return name, f"{name}: carved stone altar with candles", None
        tdef = next((t for t in rules_def.get("terrain", ()) if t["id"] == tid), {})
        tname = str(tdef.get("name") or tid.replace("_", " ").title())
        return tname, f"{tname}: {tid.replace('_', ' ')}", None
    return None


def format_look_header(
    state: GameState,
    x: int,
    y: int,
    rules_def: dict[str, Any],
    *,
    note: str = "",
) -> str:
    """Format the Look header line with coordinates, distance, LOS, and tile summary."""
    info = look_at(state, x, y, rules_def)
    tag = ""
    lvl = state.current_level()
    player = state.player()
    if player.pos is not None and (x, y) != (player.pos[1], player.pos[2]) and info.get("seen"):
        dist = chebyshev((player.pos[1], player.pos[2]), (x, y))
        los = has_line_of_sight(lvl, (player.pos[1], player.pos[2]), (x, y), terrain_map(rules_def))
        tag = f" [d={dist}, {'LOS' if los else 'blocked'}]"
    header = f"Look ({x},{y}){tag}: {info['summary']}"
    if note:
        header = f"{header} | {note}"
    return header


def render_look(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    cursor: tuple[int, int],
    *,
    hints: str = "",
    note: str = "",
    glyph_mode: str = "ascii",
    theme: str = "default",
) -> str:
    """Render the map with look cursor, tile summary at row 0, and Look hints at bottom."""
    summary = format_look_header(state, cursor[0], cursor[1], rules_def, note=note)
    screen.clear()
    screen.put(0, 0, summary[: screen.width], "yellow", bold=True)
    render_map(
        screen,
        state,
        rules_def,
        cursor=cursor,
        glyph_mode=glyph_mode,
        theme=theme,
        reveal_all=state.god_mode,
    )
    render_status(screen, state, rules_def)
    footer = hints or format_hint_bar(
        ("[t] shoot", "[z] zap", "[Tab] next", "[ESC] done", "[d] draw", "[/] ask GM"),
        screen.width,
    )
    screen.put(0, screen.height - 1, " " * screen.width, "cyan")
    screen.put(0, screen.height - 1, footer[: screen.width], "cyan")
    screen.refresh()
    return summary
