"""Locked doors and chests: where they are, picking their locks, and kicking them open."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine import feats
from udom.engine.cues import cue
from udom.engine.items import _effective_attr, item_qty
from udom.engine.luck import hero_roll
from udom.engine.rng import Rng, derive_seed
from udom.engine.skills import pick_multiplier, skill_ranks
from udom.rules.client import snapshot_entity

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.engine.level import Level

Tile = tuple[int, int]

LOCKED = "door_locked"
_ORTHOGONAL = ((0, -1), (0, 1), (-1, 0), (1, 0))
_AROUND = tuple((dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy)

_DOORWAYS_LOCKED = 50  # Percent of the doorways that could have a lock.
_MAX_DOORS = 4
_VAULTS = (1, 2)
_LOCKED_NAME = "Locked "
_UNKNOWN_STRENGTH = 50  # For a lock that a save doesn't know the strength of.


# --- The odds -----------------------------------------------------------------------------


def lock_strength(level: int, rng: Rng) -> int:
    """Return the strength of a new lock for a hero of ``level``: what a roll has to reach."""
    return max(20, min(95, 30 + 2 * level + rng.randint(-10, 10)))


def lock_box(state: GameState, box: Entity, rng: Rng) -> None:
    """Put a lock on a container."""
    box.state["lock"] = lock_strength(_hero_level(state), rng)
    box.name = f"{_LOCKED_NAME}{box.name}"


def _hero_level(state: GameState) -> int:
    hero = state.entities.get(state.player_id)
    return int(hero.stats.get("level", 1)) if hero is not None else 1


def _locked_box(state: GameState, level: Level, tile: Tile) -> Entity | None:
    boxes = state.entities.at(level.id, *tile, kind="item")
    return next((e for e in boxes if e.state.get("lock")), None)


def is_locked(state: GameState, level: Level, tile: Tile) -> bool:
    """Tell whether a locked door or chest is on a tile."""
    return level.tile_at(*tile) == LOCKED or _locked_box(state, level, tile) is not None


def _strength_at(state: GameState, level: Level, tile: Tile) -> int:
    box = _locked_box(state, level, tile)
    if box is not None:
        return int(box.state["lock"])
    return int(level.locks.get(_key(tile), _UNKNOWN_STRENGTH))


def _noun(state: GameState, level: Level, tile: Tile) -> str:
    return "door" if _locked_box(state, level, tile) is None else "chest"


def _key(tile: Tile) -> str:
    return f"{tile[0]},{tile[1]}"


def _hero_numbers(state: GameState) -> tuple[dict[str, int], float, float]:
    """Return skill ranks, strength and dexterity, with what is worn."""
    snap = snapshot_entity(state.player(), state.entities)
    return (
        skill_ranks(snap.state, equipment=snap.equipment),
        _effective_attr(snap, "str"),
        _effective_attr(snap, "dex"),
    )


def pick_chance(state: GameState, strength: int) -> int:
    """Return the percentage of attempts that pick a lock of ``strength``."""
    ranks, _, dexterity = _hero_numbers(state)
    mult = pick_multiplier(ranks["lockpicking"], dexterity)
    return sum(1 for roll in range(1, 101) if _picks(roll, mult, strength))


def _picks(roll: int, mult: float, strength: int) -> bool:
    return roll == 100 or roll * mult >= strength


def kick_chances(state: GameState, strength: int) -> tuple[int, int]:
    """Return the chances to kick a door in and to get hurt while doing it, in percent."""
    ranks, power, _ = _hero_numbers(state)
    opens = 40 + 3 * (power - 10) + 6 * ranks["athletics"] - strength // 3
    hurts = 40 - 2 * (power - 10) - 4 * ranks["athletics"]
    return int(max(10, min(95, opens))), int(max(5, min(60, hurts)))


def describe_lock(state: GameState, level: Level, tile: Tile) -> str:
    """Return the strength of a lock and the hero's odds against it."""
    strength = _strength_at(state, level, tile)
    opens, hurts = kick_chances(state, strength)
    return (
        f"lock {strength}: pick {pick_chance(state, strength)}% ({lockpicks(state)} lockpicks), "
        f"kick {opens}% (hurts {hurts}%)"
    )


# --- Opening ------------------------------------------------------------------------------


def _pick_stack(state: GameState) -> Entity | None:
    pack = (state.entities.get(i) for i in state.player().inventory)
    return next((e for e in pack if e is not None and "lockpick" in e.tags), None)


def lockpicks(state: GameState) -> int:
    """Return how many lockpicks the hero carries."""
    pack = (state.entities.get(i) for i in state.player().inventory)
    return sum(item_qty(e) for e in pack if e is not None and "lockpick" in e.tags)


def _open(state: GameState, level: Level, tile: Tile, text: str) -> None:
    box = _locked_box(state, level, tile)
    if box is not None:
        del box.state["lock"]
        box.name = box.name.removeprefix(_LOCKED_NAME)
    else:
        level.set_tile(*tile, "door_open")
        level.locks.pop(_key(tile), None)
    state.add_message(text)


def open_all(state: GameState, level: Level) -> int:
    """Unlock every door and chest of a level. Doors stay shut. Returns how many there were."""
    count = 0
    for y in range(level.height):
        for x in range(level.width):
            if level.tile_at(x, y) == LOCKED:
                level.set_tile(x, y, "door_closed")
                count += 1
    level.locks.clear()
    for box in state.entities.items_on(level.id):
        if box.state.pop("lock", None):
            box.name = box.name.removeprefix(_LOCKED_NAME)
            count += 1
    return count


def try_lock(state: GameState, level: Level, tile: Tile, rng: Rng) -> None:
    """Work on a lock the hero ran into: with a lockpick, or else with a boot."""
    tool = _pick_stack(state)
    if tool is None:
        noun = _noun(state, level, tile)
        state.add_message(f"The {noun} is locked, and you have no lockpick. You kick it.")
        kick(state, level, tile, rng)
        return
    ranks, _, dexterity = _hero_numbers(state)
    mult = pick_multiplier(ranks["lockpicking"], dexterity)
    strength = _strength_at(state, level, tile)
    roll = rng.randint(1, 100)
    bent = hero_roll(state, rng, "lock", roll, wins=lambda r: _picks(r, mult, strength))
    roll = bent.value
    opened = _picks(roll, mult, strength)
    if opened:
        _open(state, level, tile, "The lock clicks open.")
        cue(state, "unlock")
    elif feats.fires(state, "unbreakable"):
        state.add_message(f"The lock holds, but so does the {tool.name}. Bent, Not Broken!")
        cue(state, "snap")
    else:
        left = lockpicks(state) - 1
        if item_qty(tool) > 1:
            tool.qty = item_qty(tool) - 1
        else:
            state.player().inventory.remove(tool.id)
            state.entities.remove(tool.id)
        rest = f"{left} left" if left else "it was your last one, so kick it instead"
        state.add_message(f"The {tool.name} breaks in the lock ({rest}).")
        cue(state, "snap")
    state.add_message(
        f"Lockpicking: d100 {roll} x{mult:.2f} = {roll * mult:.0f} vs lock {strength}"
        f"{' (100 always opens)' if roll == 100 else ''}{bent.note}"
        f" -> {'open' if opened else 'failed'}",
        importance="math",
    )


def kick(state: GameState, level: Level, tile: Tile, rng: Rng) -> None:
    """Kick a locked door or chest. It can hurt, but it never kills."""
    opens, hurts = kick_chances(state, _strength_at(state, level, tile))
    noun = _noun(state, level, tile)
    roll, slip = rng.randint(1, 100), rng.randint(1, 100)
    bent = hero_roll(state, rng, "lock", roll, wins=lambda r: r <= opens, low_is_good=True)
    roll = bent.value
    cue(state, "kick")
    if roll <= opens:
        _open(state, level, tile, f"You kick the {noun} {'in' if noun == 'door' else 'open'}!")
    else:
        state.add_message(f"The {noun} holds.")
    player = state.player()
    hurt = 0
    if slip <= hurts:
        hurt = rng.randint(1, 3) + int(player.stats.get("level", 1)) // 4
        hurt = min(hurt, max(0, int(player.stats.get("hp", 1)) - 1))
    if hurt:
        player.stats["hp"] = float(player.stats["hp"]) - hurt
        state.add_message(f"You hurt your leg (-{hurt} HP).", tag="damage")
    state.add_message(
        f"Kick: d100 {roll}{'<=' if roll <= opens else '>'}{opens}%{bent.note} | "
        f"injury: d100 {slip}{'<=' if slip <= hurts else '>'}{hurts}%",
        importance="math",
    )


def lock_beside(state: GameState) -> Tile | None:
    """Return the tile of a lock next to the hero, straight ones first."""
    pos = state.player().pos
    if pos is None:
        return None
    level = state.levels[pos[0]]
    for dx, dy in (*_ORTHOGONAL, *_AROUND):
        x, y = pos[1] + dx, pos[2] + dy
        if level.in_bounds(x, y) and is_locked(state, level, (x, y)):
            return x, y
    return None


# --- Placement ----------------------------------------------------------------------------


def place_locks(state: GameState, level: Level, rules_def: dict[str, Any]) -> None:
    """Lock some doorways of a new dungeon floor and cut one or two locked vaults into it.

    The way between the stairs and to the water always stays free.
    """
    from udom.engine.actions import terrain_map
    from udom.engine.loot import put_container

    tdefs = terrain_map(rules_def)
    if LOCKED not in tdefs:
        return
    rng = Rng(derive_seed(state.seed, f"{level.id}:doors"))
    hero_level = _hero_level(state)

    def _lock(tile: Tile) -> None:
        level.set_tile(*tile, LOCKED)
        level.locks[_key(tile)] = lock_strength(hero_level, rng)

    taken = {
        (e.pos[1], e.pos[2])
        for e in (*state.entities.actors_on(level.id), *state.entities.items_on(level.id))
        if e.pos is not None
    }
    ways = [(int(e["pos"][0]), int(e["pos"][1])) for e in level.exits if e.get("pos")]
    doorways = [t for t in _doorways(level, tdefs) if t not in taken and t not in ways]
    reachable = _reach(level, tdefs, ways)
    needed = {*ways, *_beside_water(level, tdefs)} & reachable
    rng.shuffle(doorways)
    doors = 0
    for tile in doorways:
        if doors >= _MAX_DOORS:
            break
        if rng.randint(1, 100) > _DOORWAYS_LOCKED or _beside_lock(level, tile):
            continue
        before = level.tile_at(*tile)
        level.set_tile(*tile, LOCKED)
        joined = needed <= _reach(level, tdefs, ways)
        level.set_tile(*tile, before)
        if joined:
            _lock(tile)
            doors += 1

    sites = _vault_sites(level, tdefs)
    rng.shuffle(sites)
    vaults = 0
    wanted = rng.randint(*_VAULTS)
    dug: list[Tile] = []
    for door, center, floor_id in sites:
        if vaults >= wanted:
            break
        if any(max(abs(center[0] - x), abs(center[1] - y)) < 6 for x, y in dug):
            continue
        if door in taken or _beside_lock(level, door):
            continue
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                level.set_tile(center[0] + dx, center[1] + dy, floor_id)
        _lock(door)
        put_container(state, level, rng, center, danger=level.danger + 1)
        dug.append(center)
        vaults += 1


def carve_prison_cell(
    state: GameState,
    level: Level,
    rules_def: dict[str, Any],
    prisoner_name: str,
    rng: Rng,
    *,
    quest_id: int,
) -> tuple[Entity, Tile] | None:
    """Carve a locked cell into solid rock and place a peaceful prisoner inside."""
    from udom.engine.actions import terrain_map

    tdefs = terrain_map(rules_def)
    if LOCKED not in tdefs:
        return None
    taken = {
        (e.pos[1], e.pos[2])
        for e in (*state.entities.actors_on(level.id), *state.entities.items_on(level.id))
        if e.pos is not None
    }
    ways = [(int(e["pos"][0]), int(e["pos"][1])) for e in level.exits if e.get("pos")]
    reachable = _reach(level, tdefs, ways)

    def _touches_reachable(tile: Tile) -> bool:
        return any(
            (tile[0] + dx, tile[1] + dy) in reachable for dx, dy in _ORTHOGONAL
        )

    sites = [
        (door, center, floor_id)
        for door, center, floor_id in _vault_sites(level, tdefs)
        if door not in taken
        and not _beside_lock(level, door)
        and (not reachable or _touches_reachable(door))
    ]
    rng.shuffle(sites)
    picked_door: Tile | None = None
    picked_center: Tile | None = None
    if sites:
        door, center, floor_id = sites[0]
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                level.set_tile(center[0] + dx, center[1] + dy, floor_id)
        picked_door, picked_center = door, center
    else:
        # Fallback: carve a 1x1 rock pocket off any reachable floor tile.
        def _rock(x: int, y: int) -> bool:
            return level.in_bounds(x, y) and "solid" in tdefs[level.tile_at(x, y)].get("tags", ())

        pockets: list[tuple[Tile, Tile, str]] = []
        for y in range(level.height):
            for x in range(level.width):
                floor_id = level.tile_at(x, y)
                if floor_id not in ("floor", "cave_floor"):
                    continue
                if reachable and (x, y) not in reachable:
                    continue
                for dx, dy in _ORTHOGONAL:
                    door = (x + dx, y + dy)
                    cell = (x + 2 * dx, y + 2 * dy)
                    if not (_rock(*door) and _rock(*cell)):
                        continue
                    if door in taken or _beside_lock(level, door):
                        continue
                    back_sides = [
                        (cell[0] + ox, cell[1] + oy)
                        for ox, oy in _ORTHOGONAL
                        if (cell[0] + ox, cell[1] + oy) != door
                    ]
                    if all(_rock(*p) for p in back_sides):
                        pockets.append((door, cell, floor_id))
        rng.shuffle(pockets)
        if not pockets:
            return None
        door, cell, floor_id = pockets[0]
        level.set_tile(*cell, floor_id)
        picked_door, picked_center = door, cell

    level.set_tile(*picked_door, LOCKED)
    level.locks[_key(picked_door)] = lock_strength(_hero_level(state), rng)
    prisoner = state.entities.create(
        "actor",
        prisoner_name,
        "p",
        "cyan",
        template_id="prisoner",
        pos=(level.id, picked_center[0], picked_center[1]),
        faction="peaceful",
        ai="peaceful",
        tags={"npc", "peaceful", "prisoner"},
        stats={"hp": 25.0, "hp_max": 25.0, "atk": 2.0, "armor": 1.0, "speed": 100.0},
        state={"prisoner_quest_id": quest_id, "cell_door": [picked_door[0], picked_door[1]]},
    )
    return prisoner, picked_door


def _beside_lock(level: Level, tile: Tile) -> bool:
    return any(
        level.in_bounds(tile[0] + dx, tile[1] + dy)
        and level.tile_at(tile[0] + dx, tile[1] + dy) == LOCKED
        for dx, dy in _AROUND
    )


def _doorways(level: Level, tdefs: dict[str, dict[str, Any]]) -> list[Tile]:
    """Return the floor tiles between two walls that lead into a room."""

    def _free(x: int, y: int) -> bool:
        return level.is_passable(x, y, tdefs)

    def _wall(x: int, y: int) -> bool:
        return level.in_bounds(x, y) and "solid" in tdefs[level.tile_at(x, y)].get("tags", ())

    def _room(x: int, y: int) -> bool:
        return sum(_free(x + dx, y + dy) for dx, dy in _AROUND) >= 5

    out: list[Tile] = []
    for y in range(1, level.height - 1):
        for x in range(1, level.width - 1):
            if not _free(x, y) or "stairs" in tdefs[level.tile_at(x, y)].get("tags", ()):
                continue
            for dx, dy in ((1, 0), (0, 1)):
                sides = (x - dy, y - dx), (x + dy, y + dx)
                ends = (x - dx, y - dy), (x + dx, y + dy)
                if (
                    all(_wall(*s) for s in sides)
                    and all(_free(*e) for e in ends)
                    and any(_room(*e) for e in ends)
                ):
                    out.append((x, y))
                    break
    return out


def _beside_water(level: Level, tdefs: dict[str, dict[str, Any]]) -> list[Tile]:
    return [
        (x + dx, y + dy)
        for y in range(level.height)
        for x in range(level.width)
        if "water" in tdefs[level.tile_at(x, y)].get("tags", ())
        for dx, dy in _ORTHOGONAL
    ]


def plugs_way(level: Level, tdefs: dict[str, dict[str, Any]], tile: Tile) -> bool:
    """Tell whether something that can't be walked over would cut a passage at ``tile``."""
    ring = {
        (tile[0] + dx, tile[1] + dy)
        for dx, dy in _AROUND
        if level.is_passable(tile[0] + dx, tile[1] + dy, tdefs)
    }
    todo = [ring.pop()] if ring else []
    while todo:
        x, y = todo.pop()
        near = {t for t in ring if max(abs(t[0] - x), abs(t[1] - y)) == 1}
        ring -= near
        todo += near
    return bool(ring)


def _reach(level: Level, tdefs: dict[str, dict[str, Any]], ways: list[Tile]) -> set[Tile]:
    """Return the tiles that can be reached from the first exit without opening a lock."""
    seen = set(ways[:1])
    todo = ways[:1]
    while todo:
        x, y = todo.pop()
        for dx, dy in _AROUND:
            nxt = (x + dx, y + dy)
            if nxt in seen or not level.in_bounds(*nxt):
                continue
            if level.is_passable(*nxt, tdefs) or level.tile_at(*nxt) == "door_closed":
                seen.add(nxt)
                todo.append(nxt)
    return seen


def _vault_sites(level: Level, tdefs: dict[str, dict[str, Any]]) -> list[tuple[Tile, Tile, str]]:
    """Return ``(door, center, floor)`` for each 3x3 room that fits into solid rock."""

    def _rock(x: int, y: int) -> bool:
        return level.in_bounds(x, y) and "solid" in tdefs[level.tile_at(x, y)].get("tags", ())

    out: list[tuple[Tile, Tile, str]] = []
    for y in range(level.height):
        for x in range(level.width):
            floor_id = level.tile_at(x, y)
            if floor_id not in ("floor", "cave_floor"):
                continue
            for dx, dy in _ORTHOGONAL:
                door, center = (x + dx, y + dy), (x + 3 * dx, y + 3 * dy)
                if all(
                    _rock(center[0] + i, center[1] + j)
                    for i in range(-2, 3)
                    for j in range(-2, 3)
                ):
                    out.append((door, center, floor_id))
    return out
