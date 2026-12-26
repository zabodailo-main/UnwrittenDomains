"""Map layout, terrain, connectivity, and entity placement validators."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from udom.engine.entities import Entity
from udom.engine.level import Level


@dataclass
class MapValidationResult:
    """Validation result for a generated ``Level``."""

    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _walkable(level: Level, x: int, y: int, terrain_defs: Mapping[str, dict[str, Any]]) -> bool:
    if not level.in_bounds(x, y):
        return False
    tid = level.tile_at(x, y)
    if tid == "door_closed":
        return True  # Doors can be opened by actors.
    tdef = terrain_defs.get(tid)
    return bool(tdef and tdef.get("passable", False))


def validate_level(
    level: Level,
    terrain_defs: Mapping[str, dict[str, Any]],
    entities: Iterable[Entity] | None = None,
    *,
    min_width: int = 8,
    max_width: int = 128,
    min_height: int = 8,
    max_height: int = 64,
    min_passable_ratio: float = 0.15,
) -> MapValidationResult:
    """Validate size, terrain IDs, walkability, connectivity, exits, and entities."""
    errors: list[str] = []

    if not (min_width <= level.width <= max_width):
        errors.append(f"width {level.width} outside [{min_width}, {max_width}]")
    if not (min_height <= level.height <= max_height):
        errors.append(f"height {level.height} outside [{min_height}, {max_height}]")
    expected = level.width * level.height
    if len(level.terrain) != expected:
        errors.append(f"terrain length {len(level.terrain)} != {expected}")
        return MapValidationResult(errors)

    unknown = sorted({tid for tid in level.terrain if tid not in terrain_defs})
    if unknown:
        errors.append(f"unknown terrain ids: {unknown[:5]}")

    walkable_tiles: list[tuple[int, int]] = [
        (x, y)
        for y in range(level.height)
        for x in range(level.width)
        if _walkable(level, x, y, terrain_defs)
    ]
    ratio = len(walkable_tiles) / max(1, expected)
    if ratio < min_passable_ratio:
        errors.append(f"passable ratio {ratio:.2f} below {min_passable_ratio:.2f}")

    # Validate exits.
    exit_positions: list[tuple[int, int]] = []
    for idx, ex in enumerate(level.exits):
        pos = ex.get("pos")
        if not isinstance(pos, (list, tuple)) or len(pos) != 2:
            errors.append(f"exit[{idx}] has invalid pos: {pos!r}")
            continue
        ex_x, ex_y = int(pos[0]), int(pos[1])
        if not level.in_bounds(ex_x, ex_y):
            errors.append(f"exit[{idx}] out of bounds: ({ex_x}, {ex_y})")
            continue
        if not _walkable(level, ex_x, ex_y, terrain_defs):
            errors.append(f"exit[{idx}] on impassable tile ({ex_x}, {ex_y})")
            continue
        exit_positions.append((ex_x, ex_y))

    # Connectivity between exits (and major passable region).
    if len(exit_positions) >= 2:
        start = exit_positions[0]
        seen: set[tuple[int, int]] = {start}
        queue: deque[tuple[int, int]] = deque([start])
        while queue:
            cx, cy = queue.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (cx + dx, cy + dy)
                if nb not in seen and _walkable(level, nb[0], nb[1], terrain_defs):
                    seen.add(nb)
                    queue.append(nb)
        for pos in exit_positions[1:]:
            if pos not in seen:
                errors.append(f"exit at {pos} unreachable from {start}")

    # Validate entities on this level.
    if entities is not None:
        for ent in entities:
            if ent.pos is None or ent.pos[0] != level.id:
                continue
            ex, ey = ent.pos[1], ent.pos[2]
            if not level.in_bounds(ex, ey):
                errors.append(f"entity {ent.id} ({ent.name}) out of bounds: ({ex}, {ey})")
            elif not _walkable(level, ex, ey, terrain_defs):
                errors.append(f"entity {ent.id} ({ent.name}) on impassable tile ({ex}, {ey})")

    return MapValidationResult(errors)
