"""Drunkard-walk tunnel generator guaranteeing connected stairs."""

from __future__ import annotations

from typing import Any

from udom.engine.entities import EntityStore
from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.gen.fallback._common import populate_level
from udom.gen.fallback.text import level_feeling


def generate_tunnels(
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
    """Generate winding connected tunnels via drunkard walk."""
    level = Level(
        id=level_id,
        kind="dungeon",
        name=name,
        danger=danger,
        width=width,
        height=height,
        terrain=["cave_wall"] * (width * height),
        origin="fallback",
        feeling=level_feeling("dungeon", rng, rules_def),
        depth=depth,
    )
    target = int(width * height * 0.36)
    x, y = width // 2, height // 2
    carved: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
    steps = 0
    while len(seen) < target and steps < target * 12:
        steps += 1
        if (x, y) not in seen:
            seen.add((x, y))
            carved.append((x, y))
            level.set_tile(x, y, "cave_floor")
        dx, dy = rng.choice(dirs)
        nx, ny = x + dx, y + dy
        if 1 <= nx < width - 1 and 1 <= ny < height - 1:
            x, y = nx, ny

    up_pos = carved[0]
    down_pos = carved[-1]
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
