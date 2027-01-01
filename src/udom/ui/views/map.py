"""Scrolling map viewport view."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.level import Level
from udom.gm.quests import pointer
from udom.ui.deco import get_active_deco
from udom.ui.mouse import MapArea
from udom.ui.quest_marker import QuestMarker, marker_tile
from udom.ui.screen import TILE_CURSOR, Cell, Screen
from udom.ui.themes import (
    is_visual_theme,
    map_color_for_theme,
    resolve_terrain_glyph,
    world_colors,
)
from udom.ui.views.status import (
    SideStatus,
    hud_rows,
    render_side_status,
    render_status,
)

if TYPE_CHECKING:
    from udom.engine.game import GameState

_LIT_BOLD_TERRAIN: frozenset[str] = frozenset(
    {
        "wall",
        "cave_wall",
        "door_closed",
        "door_locked",
        "door_open",
        "stairs_down",
        "stairs_up",
        "altar",
    }
)


def render_map(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    top: int = 1,
    left: int = 0,
    view_height: int | None = None,
    view_width: int | None = None,
    cursor: tuple[int, int] | None = None,
    cursor_color: str = "yellow",
    glyph_mode: str = "ascii",
    theme: str = "default",
    reveal_all: bool = False,
    keep_view: tuple[int, int] | None = None,
) -> tuple[int, int]:
    """Render the active level centered on the player. Returns camera ``(cam_x, cam_y)``.

    With a ``cursor``, the camera stays at ``keep_view`` as long as the cursor is in view there.
    """
    below = 1 + hud_rows(screen.height)
    height = view_height if view_height is not None else max(1, screen.height - below)
    width = view_width if view_width is not None else screen.width
    level: Level = state.levels[state.current_level_id]
    player = state.entities.get(state.player_id)
    focus = (
        cursor
        if cursor is not None
        else ((player.pos[1], player.pos[2]) if player and player.pos else (0, 0))
    )
    cam_x = max(0, min(max(0, level.width - width), focus[0] - width // 2))
    cam_y = max(0, min(max(0, level.height - height), focus[1] - height // 2))

    if cursor is not None and keep_view is not None:
        kept_x = max(0, min(max(0, level.width - width), keep_view[0]))
        kept_y = max(0, min(max(0, level.height - height), keep_view[1]))
        if 0 <= cursor[0] - kept_x < width and 0 <= cursor[1] - kept_y < height:
            cam_x, cam_y = kept_x, kept_y

    shown_w, shown_h = min(width, level.width), min(height, level.height)
    screen.clicks.map = MapArea(left, top, shown_w, shown_h, cam_x, cam_y)
    screen.clicks.aiming = cursor is not None
    screen.quest_marker = None
    marker: QuestMarker | None = None
    lead = pointer(state)
    if lead is not None and player is not None and player.pos is not None:
        shown = (cam_x, cam_y, shown_w, shown_h)
        mx, my = marker_tile((player.pos[1], player.pos[2]), *lead, shown)
        marker = QuestMarker(
            left + mx - cam_x,
            top + my - cam_y,
            on_hero=(mx, my) == (player.pos[1], player.pos[2]),
        )

    def _put(x: int, y: int, ch: str, color: str, bold: bool = False, dim: bool = False) -> None:
        screen.put(x, y, ch, color, bold=bold, dim=dim)
        if marker is not None and (x, y) == (marker.x, marker.y):
            marker.under = Cell(ch, color, bold, dim)

    tdefs = {t["id"]: t for t in rules_def.get("terrain", ())}
    map_theme = "classic" if is_visual_theme(theme) else theme
    with world_colors(screen):
        for sy in range(height):
            wy = cam_y + sy
            if wy >= level.height:
                break
            for sx in range(width):
                wx = cam_x + sx
                if wx >= level.width:
                    break
                vis = reveal_all or (wx, wy) in level.visible
                mem = reveal_all or level.is_remembered(wx, wy)
                if not vis and not mem:
                    continue
                tid = level.tile_at(wx, wy)
                td = tdefs.get(tid, {"glyph": "?", "color": "white"})
                glyph = resolve_terrain_glyph(tid, str(td.get("glyph", "?")), glyph_mode)
                col, fbold = map_color_for_theme(str(td.get("color", "white")), map_theme)
                tile_bold = vis and (fbold or tid in _LIT_BOLD_TERRAIN)
                _put(
                    left + sx,
                    top + sy,
                    glyph,
                    col,
                    bold=tile_bold,
                    dim=not vis,
                )

        # Draw ground items (visible only, or all in God Mode).
        for item in state.entities.items_on(level.id):
            if item.pos is None:
                continue
            _, wx, wy = item.pos
            if (
                (reveal_all or (wx, wy) in level.visible)
                and cam_x <= wx < cam_x + width
                and cam_y <= wy < cam_y + height
            ):
                _put(left + wx - cam_x, top + (wy - cam_y), item.glyph, item.color)

        # Draw actors (visible only; player always visible; all in God Mode).
        for actor in state.entities.actors_on(level.id):
            if actor.pos is None:
                continue
            _, wx, wy = actor.pos
            is_player = actor.id == state.player_id
            if (
                (is_player or reveal_all or (wx, wy) in level.visible)
                and cam_x <= wx < cam_x + width
                and cam_y <= wy < cam_y + height
            ):
                _put(
                    left + wx - cam_x,
                    top + (wy - cam_y),
                    actor.glyph,
                    # A lit block, as many walls have the color of the hero.
                    f"cursor:{actor.color}" if is_player else actor.color,
                    bold=is_player,
                )

        if marker is not None:
            marker.draw(screen, state, steady=cursor is not None)
            screen.quest_marker = marker

        if cursor is not None:
            cx, cy = cursor
            if cam_x <= cx < cam_x + width and cam_y <= cy < cam_y + height:
                x, y = left + cx - cam_x, top + cy - cam_y
                screen.put(x, y, TILE_CURSOR, cursor_color, bold=True)

    return cam_x, cam_y


def render_map_and_status(
    screen: Screen,
    state: GameState,
    rules_def: dict[str, Any],
    *,
    side: SideStatus | None,
    top: int,
    height: int,
    tick: int = 0,
    **map_options: Any,
) -> None:
    """Draw the map and the status, which stands left of the map if ``side`` tells where.

    What is in sight and the quest stand right of it, if ``side`` has room for them.
    """
    if side is not None:
        map_options |= {"left": side.map_left, "view_width": side.map_width}
    render_map(screen, state, rules_def, top=top, view_height=height, **map_options)
    if side is not None:
        render_side_status(screen, state, rules_def, side, top=top, rows=height, tick=tick)
        if side.panel_width:
            from udom.ui.views.surroundings import render_surroundings_column

            render_surroundings_column(
                screen,
                state,
                rules_def,
                top=top,
                left=side.panel_left,
                width=side.panel_width,
                rows=height,
                deco=get_active_deco(),
                tick=tick,
            )
    render_status(screen, state, rules_def, tick=tick, bars=side is None)
