"""Map layout, terrain, connectivity, AI parsing, and edge continuity validators."""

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


def parse_ai_map(
    payload: dict[str, Any],
    *,
    level_id: str,
    kind: str,
    name: str,
    danger: int,
    terrain_defs: Mapping[str, dict[str, Any]],
    expected_size: tuple[int, int] | None = None,
    neighbor_edges: Mapping[str, list[str]] | None = None,
    chunk_coord: tuple[int, int] | None = None,
) -> tuple[Level | None, list[dict[str, Any]], list[str]]:
    """Parse an AI ``level`` or ``overworld_chunk`` payload into a ``Level``."""
    errors: list[str] = []
    rows = payload.get("rows")
    legend = payload.get("legend")
    if not isinstance(rows, list) or not rows or not all(isinstance(r, str) for r in rows):
        return None, [], ["rows must be a non-empty list of strings"]
    if not isinstance(legend, dict) or not legend:
        return None, [], ["legend must be a non-empty object"]

    height = len(rows)
    width = len(rows[0])
    if any(len(r) != width for r in rows):
        return None, [], ["rows have inconsistent widths"]
    if expected_size is not None and (width, height) != expected_size:
        errors.append(f"size {(width, height)} != expected {expected_size}")

    unknown_tids = sorted({str(v) for v in legend.values() if str(v) not in terrain_defs})
    if unknown_tids:
        errors.append(f"legend references unknown terrain ids: {unknown_tids}")

    terrain: list[str] = []
    unmapped: set[str] = set()
    default_floor = "grass" if kind == "overworld_chunk" else "floor"
    fallback_tid = default_floor if default_floor in terrain_defs else next(iter(terrain_defs))
    for row in rows:
        for ch in row:
            if ch not in legend:
                unmapped.add(ch)
                terrain.append(fallback_tid)
            else:
                tid = str(legend[ch])
                terrain.append(tid if tid in terrain_defs else fallback_tid)
    if unmapped:
        errors.append(f"unmapped glyphs in rows: {sorted(unmapped)[:8]}")

    exits = [
        dict(ex)
        for ex in payload.get("exits", payload.get("locations", ()))
        if isinstance(ex, dict) and isinstance(ex.get("pos"), list) and len(ex["pos"]) == 2
    ]
    placements = [dict(p) for p in payload.get("placements", ()) if isinstance(p, dict)]

    level = Level(
        id=level_id,
        kind=kind,  # type: ignore[arg-type]
        name=name,
        danger=danger,
        width=width,
        height=height,
        terrain=terrain,
        exits=exits,
        origin="ai",
        feeling=str(payload.get("feeling", "")),
        chunk_coord=chunk_coord,
    )
    if neighbor_edges:
        errors.extend(check_edge_continuity(level, neighbor_edges, terrain_defs))
    errors.extend(validate_level(level, terrain_defs).errors)
    return level, placements, errors


def check_edge_continuity(
    level: Level,
    neighbor_edges: Mapping[str, list[str]],
    terrain_defs: Mapping[str, dict[str, Any]],
) -> list[str]:
    """Check passability continuity along chunk borders against neighboring edges."""
    errors: list[str] = []
    edge_pairs: list[tuple[str, list[str], list[str]]] = []
    if "north" in neighbor_edges:
        edge_pairs.append(
            ("north", neighbor_edges["north"], [level.tile_at(x, 0) for x in range(level.width)])
        )
    if "south" in neighbor_edges:
        sy = level.height - 1
        edge_pairs.append(
            ("south", neighbor_edges["south"], [level.tile_at(x, sy) for x in range(level.width)])
        )
    if "west" in neighbor_edges:
        edge_pairs.append(
            ("west", neighbor_edges["west"], [level.tile_at(0, y) for y in range(level.height)])
        )
    if "east" in neighbor_edges:
        sx = level.width - 1
        edge_pairs.append(
            ("east", neighbor_edges["east"], [level.tile_at(sx, y) for y in range(level.height)])
        )
    for edge_name, expected, actual in edge_pairs:
        if len(expected) != len(actual):
            errors.append(f"{edge_name} edge length {len(actual)} != neighbor {len(expected)}")
            continue
        mismatches = 0
        for exp_t, act_t in zip(expected, actual, strict=True):
            if exp_t == "road" and act_t != "road":
                mismatches += 1
            elif bool(terrain_defs.get(exp_t, {}).get("passable")) != bool(
                terrain_defs.get(act_t, {}).get("passable")
            ):
                mismatches += 1
        if mismatches > 0:
            errors.append(f"{edge_name} edge has {mismatches} continuity mismatches")
    return errors
