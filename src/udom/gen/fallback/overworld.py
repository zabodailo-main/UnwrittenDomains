"""Seamless noise-based overworld chunk generator."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from udom.engine.level import Level
from udom.engine.rng import Rng, derive_seed
from udom.gen.fallback._common import lay_road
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


@dataclass(frozen=True)
class Land:
    """The shape of a world's land. The defaults are those of worlds with layout 1."""

    sea: float = 0.22
    peaks: float = 0.80
    hills: float = 0.64
    wetter: float = 0.0
    rough: float = 14.0
    patches: float = 12.0


_SEA = {"little": 0.17, "some": 0.27, "much": 0.40}
_PEAKS = {"little": 0.88, "some": 0.76, "much": 0.64}
_CLIMATE = {"dry": -0.24, "mild": 0.0, "wet": 0.18}


def land_for(seed: int, wish: object = None) -> Land:
    """Return the land of a world from its ``land`` wishes; the seed decides the rest."""
    rng = Rng(derive_seed(seed, "land"))
    wishes = wish if isinstance(wish, Mapping) else {}

    def pick(key: str, table: dict[str, float]) -> float:
        rolled = rng.choice(list(table))
        said = wishes.get(key)
        return table[said if isinstance(said, str) and said in table else rolled]

    peaks = pick("mountains", _PEAKS) + rng.random() * 0.04
    return Land(
        sea=pick("water", _SEA) + rng.random() * 0.03,
        peaks=peaks,
        hills=peaks - 0.08 - rng.random() * 0.08,
        wetter=pick("climate", _CLIMATE) + (rng.random() - 0.5) * 0.06,
        rough=9.0 + rng.random() * 13.0,
        patches=8.0 + rng.random() * 12.0,
    )


def _biome_for(elev: float, moist: float, land: Land) -> str:
    if elev < land.sea:
        return "water"
    if elev > land.peaks:
        return "mountain"
    if elev > land.hills:
        return "hills"
    moist += land.wetter
    if moist < 0.30:
        return "sand"
    if moist > 0.72:
        return "swamp"
    if moist > 0.50:
        return "forest"
    return "grass"


def _crossing(world_seed: int, edge: str, cx: int, cy: int, length: int) -> int:
    """Return where a road crosses the east or south edge of a map. Both maps ask for it."""
    return Rng(derive_seed(world_seed, f"road:{edge}:{cx},{cy}")).randint(4, length - 5)


def _lay_out(
    level: Level, world_seed: int, rng: Rng, *, is_start: bool
) -> dict[str, tuple[int, int]]:
    """Place the crossroads, a town, a dungeon and an altar, and connect all with roads."""
    cx, cy = level.chunk_coord or (0, 0)
    w, h = level.width, level.height
    hub = (rng.randint(w // 4, w - w // 4), rng.randint(h // 3, h - h // 3))
    level.hub = hub
    level.set_tile(*hub, "road")

    placed = [hub]

    def spot(low: int, high: int, gap: int) -> tuple[int, int]:
        free = [
            (x, y)
            for y in range(3, h - 3)
            for x in range(4, w - 4)
            if low <= max(abs(x - hub[0]), abs(y - hub[1])) <= high
            and all(max(abs(x - px), abs(y - py)) >= gap for px, py in placed[1:])
        ]
        placed.append(rng.choice(free))
        return placed[-1]

    sites: dict[str, tuple[int, int]] = {}
    if is_start or rng.randint(1, 3) == 1:
        sites["town"] = spot(7, 13, 8)
        level.set_tile(*sites["town"], "town_gate")
    if is_start or rng.randint(1, 2) == 1:
        sites["dungeon"] = spot(8, 15, 8)
        level.set_tile(*sites["dungeon"], "dungeon_entrance")
    altar: list[tuple[int, int]] = []
    if is_start or rng.randint(1, 4) == 1:
        altar = [spot(3, 6, 3)]
        level.set_tile(*altar[0], "altar")

    ends = [
        (0, _crossing(world_seed, "east", cx - 1, cy, h)),
        (w - 1, _crossing(world_seed, "east", cx, cy, h)),
        (_crossing(world_seed, "south", cx, cy - 1, w), 0),
        (_crossing(world_seed, "south", cx, cy, w), h - 1),
    ]
    rng.shuffle(ends)
    for start in (*sites.values(), *altar, *ends):
        lay_road(level, start, rng)
    return sites


def generate_overworld_chunk(
    world_seed: int,
    cx: int,
    cy: int,
    rules_def: dict[str, Any],
    *,
    width: int = 64,
    height: int = 32,
    taken: Collection[str] = (),
    layout: int = 2,
    land: object = None,
) -> Level:
    """Generate a seamless overworld chunk at chunk coords ``(cx, cy)``.

    Its town and dungeon get none of the names in ``taken``. ``layout`` is that of the
    ``Overworld``, and ``land`` the world concept's wishes for water, mountains and climate.
    """
    shape = land_for(world_seed, land) if layout > 1 else Land()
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
                _smooth_noise(world_seed + 17, wx, wy, shape.rough) * 0.7
                + _smooth_noise(world_seed + 31, wx, wy, 5.0) * 0.3
            )
            moist = _smooth_noise(world_seed + 97, wx, wy, shape.patches)
            terrain.append(_biome_for(elev, moist, shape))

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

    if layout > 1:
        sites = _lay_out(level, world_seed, rng, is_start=(cx, cy) == (0, 0))
        for kind, spot in sites.items():
            name = _town() if kind == "town" else _dungeon()
            level.exits.append(
                {"pos": list(spot), "kind": "enter", "loc_kind": kind, "name": name}
            )
        return level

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
