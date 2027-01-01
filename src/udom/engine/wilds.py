"""Life on the overworld: more settlements and dungeons, creatures, camps and travellers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.luck import scatter_luck
from udom.engine.rng import Rng, derive_seed
from udom.rules.api import chebyshev

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

Tile = tuple[int, int]

_SITE_GAP = 8  # Between two places on a map.
_ROAD_GAP = 4  # Between a new place and the main roads.
_START_PEACE = 12  # No creature begins this close to the hero or the crossroads.
_ROAM_ODDS = 150  # One turn in so many brings a new group, while few are left.
_ROAM_BELOW = 4
_SIGHT = 14


def settle_chunk(state: GameState, level: Level, rules_def: dict[str, Any]) -> bool:
    """Fill an overworld map once. Returns whether this added anything.

    It also upgrades maps from saves, so it keeps every place that is already there.
    """
    if level.kind != "overworld_chunk" or level.settled:
        return False
    level.settled = True
    rng = Rng(derive_seed(state.seed, f"{level.id}:wilds"))
    _add_places(state, level, rules_def, rng)
    wider = max(0, level.width - 64) // 16  # As many creatures per tile on any size of map.
    for _ in range(rng.randint(3, 5) + wider):
        _add_group(state, level, rules_def, rng, camp=rng.randint(1, 2) == 1)
    if rng.randint(1, 2) == 1:
        _add_traveller(state, level, rules_def, rng)
    return True


def roam(state: GameState, rules_def: dict[str, Any]) -> None:
    """Now and then let a new group find the hero on an overworld map that has become quiet."""
    level = state.levels.get(state.current_level_id)
    if level is None or level.kind != "overworld_chunk" or not level.settled:
        return
    rng = state.rng.stream("wilds")
    if rng.randint(1, _ROAM_ODDS) != 1:
        return
    foes = [a for a in state.entities.actors_on(level.id) if a.faction == "hostile"]
    if len(foes) < _ROAM_BELOW:
        _add_group(state, level, rules_def, rng, hunting=True)


def _hero_tile(state: GameState, level: Level) -> Tile | None:
    hero = state.entities.get(state.player_id)
    if hero is None or hero.pos is None or hero.pos[0] != level.id:
        return None
    return hero.pos[1], hero.pos[2]


def _add_places(
    state: GameState, level: Level, rules_def: dict[str, Any], rng: Rng
) -> None:
    from udom.gen.fallback.names import dungeon_name, themed_place, town_name

    cx, cy = level.chunk_coord or (0, 0)
    is_start = (cx, cy) == (0, 0)
    have = [level.tile_at(int(e["pos"][0]), int(e["pos"][1])) for e in level.exits]
    towns = (2 if is_start else rng.randint(1, 2)) - have.count("town_gate")
    dungeons = (3 if is_start else rng.randint(2, 3)) - have.count("dungeon_entrance")
    for i in range(max(0, towns) + max(0, dungeons)):
        is_town = i < towns
        site = _pick_site(state, level, rng)
        if site is None:
            return
        taken = place_names(state)
        kind = "towns" if is_town else "dungeons"
        name = themed_place(rules_def, kind, cx, cy, taken)
        while name is None or name in taken:
            name = town_name(rng) if is_town else dungeon_name(rng)
        _lay_trail(level, site, rng)
        level.set_tile(*site, "town_gate" if is_town else "dungeon_entrance")
        place: dict[str, Any] = {
            "pos": list(site),
            "kind": "enter",
            "loc_kind": "town" if is_town else "dungeon",
            "name": name,
        }
        if not is_town:
            # The dungeon at the road stays the easy one.
            others = sum(e.get("loc_kind") == "dungeon" for e in level.exits)
            place["danger"] = level.danger + 2 * others
        level.exits.append(place)


def place_names(state: GameState) -> set[str]:
    """Return the names of all known towns and dungeons."""
    return {
        str(e.get("name", "")).split(" (D")[0]
        for lvl in state.levels.values()
        if lvl.kind == "overworld_chunk"
        for e in lvl.exits
    }


def _pick_site(state: GameState, level: Level, rng: Rng) -> Tile | None:
    hero = _hero_tile(state, level)
    kept = [
        (x, y)
        for y in range(level.height)
        for x in range(level.width)
        if level.exit_at(x, y) is not None or level.tile_at(x, y) == "altar"
    ]
    mid_x, mid_y = level.width // 2, level.height // 2
    used = {(e.pos[1], e.pos[2]) for e in state.entities.on_level(level.id) if e.pos}
    if level.hub is None:
        near_road = {
            (x, y)
            for y in range(level.height)
            for x in range(level.width)
            if min(abs(x - mid_x), abs(y - mid_y)) < _ROAD_GAP
        }
    else:
        reach = range(1 - _ROAD_GAP, _ROAD_GAP)
        near_road = {
            (i % level.width + dx, i // level.width + dy)
            for i, tile in enumerate(level.terrain)
            if tile == "road"
            for dx in reach
            for dy in reach
        }
    sites = [
        (x, y)
        for y in range(3, level.height - 3)
        for x in range(4, level.width - 4)
        if (x, y) not in near_road
        and (x, y) not in used
        and (x, y) != hero
        and all(chebyshev((x, y), k) >= _SITE_GAP for k in kept)
    ]
    return rng.choice(sites) if sites else None


def _lay_trail(level: Level, site: Tile, rng: Rng) -> None:
    """Lead a winding path from a place to the nearer main road, through any terrain."""
    if level.hub is not None:
        from udom.gen.fallback._common import lay_road

        lay_road(level, site, rng)
        return
    x, y = site
    mid_x, mid_y = level.width // 2, level.height // 2
    to_column = abs(x - mid_x) < abs(y - mid_y)
    while (x != mid_x) if to_column else (y != mid_y):
        if rng.randint(1, 3) == 1:
            side = rng.choice((-1, 1))
            nx, ny = (x, y + side) if to_column else (x + side, y)
            if not (2 <= nx < level.width - 2 and 2 <= ny < level.height - 2):
                continue
            x, y = nx, ny
        elif to_column:
            x += 1 if mid_x > x else -1
        else:
            y += 1 if mid_y > y else -1
        if level.exit_at(x, y) is None and level.tile_at(x, y) != "altar":
            level.set_tile(x, y, "road")


def _threat(state: GameState, level: Level) -> int:
    """How dangerous creatures here are: as the land, or as an experienced hero needs."""
    hero = state.entities.get(state.player_id)
    hero_level = int(hero.stats.get("level", 1)) if hero is not None else 1
    return max(level.danger, hero_level // 2)


def _open_tiles(state: GameState, level: Level, rules_def: dict[str, Any]) -> list[Tile]:
    """Return free tiles that can be walked to from the crossroads."""
    from udom.engine.needs import free_tiles

    terrain = {t["id"]: t for t in rules_def.get("terrain", ())}
    start = level.crossroads
    seen, todo = {start}, [start]
    while todo:
        x, y = todo.pop()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            tile = (x + dx, y + dy)
            if tile not in seen and level.is_passable(*tile, terrain):
                seen.add(tile)
                todo.append(tile)
    return [t for t in free_tiles(state, level, rules_def) if t in seen]


def _add_group(
    state: GameState,
    level: Level,
    rules_def: dict[str, Any],
    rng: Rng,
    *,
    camp: bool = False,
    hunting: bool = False,
) -> None:
    """Place one to three creatures of a kind, with a container if it is a ``camp``."""
    from udom.engine.loot import put_container
    from udom.gen.fallback._common import spawn_entity_from_template

    threat = _threat(state, level)
    beasts = [t for t in rules_def.get("monster_templates", ()) if "boss" not in t.get("tags", ())]
    fitting = [t for t in beasts if threat - 2 <= int(t.get("danger", 1)) <= threat + 1]
    if not fitting and beasts:
        nearest = min(abs(int(t.get("danger", 1)) - threat) for t in beasts)
        fitting = [t for t in beasts if abs(int(t.get("danger", 1)) - threat) == nearest]
    hero = _hero_tile(state, level)
    quiet = [hero] if hero is not None else []
    if not hunting:
        quiet.append(level.crossroads)
    tiles = _open_tiles(state, level, rules_def)
    far = [
        t
        for t in tiles
        if t not in level.visible and all(chebyshev(t, q) > _START_PEACE for q in quiet)
    ]
    if hunting and hero is not None:
        far = [t for t in far if chebyshev(t, hero) <= _START_PEACE + _SIGHT]
    if not fitting or not far:
        return
    tpl = rng.choice(fitting)
    center = rng.choice(far)
    near = sorted(far, key=lambda t: (chebyshev(t, center), t))
    size = rng.randint(2, 3) if tpl.get("ai") == "pack" else rng.randint(1, 2)
    for x, y in near[:size]:
        ent = spawn_entity_from_template(state.entities, "actor", tpl, level.id, x, y)
        if hunting:
            ent.state["alerted"] = True
        scatter_luck(state, [ent], rules_def)
    if camp and len(near) > size:
        put_container(state, level, rng, near[size], danger=threat)


def _add_traveller(
    state: GameState, level: Level, rules_def: dict[str, Any], rng: Rng
) -> None:
    from udom.gen.fallback.names import npc_name

    tiles = _open_tiles(state, level, rules_def)
    if not tiles:
        return
    x, y = rng.choice(tiles)
    state.entities.create(
        "actor",
        npc_name(rng, "Traveller", rules_def.get("places", {}).get("first_names")),
        "t",
        "cyan",
        pos=(level.id, x, y),
        template_id="npc_traveller",
        tags={"npc", "peaceful", "traveller"},
        stats={"hp": 30.0, "hp_max": 30.0, "str": 8.0, "dex": 8.0, "cha": 12.0, "level": 1.0},
        faction="peaceful",
        ai="peaceful",
    )
