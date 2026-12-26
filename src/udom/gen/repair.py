"""Deterministic repair passes for AI-generated maps (M5.3)."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from udom.engine.level import Level
from udom.gen.validators.map import validate_level

REREQUEST_CHANGE_THRESHOLD = 0.15


@dataclass
class RepairResult:
    """Outcome of deterministically repairing a parsed AI ``Level``."""

    ok: bool
    level: Level
    placements: list[dict[str, Any]]
    changed_tiles: int
    total_tiles: int
    change_ratio: float
    needs_rerequest: bool
    errors: list[str]


def _nearest_passable(
    level: Level,
    x: int,
    y: int,
    terrain_defs: Mapping[str, dict[str, Any]],
) -> tuple[int, int]:
    sx = max(0, min(level.width - 1, x))
    sy = max(0, min(level.height - 1, y))
    if level.is_passable(sx, sy, terrain_defs):
        return sx, sy
    seen = {(sx, sy)}
    q: deque[tuple[int, int]] = deque([(sx, sy)])
    while q:
        cx, cy = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = cx + dx, cy + dy
            if not level.in_bounds(nx, ny) or (nx, ny) in seen:
                continue
            if level.is_passable(nx, ny, terrain_defs):
                return nx, ny
            seen.add((nx, ny))
            q.append((nx, ny))
    return sx, sy


def _carve_line(level: Level, a: tuple[int, int], b: tuple[int, int], floor_id: str) -> int:
    changed = 0
    x, y = a
    tx, ty = b
    while x != tx:
        if level.tile_at(x, y) != floor_id:
            level.set_tile(x, y, floor_id)
            changed += 1
        x += 1 if tx > x else -1
    while y != ty:
        if level.tile_at(x, y) != floor_id:
            level.set_tile(x, y, floor_id)
            changed += 1
        y += 1 if ty > y else -1
    if level.tile_at(tx, ty) != floor_id:
        level.set_tile(tx, ty, floor_id)
        changed += 1
    return changed


def _reachable(
    level: Level, start: tuple[int, int], terrain_defs: Mapping[str, dict[str, Any]]
) -> set[tuple[int, int]]:
    seen = {start}
    q: deque[tuple[int, int]] = deque([start])
    while q:
        cx, cy = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = cx + dx, cy + dy
            if (nx, ny) in seen or not level.in_bounds(nx, ny):
                continue
            tid = level.tile_at(nx, ny)
            if tid == "door_closed" or level.is_passable(nx, ny, terrain_defs):
                seen.add((nx, ny))
                q.append((nx, ny))
    return seen


def repair_level(
    level: Level,
    terrain_defs: Mapping[str, dict[str, Any]],
    *,
    placements: list[dict[str, Any]] | None = None,
    neighbor_edges: Mapping[str, list[str]] | None = None,
) -> RepairResult:
    """Repair edges, exit passability, exit connectivity, and entity placements."""
    floor_id = "grass" if level.kind == "overworld_chunk" else "floor"
    if floor_id not in terrain_defs:
        floor_id = next(
            (tid for tid, td in terrain_defs.items() if td.get("passable")),
            next(iter(terrain_defs)),
        )
    changed = 0
    total = max(1, level.width * level.height)

    # 1. Blend neighbor edges for overworld chunks.
    if neighbor_edges:
        if "north" in neighbor_edges:
            for x, tid in enumerate(neighbor_edges["north"][: level.width]):
                if tid == "road" and level.tile_at(x, 0) != "road":
                    level.set_tile(x, 0, "road")
                    changed += 1
                elif terrain_defs.get(tid, {}).get("passable") and not level.is_passable(
                    x, 0, terrain_defs
                ):
                    level.set_tile(x, 0, floor_id)
                    changed += 1
        if "south" in neighbor_edges:
            sy = level.height - 1
            for x, tid in enumerate(neighbor_edges["south"][: level.width]):
                if tid == "road" and level.tile_at(x, sy) != "road":
                    level.set_tile(x, sy, "road")
                    changed += 1
                elif terrain_defs.get(tid, {}).get("passable") and not level.is_passable(
                    x, sy, terrain_defs
                ):
                    level.set_tile(x, sy, floor_id)
                    changed += 1
        if "west" in neighbor_edges:
            for y, tid in enumerate(neighbor_edges["west"][: level.height]):
                if tid == "road" and level.tile_at(0, y) != "road":
                    level.set_tile(0, y, "road")
                    changed += 1
                elif terrain_defs.get(tid, {}).get("passable") and not level.is_passable(
                    0, y, terrain_defs
                ):
                    level.set_tile(0, y, floor_id)
                    changed += 1
        if "east" in neighbor_edges:
            sx = level.width - 1
            for y, tid in enumerate(neighbor_edges["east"][: level.height]):
                if tid == "road" and level.tile_at(sx, y) != "road":
                    level.set_tile(sx, y, "road")
                    changed += 1
                elif terrain_defs.get(tid, {}).get("passable") and not level.is_passable(
                    sx, y, terrain_defs
                ):
                    level.set_tile(sx, y, floor_id)
                    changed += 1

    # 2. Ensure exits are in bounds and passable.
    exit_pts: list[tuple[int, int]] = []
    for ex in level.exits:
        pos = ex.get("pos", [0, 0])
        ex_x = max(0, min(level.width - 1, int(pos[0])))
        ex_y = max(0, min(level.height - 1, int(pos[1])))
        ex["pos"] = [ex_x, ex_y]
        if not level.is_passable(ex_x, ex_y, terrain_defs):
            level.set_tile(ex_x, ex_y, floor_id)
            changed += 1
        exit_pts.append((ex_x, ex_y))

    # 3. Carve minimal corridors connecting unreachable exits.
    if len(exit_pts) >= 2:
        anchor = exit_pts[0]
        reach = _reachable(level, anchor, terrain_defs)
        for pt in exit_pts[1:]:
            if pt not in reach:
                changed += _carve_line(level, anchor, pt, floor_id)
                reach = _reachable(level, anchor, terrain_defs)

    # 4. Move misplaced entity placements onto nearest passable tile.
    repaired_placements: list[dict[str, Any]] = []
    for p in placements or ():
        pos = p.get("pos", [0, 0])
        px, py = _nearest_passable(level, int(pos[0]), int(pos[1]), terrain_defs)
        repaired_placements.append({**p, "pos": [px, py]})

    val = validate_level(level, terrain_defs)
    ratio = changed / total
    if changed > 0:
        level.origin = "repaired"
    return RepairResult(
        ok=val.ok,
        level=level,
        placements=repaired_placements,
        changed_tiles=changed,
        total_tiles=total,
        change_ratio=round(ratio, 4),
        needs_rerequest=ratio > REREQUEST_CHANGE_THRESHOLD,
        errors=val.errors,
    )
