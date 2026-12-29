"""Seamless noise-based overworld chunk generator."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Collection
from typing import Any

from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.gen.fallback.names import dungeon_name, region_name, themed_place, town_name
from udom.gen.fallback.text import level_feeling


def _hash_noise(seed: int, wx: int, wy: int) -> float:
    raw = hashlib.blake2b(f"{seed}:{wx}:{wy}".encode(), digest_size=8).digest()
    return int.from_bytes(raw, "big") / float(1 << 64)


def _smooth_noise(seed: int, wx: int, wy: int, scale: float) -> float:
    sx = wx / scale
    sy = wy / scale
    x0 = math.floor(sx)
    y0 = math.floor(sy)
    fx = sx - x0
    fy = sy - y0
    # Smoothstep.
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)
    v00 = _hash_noise(seed, x0, y0)
    v10 = _hash_noise(seed, x0 + 1, y0)
    v01 = _hash_noise(seed, x0, y0 + 1)
    v11 = _hash_noise(seed, x0 + 1, y0 + 1)
    a = v00 + (v10 - v00) * ux
    b = v01 + (v11 - v01) * ux
    return a + (b - a) * uy


def _biome_for(elev: float, moist: float) -> str:
    if elev < 0.22:
        return "water"
    if elev > 0.80:
        return "mountain"
    if elev > 0.64:
        return "hills"
    if moist < 0.30:
        return "sand"
    if moist > 0.72:
        return "swamp"
    if moist > 0.50:
        return "forest"
    return "grass"


def generate_overworld_chunk(
    world_seed: int,
    cx: int,
    cy: int,
    rules_def: dict[str, Any],
    *,
    width: int = 64,
    height: int = 32,
    taken: Collection[str] = (),
) -> Level:
    """Generate a seamless overworld chunk at chunk coords ``(cx, cy)``.

    Its town and dungeon get none of the names in ``taken``.
    """
    chunk_seed = int.from_bytes(
        hashlib.sha256(f"{world_seed}:ow:{cx},{cy}".encode()).digest()[:8], "big"
    )
    rng = Rng(chunk_seed)
    dist = abs(cx) + abs(cy)
    danger = max(1, 1 + dist)
    level_id = f"ow:{cx},{cy}"
    name = themed_place(rules_def, "regions", cx, cy) or (
        "Starting Reach" if (cx, cy) == (0, 0) else region_name(rng)
    )

    def _town() -> str:
        name = themed_place(rules_def, "towns", cx, cy, taken) or town_name(rng)
        while name in taken:
            name = town_name(rng)
        return name

    def _dungeon() -> str:
        name = themed_place(rules_def, "dungeons", cx, cy, taken) or dungeon_name(rng)
        while name in taken:
            name = dungeon_name(rng)
        return name

    terrain: list[str] = []
    for y in range(height):
        wy = cy * height + y
        for x in range(width):
            wx = cx * width + x
            elev = (
                _smooth_noise(world_seed + 17, wx, wy, 14.0) * 0.7
                + _smooth_noise(world_seed + 31, wx, wy, 5.0) * 0.3
            )
            moist = _smooth_noise(world_seed + 97, wx, wy, 12.0)
            terrain.append(_biome_for(elev, moist))

    level = Level(
        id=level_id,
        kind="overworld_chunk",
        name=name,
        danger=danger,
        width=width,
        height=height,
        terrain=terrain,
        origin="fallback",
        feeling=level_feeling("overworld_chunk", rng, rules_def),
        chunk_coord=(cx, cy),
    )

    # Guarantee navigable cross-roads connecting all 4 borders seamlessly.
    mid_y = height // 2
    mid_x = width // 2
    for x in range(width):
        level.set_tile(x, mid_y, "road")
    for y in range(height):
        level.set_tile(mid_x, y, "road")

    if (cx, cy) == (0, 0):
        t_pos = (mid_x - 8, mid_y)
        d_pos = (mid_x + 10, mid_y)
        level.set_tile(t_pos[0], t_pos[1], "town_gate")
        level.set_tile(d_pos[0], d_pos[1], "dungeon_entrance")
        level.exits.append(
            {"pos": list(t_pos), "kind": "enter", "loc_kind": "town", "name": _town()}
        )
        level.exits.append(
            {"pos": list(d_pos), "kind": "enter", "loc_kind": "dungeon", "name": _dungeon()}
        )
        level.set_tile(mid_x + 3, mid_y - 3, "altar")
    else:
        if rng.randint(1, 3) == 1:
            t_pos = (mid_x - rng.randint(4, 12), mid_y)
            level.set_tile(t_pos[0], t_pos[1], "town_gate")
            level.exits.append(
                {"pos": list(t_pos), "kind": "enter", "loc_kind": "town", "name": _town()}
            )
        if rng.randint(1, 2) == 1:
            d_pos = (mid_x + rng.randint(4, 12), mid_y)
            level.set_tile(d_pos[0], d_pos[1], "dungeon_entrance")
            level.exits.append(
                {
                    "pos": list(d_pos),
                    "kind": "enter",
                    "loc_kind": "dungeon",
                    "name": _dungeon(),
                }
            )
        if rng.randint(1, 4) == 1:
            level.set_tile(mid_x + 2, mid_y + 2, "altar")

    return level
