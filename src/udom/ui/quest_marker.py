"""The glitter on the map that points to the goal of the current quest."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from udom.ui.cursor_glitter import (
    cursor_glitter_frame,
    glitter_frame_index,
    resolve_cursor_glitter,
)
from udom.ui.screen import Cell, Screen
from udom.ui.themes import world_colors

if TYPE_CHECKING:
    from udom.engine.game import GameState

Rect = tuple[int, int, int, int]  # Left, top, width and height.
_FAINT = frozenset(".:'")  # Too easily taken for the floor.


def marker_tile(hero: tuple[int, int], goal: tuple[int, int], away: bool, rect: Rect) -> tuple[
    int, int
]:
    """Return the tile of ``rect`` that shows where ``goal`` is.

    A goal inside is its own tile. If it is outside, or ``away`` on another map, it is the tile
    where the straight line from the hero leaves ``rect``.
    """
    left, top, width, height = rect
    right, bottom = left + width - 1, top + height - 1
    x, y = goal
    if not away and left <= x <= right and top <= y <= bottom:
        return goal
    dx, dy = x - hero[0], y - hero[1]
    if left <= hero[0] <= right and top <= hero[1] <= bottom and (dx or dy):
        room = [
            (edge - at) / step
            for at, step, edge in (
                (hero[0], dx, right if dx > 0 else left),
                (hero[1], dy, bottom if dy > 0 else top),
            )
            if step
        ]
        x, y = round(hero[0] + dx * min(room)), round(hero[1] + dy * min(room))
    return max(left, min(right, x)), max(top, min(bottom, y))


@dataclass
class QuestMarker:
    """Where the glitter stands on the screen, and what it covers."""

    x: int
    y: int
    under: Cell | None = None
    on_hero: bool = False

    def draw(self, screen: Screen, state: GameState, *, steady: bool = False) -> None:
        """Draw one frame. Where the map shows something, that takes turns with the glitter."""
        with world_colors(screen):
            tick = glitter_frame_index(screen)
            if self.under is not None:
                if self.on_hero:
                    if steady or tick % 4 != 2:
                        under = self.under
                        screen.put(
                            self.x, self.y, under.ch, under.color, bold=under.bold, dim=under.dim
                        )
                        return
                elif not steady and tick % 4 == 3:
                    under = self.under
                    screen.put(
                        self.x, self.y, under.ch, under.color, bold=under.bold, dim=under.dim
                    )
                    return
            spec = resolve_cursor_glitter(state)
            spec["glyphs"] = [g for g in spec["glyphs"] if g not in _FAINT] or ["*", "+"]
            spec["colors"] = [c for c in spec["colors"] if c != "grey"] or ["yellow", "white"]
            glyph, color, _, _ = cursor_glitter_frame(spec, tick)
            screen.put(self.x, self.y, glyph, color, bold=True)
