"""Peaceful fallback town generator with cottages, roads, altar, and NPCs."""

from __future__ import annotations

from typing import Any

from udom.engine.entities import EntityStore
from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.gen.fallback.names import _NPC_FIRST, npc_name
from udom.gen.fallback.text import level_feeling


def _build_house(level: Level, x: int, y: int, w: int, h: int, door_side: str) -> None:
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            is_edge = xx == x or xx == x + w - 1 or yy == y or yy == y + h - 1
            level.set_tile(xx, yy, "wall" if is_edge else "floor")
    if door_side == "south":
        level.set_tile(x + w // 2, y + h - 1, "door_closed")
    else:
        level.set_tile(x + w // 2, y, "door_closed")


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
    # Stone road cross through town center.
    mid_y = height // 2
    mid_x = width // 2
    for x in range(1, width - 1):
        level.set_tile(x, mid_y, "road")
        if mid_y + 1 < height - 1:
            level.set_tile(x, mid_y + 1, "road")
    for y in range(1, height - 1):
        level.set_tile(mid_x, y, "road")

    # Simple cottages around the plaza.
    if width >= 50 and height >= 19:
        _build_house(level, 10, 3, 12, 6, "south")
        _build_house(level, 28, 3, 10, 6, "south")
        _build_house(level, 48, 3, 12, 6, "south")
        _build_house(level, 14, 13, 12, 6, "north")
        _build_house(level, 50, 13, 12, 6, "north")

    # Sacred town altar on plaza.
    level.set_tile(mid_x + 2, mid_y - 2, "altar")

    # The town well.
    level.set_tile(mid_x - 2, mid_y - 2, "water")

    # West gate returns to overworld.
    entry_pos = (2, mid_y)
    level.set_tile(entry_pos[0], entry_pos[1], "stairs_up")
    level.exits.append({"pos": list(entry_pos), "kind": "leave", "name": "overworld"})

    if populate:
        places = rules_def.get("places", {})
        roles = places.get("town_roles") or ("Elder", "Healer", "Smith")
        spots = (
            ("cyan", (mid_x - 3, mid_y)),
            ("green", (mid_x + 4, mid_y + 1)),
            ("yellow", (mid_x - 6, mid_y + 1)),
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
