"""Cellular automata cave generator keeping only the largest connected region."""

from __future__ import annotations

from collections import deque
from typing import Any

from udom.engine.entities import EntityStore
from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.gen.fallback._common import populate_level
from udom.gen.fallback.text import level_feeling


def _largest_component(grid: list[bool], width: int, height: int) -> list[tuple[int, int]]:
    visited: set[tuple[int, int]] = set()
    best: list[tuple[int, int]] = []
    for y in range(1, height - 1):
        for x in range(1, width - 1):
            if not grid[y * width + x] or (x, y) in visited:
                continue
            comp: list[tuple[int, int]] = []
            q: deque[tuple[int, int]] = deque([(x, y)])
            visited.add((x, y))
            while q:
                cx, cy = q.popleft()
                comp.append((cx, cy))
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if (
                        1 <= nx < width - 1
                        and 1 <= ny < height - 1
                        and grid[ny * width + nx]
                        and (nx, ny) not in visited
                    ):
                        visited.add((nx, ny))
                        q.append((nx, ny))
            if len(comp) > len(best):
                best = comp
    return best


def generate_caves(
    level_id: str,
    name: str,
    danger: int,
    rules_def: dict[str, Any],
    store: EntityStore,
    rng: Rng,
    *,
    width: int = 80,
    height: int = 21,
    depth: int = 1,
    populate: bool = True,
) -> tuple[Level, tuple[int, int], tuple[int, int]]:
    """Generate a connected cellular-automata cave level."""
    # True = open floor, False = wall.
    grid = [False] * (width * height)
    for y in range(1, height - 1):
        for x in range(1, width - 1):
            grid[y * width + x] = rng.random() > 0.43

    for _ in range(4):
        nxt = [False] * (width * height)
        for y in range(1, height - 1):
            for x in range(1, width - 1):
                walls = 0
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        if not grid[(y + dy) * width + (x + dx)]:
                            walls += 1
                nxt[y * width + x] = walls < 5
        grid = nxt

    best = _largest_component(grid, width, height)
    if len(best) < 40:
        # Safe fallback cavern center band.
        best = [(x, y) for y in range(4, height - 4) for x in range(6, width - 6)]

    terrain = ["cave_wall"] * (width * height)
    for x, y in best:
        terrain[y * width + x] = "cave_floor"

    level = Level(
        id=level_id,
        kind="dungeon",
        name=name,
        danger=danger,
        width=width,
        height=height,
        terrain=terrain,
        origin="fallback",
        feeling=level_feeling("dungeon", rng, rules_def),
        depth=depth,
    )
    up_pos = best[0]
    down_pos = best[-1]
    level.set_tile(up_pos[0], up_pos[1], "stairs_up")
    level.set_tile(down_pos[0], down_pos[1], "stairs_down")
    level.exits.append({"pos": list(up_pos), "kind": "up", "name": "above"})
    level.exits.append({"pos": list(down_pos), "kind": "down", "name": "deeper"})

    if populate:
        populate_level(
            level,
            store,
            rules_def,
            rng,
            floor_ids={"cave_floor"},
            exclude={up_pos, down_pos},
            monster_count=6 + min(8, danger),
            item_count=5 + min(5, danger // 2),
        )
    return level, up_pos, down_pos
