"""Tests for locked doors and chests, lockpicks, and kicks."""

from __future__ import annotations

import pytest

from udom.engine.actions import look_at, move_or_bump, terrain_map
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.items import item_qty
from udom.engine.level import Level, provide_location_level
from udom.engine.locks import (
    LOCKED,
    _beside_water,
    _pick_stack,
    _reach,
    is_locked,
    kick,
    kick_chances,
    lock_strength,
    lockpicks,
    pick_chance,
    plugs_way,
)
from udom.engine.rng import Rng
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
RDEF = RULES.define()
TDEFS = terrain_map(RDEF)


def _room(chest: bool, strength: int = 50) -> tuple[GameState, Level]:
    """Return a hero at (3, 3) of a small room with something locked to the east."""
    state = new_game(RULES, seed=4)
    level = Level.from_dict({**state.current_level().to_dict(), "id": "room", "exits": []})
    for y in range(level.height):
        for x in range(level.width):
            level.set_tile(x, y, "floor" if 0 < x < 8 and 0 < y < 6 else "wall")
    state.levels["room"], state.current_level_id = level, "room"
    state.player().pos = ("room", 3, 3)
    if chest:
        box = {"danger": 1, "main": False, "lock": strength}
        state.entities.create(
            "item", "Locked Chest", "&", "yellow", pos=("room", 4, 3), tags={"container"}, state=box
        )
    else:
        level.set_tile(4, 3, LOCKED)
        level.locks["4,3"] = strength
    return state, level


def _picks(state: GameState, count: int) -> None:
    stack = _pick_stack(state)
    assert stack is not None
    stack.qty = count


@pytest.mark.parametrize("chest", [False, True])
def test_walking_into_a_lock_uses_lockpicks_until_it_opens(chest: bool) -> None:
    state, level = _room(chest, strength=80)
    _picks(state, 200)
    tries = 0
    while is_locked(state, level, (4, 3)):
        assert lockpicks(state) == 200 - tries  # Every failure so far broke one.
        assert move_or_bump(state, state.player_id, 1, 0, RULES).cost == 100
        assert state.player().pos == ("room", 3, 3)
        tries += 1
    assert lockpicks(state) == 200 - (tries - 1)
    move_or_bump(state, state.player_id, 1, 0, RULES)
    assert state.player().pos == ("room", 4, 3)
    assert not [e for e in state.entities.items_on("room") if "container" in e.tags]


def test_the_last_lockpick_breaks_and_then_the_boot_is_used() -> None:
    state, level = _room(chest=False, strength=95)
    _picks(state, 1)
    stack = _pick_stack(state)
    assert stack is not None
    state.player().state["skills"] = {}
    state.player().stats["dex"] = 1.0
    while lockpicks(state):
        if not is_locked(state, level, (4, 3)):
            level.set_tile(4, 3, LOCKED)
            level.locks["4,3"] = 95
        move_or_bump(state, state.player_id, 1, 0, RULES)
    assert stack.id not in state.player().inventory and stack.id not in state.entities
    level.set_tile(4, 3, LOCKED)
    move_or_bump(state, state.player_id, 1, 0, RULES)
    assert any("You kick it" in m.text for m in state.messages[-6:])


def test_skills_and_attributes_change_the_odds() -> None:
    state, _ = _room(chest=False)
    hero = state.player()
    hero.stats.update(str=10.0, dex=10.0)
    hero.state["skills"] = {}
    pick, (opens, hurts) = pick_chance(state, 60), kick_chances(state, 60)
    hero.state["skills"] = {"lockpicking": 4, "athletics": 4}
    assert pick_chance(state, 60) > pick
    trained = kick_chances(state, 60)
    assert trained[0] > opens and trained[1] < hurts
    hero.stats["str"] = 16.0
    strong = kick_chances(state, 60)
    assert strong[0] > trained[0] and strong[1] < trained[1]


def test_a_kick_never_kills() -> None:
    state, level = _room(chest=False, strength=95)
    hero = state.player()
    hero.stats.update(str=3.0, hp=5.0, level=20.0)
    hero.state["skills"] = {}
    rng = Rng(1)
    for _ in range(60):
        level.set_tile(4, 3, LOCKED)
        kick(state, level, (4, 3), rng)
    assert hero.stats["hp"] == 1.0


def test_j_asks_and_kicks_without_using_lockpicks() -> None:
    state, _ = _room(chest=True)
    screen = BufferScreen(80, 25, keys=["DOWN", "j"])
    engine = GameEngine(state, RULES, screen)
    before = lockpicks(state)
    assert engine.handle_player_key("j") == 100
    assert "Pick the lock" in screen.render_text() and "Kick the locked" in screen.render_text()
    assert lockpicks(state) == before


def test_locks_get_stronger_with_the_hero_and_look_tells_the_odds() -> None:
    low = [lock_strength(1, Rng(s)) for s in range(50)]
    high = [lock_strength(20, Rng(s)) for s in range(50)]
    assert max(low) < min(high) and max(high) <= 95
    state, level = _room(chest=False, strength=61)
    level.visible.add((4, 3))
    assert "lock 61" in str(look_at(state, 4, 3, RDEF))


def test_a_locked_chest_does_not_plug_a_passage() -> None:
    _, level = _room(chest=False)
    level.set_tile(4, 3, "floor")
    assert not plugs_way(level, TDEFS, (4, 3))
    for y in (1, 2, 4, 5):
        level.set_tile(4, y, "wall")
    assert plugs_way(level, TDEFS, (4, 3))


@pytest.mark.parametrize("seed", range(1, 13))
def test_floors_have_locks_but_exits_and_water_stay_open(seed: int) -> None:
    state = new_game(RULES, seed=seed)
    here = provide_location_level(
        state, state.current_level(), {"pos": [1, 1], "loc_kind": "dungeon"}, RDEF
    )
    locked = 0
    while here is not None:
        level = state.levels[here[0]]
        assert Level.from_dict(level.to_dict()).locks == level.locks
        doors = {
            f"{x},{y}"
            for y in range(level.height)
            for x in range(level.width)
            if level.tile_at(x, y) == LOCKED
        }
        assert doors == set(level.locks)
        locked += len(doors)
        ways = [(e["pos"][0], e["pos"][1]) for e in level.exits]
        reached = _reach(level, TDEFS, ways)
        chests = {
            e.pos[1:] for e in state.entities.items_on(level.id) if e.pos and e.state.get("lock")
        }
        assert set(ways) <= reached
        assert set(_beside_water(level, TDEFS)) & reached
        assert not any(plugs_way(level, TDEFS, c) for c in chests)
        down = next((e for e in level.exits if e.get("kind") == "down"), None)
        here = provide_location_level(state, level, down, RDEF) if down else None
    assert locked


def test_new_heroes_carry_a_stack_of_lockpicks() -> None:
    for class_def in RDEF["classes"]:
        state = new_game(RULES, seed=2, class_id=class_def["id"])
        stack = _pick_stack(state)
        assert stack is not None and item_qty(stack) == 3
