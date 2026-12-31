"""What the hero can do with the things on and around a tile: the choices of the universal key."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from udom.engine.actions import _is_hostile
from udom.engine.items import format_item_label
from udom.engine.locks import describe_lock, is_locked, lockpicks
from udom.engine.loot import is_container
from udom.engine.needs import wants_water, water_beside, water_tiles
from udom.engine.trade import is_merchant

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

Tile = tuple[int, int]

_AROUND = ((0, -1), (0, 1), (-1, 0), (1, 0), (-1, -1), (1, -1), (-1, 1), (1, 1))
_WAYS_DOWN = {
    "stairs_down": "Go down the stairs",
    "dungeon_entrance": "Go down into the dungeon",
    "town_gate": "Go through the gate",
}


@dataclass(frozen=True, slots=True)
class Interaction:
    """One thing to do. ``tile`` is where, and ``target`` an entity or ability."""

    kind: str
    label: str
    tile: Tile
    target: int | str = 0


def interactions(
    state: GameState, rules_def: dict[str, Any], at: Tile | None = None
) -> list[Interaction]:
    """Return what the hero can do here and next to him, or only with the tile ``at``.

    What an open quest needs comes first, and its label says so.
    """
    pos = state.player().pos
    if pos is None:
        return []
    level, home = state.current_level(), (pos[1], pos[2])
    found = _here(state, level, home) if at in (None, home) else []
    for dx, dy in _AROUND:
        tile = (home[0] + dx, home[1] + dy)
        if level.in_bounds(*tile) and at in (None, tile):
            found += _beside(state, level, tile)
    wet = water_beside(state, rules_def)
    if wet and wants_water(state):
        if at is None or (level.in_bounds(*at) and level.tile_at(*at) in water_tiles(rules_def)):
            found.append(Interaction("drink", f"Drink and refill your waterskin: {wet}", home))
    return _quest_first(state, level, found)


def _quest_first(state: GameState, level: Level, found: list[Interaction]) -> list[Interaction]:
    from udom.gm import quests

    first, others = [], []
    for what in found:
        note = ""
        if what.kind == "talk":
            note = quests.business_with(state, int(what.target))
        elif what.kind == "pickup":
            if quests.needs_item(state, state.entities.require(int(what.target))):
                note = "for your quest"
        elif what.kind == "pray":
            if any(quests.quest_at_altar(state, kind) for kind in ("sacrifice", "consecrate")):
                note = "for your quest"
        elif what.kind in ("pick", "kick") and quests.is_cell_door(state, level.id, what.tile):
            note = "for your quest"
        if note:
            first.append(replace(what, label=f"{what.label} ({note})"))
        else:
            others.append(what)
    return first + others


def _here(state: GameState, level: Level, home: Tile) -> list[Interaction]:
    found = []
    items = [e for e in state.entities.at(level.id, *home, kind="item") if not is_container(e)]
    if items:
        from udom.gm.quests import needs_item

        items.sort(key=lambda item: not needs_item(state, item))
        more = f" (+{len(items) - 1} more here)" if len(items) > 1 else ""
        label = f"Pick up the {format_item_label(items[0])}{more}"
        found.append(Interaction("pickup", label, home, items[0].id))
    terrain, way = level.tile_at(*home), level.exit_at(*home)
    kind = way.get("kind") if way is not None else None
    if terrain == "altar":
        found.append(Interaction("pray", "Turn to the altar", home))
    if terrain in _WAYS_DOWN or kind in ("down", "enter"):
        found.append(Interaction("descend", _WAYS_DOWN.get(terrain, "Go in"), home))
    elif kind in ("up", "leave"):
        label = "Go up the stairs" if kind == "up" else "Leave this place"
        found.append(Interaction("ascend", label, home))
    return found


def _beside(state: GameState, level: Level, tile: Tile) -> list[Interaction]:
    actor = state.entities.actor_at(level.id, *tile)
    if actor is not None:
        if _is_hostile(state.player(), actor):
            return []
        talk = Interaction("talk", f"Talk to {actor.name}", tile, actor.id)
        if is_merchant(actor):
            return [Interaction("trade", f"Trade with {actor.name}", tile, actor.id), talk]
        return [talk]
    if is_locked(state, level, tile):
        noun = "door" if level.tile_at(*tile) == "door_locked" else "chest"
        odds = describe_lock(state, level, tile)
        kick = Interaction("kick", f"Kick the locked {noun} ({odds})", tile)
        if not lockpicks(state):
            return [kick]
        return [Interaction("pick", f"Pick the lock of the {noun} ({odds})", tile), kick]
    if level.tile_at(*tile) == "door_closed":
        return [Interaction("step", "Open the door", tile)]
    box = next(
        (e for e in state.entities.at(level.id, *tile, kind="item") if is_container(e)), None
    )
    return [Interaction("step", f"Open the {box.name}", tile)] if box is not None else []
