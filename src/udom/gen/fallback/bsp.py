"""BSP room-and-corridor dungeon level generator (80x21 default)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from udom.engine.entities import EntityStore
from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.gen.fallback._common import carve_corridor, populate_level
from udom.gen.fallback.text import level_feeling


@dataclass
class _Rect:
    x: int
    y: int
    w: int
    h: int

    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


def _split_bsp(node: _Rect, rng: Rng, depth: int, leaves: list[_Rect]) -> None:
    if depth <= 0 or (node.w < 14 and node.h < 10):
        leaves.append(node)
        return
    split_h = node.h > node.w * 0.45 if node.w >= 14 and node.h >= 10 else node.h >= 10
    if split_h and node.h >= 10:
        cut = rng.randint(5, node.h - 5)
        _split_bsp(_Rect(node.x, node.y, node.w, cut), rng, depth - 1, leaves)
        _split_bsp(_Rect(node.x, node.y + cut, node.w, node.h - cut), rng, depth - 1, leaves)
    elif node.w >= 14:
        cut = rng.randint(7, node.w - 7)
        _split_bsp(_Rect(node.x, node.y, cut, node.h), rng, depth - 1, leaves)
        _split_bsp(_Rect(node.x + cut, node.y, node.w - cut, node.h), rng, depth - 1, leaves)
    else:
        leaves.append(node)


def generate_bsp(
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
    """Generate a BSP room dungeon. Returns ``(level, stairs_up_pos, stairs_down_pos)``."""
    level = Level(
        id=level_id,
        kind="dungeon",
        name=name,
        danger=danger,
        width=width,
        height=height,
        terrain=["wall"] * (width * height),
        origin="fallback",
        feeling=level_feeling("dungeon", rng, rules_def),
        depth=depth,
    )
    leaves: list[_Rect] = []
    _split_bsp(_Rect(1, 1, width - 2, height - 2), rng, depth=4, leaves=leaves)

    # The first leaf is always at the top left, and the stairs up are in it: turn the map.
    flip_x, flip_y = rng.randint(0, 1) == 1, rng.randint(0, 1) == 1
    rooms: list[_Rect] = []
    for leaf in leaves:
        max_rw = max(4, leaf.w - 2)
        max_rh = max(3, leaf.h - 2)
        rw = rng.randint(min(4, max_rw), min(max_rw, 14))
        rh = rng.randint(min(3, max_rh), min(max_rh, 7))
        rx = rng.randint(leaf.x + 1, max(leaf.x + 1, leaf.x + leaf.w - rw - 1))
        ry = rng.randint(leaf.y + 1, max(leaf.y + 1, leaf.y + leaf.h - rh - 1))
        if flip_x:
            rx = max(1, width - rx - rw)
        if flip_y:
            ry = max(1, height - ry - rh)
        room = _Rect(rx, ry, rw, rh)
        rooms.append(room)
        for y in range(room.y, min(height - 1, room.y + room.h)):
            for x in range(room.x, min(width - 1, room.x + room.w)):
                level.set_tile(x, y, "floor")

    if len(rooms) < 2:
        r1 = _Rect(2, 2, 8, 5)
        r2 = _Rect(width - 11, height - 8, 8, 5)
        rooms = [r1, r2]
        for rm in rooms:
            for y in range(rm.y, rm.y + rm.h):
                for x in range(rm.x, rm.x + rm.w):
                    level.set_tile(x, y, "floor")

    for i in range(1, len(rooms)):
        carve_corridor(level, rooms[i - 1].center(), rooms[i].center(), "floor", rng)

    up_pos = rooms[0].center()
    down_pos = rooms[-1].center()
    level.set_tile(up_pos[0], up_pos[1], "stairs_up")
    level.set_tile(down_pos[0], down_pos[1], "stairs_down")
    level.exits.append({"pos": list(up_pos), "kind": "up", "name": "above"})
    level.exits.append({"pos": list(down_pos), "kind": "down", "name": "deeper"})

    # Occasional altar in a side room.
    if len(rooms) >= 4 and rng.randint(1, 3) == 1:
        ax, ay = rooms[len(rooms) // 2].center()
        if (ax, ay) not in (up_pos, down_pos):
            level.set_tile(ax, ay, "altar")

    if populate:
        populate_level(
            level,
            store,
            rules_def,
            rng,
            floor_ids={"floor"},
            exclude={up_pos, down_pos},
            monster_count=6 + min(8, danger),
            item_count=5 + min(5, danger // 2),
        )
    return level, up_pos, down_pos
