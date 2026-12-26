"""Symmetric shadowcasting field of view with exact rational slopes.

Based on Albert Ford's symmetric shadowcasting algorithm, with an explicit diagonal
corner check so light never leaks diagonally between two adjacent opaque walls.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from udom.engine.level import Level

_NORTH = 0
_SOUTH = 1
_EAST = 2
_WEST = 3


def _transform(quadrant: int, ox: int, oy: int, depth: int, col: int) -> tuple[int, int]:
    if quadrant == _NORTH:
        return ox + col, oy - depth
    if quadrant == _SOUTH:
        return ox + col, oy + depth
    if quadrant == _EAST:
        return ox + depth, oy + col
    return ox - depth, oy + col


def _slope(depth: int, col: int) -> Fraction:
    return Fraction(2 * col - 1, 2 * depth)


def _round_ties_up(val: Fraction) -> int:
    return (val + Fraction(1, 2)).__floor__()


def _round_ties_down(val: Fraction) -> int:
    return (val - Fraction(1, 2)).__ceil__()


def _is_symmetric(depth: int, start_slope: Fraction, end_slope: Fraction, col: int) -> bool:
    return col >= depth * start_slope and col <= depth * end_slope


def _corner_blocked(
    level: Level,
    ox: int,
    oy: int,
    x: int,
    y: int,
    terrain_defs: Mapping[str, dict[str, Any]],
) -> bool:
    """Return ``True`` when the immediate diagonal corner from origin is pinched shut."""
    dx = x - ox
    dy = y - oy
    if dx == 0 or dy == 0:
        return False
    sx = 1 if dx > 0 else -1
    sy = 1 if dy > 0 else -1
    if abs(dx) == 1 and abs(dy) == 1:
        return not level.is_transparent(ox + sx, oy, terrain_defs) and not level.is_transparent(
            ox, oy + sy, terrain_defs
        )
    return False


def has_line_of_sight(
    level: Level,
    start: tuple[int, int],
    end: tuple[int, int],
    terrain_defs: Mapping[str, dict[str, Any]],
) -> bool:
    """Return ``True`` if a Bresenham line from ``start`` to ``end`` has no opaque blocker."""
    x0, y0 = start
    x1, y1 = end
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x1 > x0 else -1
    sy = 1 if y1 > y0 else -1
    err = dx - dy
    x, y = x0, y0
    while (x, y) != (x1, y1):
        e2 = 2 * err
        prev_x, prev_y = x, y
        moved_x = False
        moved_y = False
        if e2 > -dy:
            err -= dy
            x += sx
            moved_x = True
        if e2 < dx:
            err += dx
            y += sy
            moved_y = True
        if moved_x and moved_y:
            if not level.is_transparent(
                prev_x + sx, prev_y, terrain_defs
            ) and not level.is_transparent(prev_x, prev_y + sy, terrain_defs):
                return False
        if (x, y) == (x1, y1):
            return True
        if not level.is_transparent(x, y, terrain_defs):
            return False
    return True


def compute_fov(
    level: Level,
    origin: tuple[int, int],
    radius: int,
    terrain_defs: Mapping[str, dict[str, Any]],
) -> set[tuple[int, int]]:
    """Compute visible tiles from ``origin`` within ``radius`` using symmetric shadowcasting."""
    ox, oy = origin
    if not level.in_bounds(ox, oy):
        return set()
    visible: set[tuple[int, int]] = {(ox, oy)}
    if radius <= 0:
        return visible
    r_sq = radius * radius

    def _is_wall(tx: int, ty: int) -> bool:
        return not level.is_transparent(tx, ty, terrain_defs)

    def _scan(quadrant: int, depth: int, start_slope: Fraction, end_slope: Fraction) -> None:
        if depth > radius:
            return
        min_col = _round_ties_up(depth * start_slope)
        max_col = _round_ties_down(depth * end_slope)
        prev_wall: bool | None = None

        for col in range(min_col, max_col + 1):
            tx, ty = _transform(quadrant, ox, oy, depth, col)
            if not level.in_bounds(tx, ty):
                wall = True
            else:
                wall = _is_wall(tx, ty)
                dist_sq = (tx - ox) ** 2 + (ty - oy) ** 2
                if (
                    dist_sq <= r_sq
                    and (wall or _is_symmetric(depth, start_slope, end_slope, col))
                    and not _corner_blocked(level, ox, oy, tx, ty, terrain_defs)
                ):
                    visible.add((tx, ty))

            if prev_wall is not None:
                if prev_wall and not wall:
                    start_slope = _slope(depth, col)
                if not prev_wall and wall:
                    _scan(quadrant, depth + 1, start_slope, _slope(depth, col))
            prev_wall = wall

        if prev_wall is False:
            _scan(quadrant, depth + 1, start_slope, end_slope)

    for q in (_NORTH, _SOUTH, _EAST, _WEST):
        _scan(q, 1, Fraction(-1), Fraction(1))

    return visible
