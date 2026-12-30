"""Peaceful fallback town generator with cottages, roads, altar, and NPCs."""

from __future__ import annotations

from typing import Any

from udom.engine.entities import EntityStore
from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.gen.fallback.names import _NPC_FIRST, npc_name
from udom.gen.fallback.text import level_feeling

_Tile = tuple[int, int]


def _build_house(level: Level, x: int, y: int, w: int, h: int, door: _Tile) -> None:
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            is_edge = xx == x or xx == x + w - 1 or yy == y or yy == y + h - 1
            level.set_tile(xx, yy, "wall" if is_edge else "floor")
    level.set_tile(*door, "door_closed")


def _add_house(level: Level, rng: Rng) -> bool:
    """Try to build a house on free grass, with its door towards the nearest street."""
    w, h = rng.randint(6, 13), rng.randint(4, 6)
    if level.width < w + 6 or level.height < h + 4:
        return False
    x, y = rng.randint(3, level.width - w - 3), rng.randint(2, level.height - h - 2)
    # One free tile all around, so that every door can be reached.
    for yy in range(y - 1, y + h + 1):
        for xx in range(x - 1, x + w + 1):
            if level.tile_at(xx, yy) != "grass":
                return False
    doors = [(x + w // 2, y), (x + w // 2, y + h - 1), (x, y + h // 2), (x + w - 1, y + h // 2)]
    streets = [
        (i % level.width, i // level.width) for i, t in enumerate(level.terrain) if t == "road"
    ]
    door = min(doors, key=lambda d: min(abs(d[0] - sx) + abs(d[1] - sy) for sx, sy in streets))
    _build_house(level, x, y, w, h, door)
    return True


def _pave(level: Level, x0: int, y0: int, x1: int, y1: int) -> None:
    for y in range(max(1, min(y0, y1)), min(level.height - 2, max(y0, y1)) + 1):
        for x in range(max(1, min(x0, x1)), min(level.width - 2, max(x0, x1)) + 1):
            level.set_tile(x, y, "road")


def _lay_streets(level: Level, rng: Rng) -> tuple[_Tile, _Tile]:
    """Lay out the streets and a square. Returns the gate and the middle of the square."""
    w, h = level.width, level.height
    sx, sy = rng.randint(w * 3 // 10, w - w * 3 // 10), rng.randint(h * 2 // 5, h - h * 2 // 5)
    gate = {
        "west": (2, sy),
        "east": (w - 3, sy),
        "north": (sx, 1),
        "south": (sx, h - 2),
    }[rng.choice(("west", "west", "east", "east", "north", "south"))]
    _pave(level, *gate, sx, sy)
    _pave(level, sx - 5, sy - 1, sx + 5, sy + 1)
    ends = [(1, sy), (w - 2, sy), (sx, 1), (sx, h - 2)]
    rng.shuffle(ends)
    for end in ends[: rng.randint(2, 4)]:
        _pave(level, *end, sx, sy)
    if rng.randint(1, 2) == 1:
        # A side street, parallel to one of the main ones.
        off = rng.choice((-1, 1)) * rng.randint(12, 20)
        side = min(max(sx + off, 6), w - 7)
        _pave(level, side, sy, sx, sy)
        _pave(level, side, sy, side, rng.choice((1, h - 2)))
    return gate, (sx, sy)


def generate_town(
    level_id: str,
    name: str,
    rules_def: dict[str, Any],
    store: EntityStore,
    rng: Rng,
    *,
    width: int = 80,
    height: int = 21,
    populate: bool = True,
) -> tuple[Level, tuple[int, int]]:
    """Generate a peaceful settlement. Returns ``(level, entry_pos)``."""
    level = Level(
        id=level_id,
        kind="town",
        name=name,
        danger=0,
        width=width,
        height=height,
        terrain=["grass"] * (width * height),
        origin="fallback",
        feeling=level_feeling("town", rng, rules_def),
    )
    entry_pos, (mid_x, mid_y) = _lay_streets(level, rng)

    # The altar and the well stand at the square, on either side.
    sides = [(mid_x - 2, mid_y - 2), (mid_x + 2, mid_y - 2)]
    sides += [(mid_x - 2, mid_y + 2), (mid_x + 2, mid_y + 2)]
    rng.shuffle(sides)
    level.set_tile(*sides[0], "altar")
    level.set_tile(*sides[1], "water")

    wanted = rng.randint(5, 9)
    for _ in range(400):
        wanted -= _add_house(level, rng)
        if wanted <= 0:
            break

    # The gate returns to the overworld.
    level.set_tile(entry_pos[0], entry_pos[1], "stairs_up")
    level.exits.append({"pos": list(entry_pos), "kind": "leave", "name": "overworld"})

    if populate:
        places = rules_def.get("places", {})
        roles = places.get("town_roles") or ("Elder", "Healer", "Smith")
        spots = (
            ("cyan", (mid_x - 3, mid_y)),
            ("green", (mid_x + 4, mid_y + 1)),
            ("yellow", (mid_x - 5, mid_y + 1)),
        )
        # Two people called Caleb in the same region would be easy to confuse.
        used = {e.name.split()[0] for e in store.all() if "npc" in e.tags and e.name}
        firsts = list(places.get("first_names") or _NPC_FIRST)
        for role, (color, (nx, ny)) in zip(roles, spots, strict=False):
            slug = "_".join(role.lower().split())
            if level.in_bounds(nx, ny):
                name = npc_name(rng, role, [n for n in firsts if n not in used] or firsts)
                used.add(name.split()[0])
                store.create(
                    "actor",
                    name,
                    "t",
                    color,
                    pos=(level_id, nx, ny),
                    template_id=f"npc_{slug}",
                    tags={"npc", "peaceful", slug},
                    stats={"hp": 30, "hp_max": 30, "str": 8, "dex": 8, "cha": 12, "level": 1},
                    faction="peaceful",
                    ai="peaceful",
                )
    return level, entry_pos
