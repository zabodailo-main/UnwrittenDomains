"""Tests for settlements, dungeons and creatures on overworld maps."""

from __future__ import annotations

from collections import Counter

from udom.config import ROOMY_MAP_PANE_WIDTH
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.level import Level, ensure_overworld_chunk, provide_location_level
from udom.engine.save import deserialize_state, serialize_state, state_hash
from udom.engine.wilds import roam
from udom.gen.fallback.overworld import generate_overworld_chunk
from udom.rules.api import chebyshev
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
RDEF = RULES.define()
TERRAIN = {t["id"]: t for t in RDEF["terrain"]}


def _foes(state: GameState, level_id: str) -> list:
    return [a for a in state.entities.actors_on(level_id) if a.faction == "hostile"]


def _reachable(state: GameState, level_id: str) -> set[tuple[int, int]]:
    level = state.levels[level_id]
    seen = {level.crossroads}
    todo = list(seen)
    while todo:
        x, y = todo.pop()
        for tile in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if tile not in seen and level.is_passable(*tile, TERRAIN):
                seen.add(tile)
                todo.append(tile)
    return seen


def test_every_overworld_map_has_places_and_creatures_in_reach() -> None:
    for seed in range(1, 9):
        state = new_game(RULES, seed=seed)
        for cx, cy in ((1, 0), (0, -1), (2, 2)):
            ensure_overworld_chunk(state, cx, cy, RDEF)
        names = []
        for level in state.levels.values():
            kinds = Counter(e["loc_kind"] for e in level.exits)
            assert kinds["town"] >= 1 and kinds["dungeon"] >= 2, (seed, level.id)
            assert len(_foes(state, level.id)) >= 3, (seed, level.id)
            reach = _reachable(state, level.id)
            assert all(tuple(e["pos"]) in reach for e in level.exits)
            assert all(a.pos[1:] in reach for a in _foes(state, level.id))
            names += [e["name"] for e in level.exits]
        assert len(names) == len(set(names))
        hero = state.player().pos
        assert all(chebyshev(a.pos[1:], hero[1:]) > 12 for a in _foes(state, hero[0]))


def test_same_seed_makes_the_same_wilds() -> None:
    assert state_hash(new_game(RULES, seed=5)) == state_hash(new_game(RULES, seed=5))


def test_extra_dungeons_are_more_dangerous_and_say_so() -> None:
    state = new_game(RULES, seed=3)
    level = state.current_level()
    extra = next(e for e in level.exits if e.get("danger"))
    dest = provide_location_level(state, level, extra, RDEF)
    assert dest is not None
    assert state.levels[dest[0]].danger == extra["danger"] > level.danger
    assert any("stronger than anything outside" in m.text for m in state.messages)


def test_old_save_is_filled_once_and_keeps_its_places() -> None:
    state = new_game(RULES, seed=3)
    level = state.current_level()
    level.exits = [e for e in level.exits if "danger" not in e][:2]
    for foe in _foes(state, level.id):
        state.entities.remove(foe.id)
    data = serialize_state(state)
    del data["levels"][level.id]["settled"]

    old = deserialize_state(data)
    kept = [dict(e) for e in old.current_level().exits]
    GameEngine(old, RULES, BufferScreen())
    filled = old.current_level()
    assert [e["pos"] for e in filled.exits[: len(kept)]] == [e["pos"] for e in kept]
    assert len(filled.exits) > len(kept) and _foes(old, filled.id)

    again = deserialize_state(serialize_state(old))
    before = state_hash(again)
    GameEngine(again, RULES, BufferScreen())
    assert state_hash(again) == before


def test_new_groups_hunt_the_hero_only_on_quiet_maps() -> None:
    state = new_game(RULES, seed=4)
    level_id = state.current_level_id
    for foe in _foes(state, level_id):
        state.entities.remove(foe.id)
    for _ in range(5000):
        roam(state, RDEF)
    foes = _foes(state, level_id)
    # A group comes only while fewer than four are left, and has three at most.
    assert 4 <= len(foes) <= 6
    hero = state.player().pos
    assert all(f.state["alerted"] and chebyshev(f.pos[1:], hero[1:]) > 12 for f in foes)
    assert all(f.pos[1:] not in state.current_level().visible for f in foes)


def test_outdoor_maps_fill_the_map_pane_and_older_worlds_keep_their_width() -> None:
    state = new_game(RULES, seed=3)
    assert state.current_level().width == ROOMY_MAP_PANE_WIDTH

    assert state.overworld is not None
    state.overworld.chunk_size = (64, 32)
    older = deserialize_state(serialize_state(state))
    assert ensure_overworld_chunk(older, 4, 0, RDEF).width == 64


def test_the_first_places_of_a_map_get_unused_names() -> None:
    for cx in range(1, 12):
        first = [e["name"] for e in generate_overworld_chunk(5, cx, 0, RDEF).exits]
        again = [e["name"] for e in generate_overworld_chunk(5, cx, 0, RDEF, taken=first).exits]
        assert not set(again) & set(first)


def _roads(level: Level) -> set[tuple[int, int]]:
    return {
        (i % level.width, i // level.width) for i, t in enumerate(level.terrain) if t == "road"
    }


def test_every_world_has_its_own_layout() -> None:
    starts = [new_game(RULES, seed=seed).current_level() for seed in range(20, 28)]
    for kind in ("town", "dungeon"):
        spots = {tuple(next(e for e in s.exits if e["loc_kind"] == kind)["pos"]) for s in starts}
        assert len(spots) >= 7
    assert len({s.crossroads for s in starts}) >= 7
    assert not set.intersection(*(_roads(s) for s in starts))


def test_the_altar_at_the_start_can_be_reached_even_in_a_world_of_water() -> None:
    sea = {"water": "much", "mountains": "little", "climate": "wet"}
    for seed in range(1, 9):
        state = new_game(RULES, seed=seed, world_concept={"name": "Sea", "land": sea})
        level = state.current_level()
        altar = divmod(level.terrain.index("altar"), level.width)[::-1]
        assert altar in _reachable(state, level.id)


def test_roads_meet_at_the_borders_of_new_and_old_worlds() -> None:
    for layout in (1, 2):
        for seed in range(1, 6):
            west, east, south = (
                generate_overworld_chunk(seed, cx, cy, RDEF, layout=layout)
                for cx, cy in ((3, -1), (4, -1), (3, 0))
            )
            last = west.width - 1
            assert {y for x, y in _roads(west) if x == last} == {
                y for x, y in _roads(east) if x == 0
            } != set()
            assert {x for x, y in _roads(west) if y == west.height - 1} == {
                x for x, y in _roads(south) if y == 0
            } != set()


def test_a_world_from_before_keeps_its_straight_roads() -> None:
    data = serialize_state(new_game(RULES, seed=3))
    del data["overworld"]["layout"]
    old = deserialize_state(data)
    level = ensure_overworld_chunk(old, 5, 0, RDEF)
    assert level.hub is None
    middle = {(x, level.height // 2) for x in range(level.width)}
    gates = {tuple(e["pos"]) for e in level.exits}
    assert middle - gates <= _roads(level)


def test_the_land_follows_the_world() -> None:
    def share(terrain: str, **land: str) -> float:
        maps = [generate_overworld_chunk(s, 0, 0, RDEF, land=land) for s in range(1, 7)]
        return sum(m.terrain.count(terrain) for m in maps) / sum(len(m.terrain) for m in maps)

    assert share("water", water="much") > 3 * share("water", water="little")
    assert share("mountain", mountains="much") > 3 * share("mountain", mountains="little")
    assert share("sand", climate="dry") > 3 * share("sand", climate="wet")
    # An answer that makes no sense is ignored.
    broken = generate_overworld_chunk(1, 0, 0, RDEF, land={"water": ["much"], "climate": "hot"})
    assert broken.terrain == generate_overworld_chunk(1, 0, 0, RDEF).terrain


def test_merchants_never_block_the_way_into_a_dungeon() -> None:
    for seed in range(1, 25):
        state = new_game(RULES, seed=seed)
        level = state.current_level()
        for ex in level.exits:
            if ex.get("merchant") is not None:
                pos = state.entities.require(ex["merchant"]).pos
                assert pos is not None and level.tile_at(*pos[1:]) != "road", seed
