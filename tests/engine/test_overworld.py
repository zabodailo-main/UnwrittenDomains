"""Integration tests for chunked overworld streaming and multi-level transitions."""

from __future__ import annotations

import pytest

from udom.engine import cues
from udom.engine.actions import ascend_or_leave, descend_or_enter, move_or_bump
from udom.engine.entities import EntityStore
from udom.engine.game import GameState
from udom.engine.level import (
    Overworld,
    ensure_overworld_chunk,
    handle_overworld_edge,
    provide_location_level,
)
from udom.engine.rng import RngManager
from udom.rules.client import InProcessRules


def _make_world() -> tuple[GameState, InProcessRules]:
    rules = InProcessRules()
    rdef = rules.define()
    store = EntityStore()
    state = GameState(
        run_id="ow_test",
        seed=777,
        entities=store,
        overworld=Overworld(chunk_size=(64, 32)),
        rng=RngManager(777),
    )
    start = ensure_overworld_chunk(state, 0, 0, rdef)
    state.current_level_id = start.id
    hero = store.create(
        "actor",
        "Hero",
        "@",
        "white",
        pos=(start.id, 32, 16),
        tags={"player"},
        stats={"hp": 30, "hp_max": 30, "str": 10, "dex": 10},
        faction="player",
    )
    state.player_id = hero.id
    return state, rules


def _road_at(
    state: GameState, level_id: str, *, x: int | None = None, y: int | None = None
) -> int:
    """Return where the road crosses the column ``x`` or the row ``y``."""
    level = state.levels[level_id]
    if x is not None:
        return next(yy for yy in range(level.height) if level.tile_at(x, yy) == "road")
    assert y is not None
    return next(xx for xx in range(level.width) if level.tile_at(xx, y) == "road")


def test_walk_across_four_chunks_and_cache() -> None:
    state, rules = _make_world()
    hero = state.player()
    # Walk east along the road off chunk (0,0) into (1,0).
    hero.pos = ("ow:0,0", 63, _road_at(state, "ow:0,0", x=63))
    res = move_or_bump(state, hero.id, 1, 0, rules, edge_transition=handle_overworld_edge)
    assert res.transitioned
    assert state.current_level_id == "ow:1,0"
    assert (2, 0) in state.overworld.frontier

    # Walk south from (1,0) into (1,1).
    hero.pos = ("ow:1,0", _road_at(state, "ow:1,0", y=31), 31)
    assert move_or_bump(
        state, hero.id, 0, 1, rules, edge_transition=handle_overworld_edge
    ).transitioned
    assert state.current_level_id == "ow:1,1"

    # Walk west into (0,1).
    hero.pos = ("ow:1,1", 0, _road_at(state, "ow:1,1", x=0))
    assert move_or_bump(
        state, hero.id, -1, 0, rules, edge_transition=handle_overworld_edge
    ).transitioned
    assert state.current_level_id == "ow:0,1"

    # Walk north back into cached (0,0).
    orig_id = state.overworld.chunks[(0, 0)]
    hero.pos = ("ow:0,1", _road_at(state, "ow:0,1", y=0), 0)
    assert move_or_bump(
        state, hero.id, 0, -1, rules, edge_transition=handle_overworld_edge
    ).transitioned
    assert state.current_level_id == orig_id
    assert len(state.overworld.chunks) == 4


def test_enter_exit_town_and_multilevel_dungeon(monkeypatch: pytest.MonkeyPatch) -> None:
    heard: list[str] = []
    monkeypatch.setattr(cues, "_listener", lambda _state, name, _who: heard.append(name))
    state, rules = _make_world()
    hero = state.player()
    ow = state.levels["ow:0,0"]

    # Enter town on (0,0) and return.
    town_ex = next(e for e in ow.exits if e.get("loc_kind") == "town")
    tx, ty = town_ex["pos"]
    hero.pos = (ow.id, tx, ty)
    assert descend_or_enter(
        state, hero.id, rules, level_provider=provide_location_level
    ).transitioned
    assert state.levels[state.current_level_id].kind == "town"
    assert ascend_or_leave(state, hero.id, rules).transitioned
    assert hero.pos == (ow.id, tx, ty)

    # Enter dungeon depth 1 -> descend depth 2 -> descend depth 3 -> climb back out.
    dng_ex = next(e for e in ow.exits if e.get("loc_kind") == "dungeon")
    dx, dy = dng_ex["pos"]
    hero.pos = (ow.id, dx, dy)
    assert descend_or_enter(
        state, hero.id, rules, level_provider=provide_location_level
    ).transitioned
    d1_id = state.current_level_id
    d1 = state.levels[d1_id]
    down1 = next(e for e in d1.exits if e.get("kind") == "down")
    hero.pos = (d1_id, down1["pos"][0], down1["pos"][1])
    assert descend_or_enter(
        state, hero.id, rules, level_provider=provide_location_level
    ).transitioned
    d2_id = state.current_level_id
    d2 = state.levels[d2_id]
    assert d2.depth == 2
    assert d2.danger == d1.danger + 1

    # Climb back up to depth 1, then out to exact overworld tile.
    up2 = next(e for e in d2.exits if e.get("kind") == "up")
    hero.pos = (d2_id, up2["pos"][0], up2["pos"][1])
    assert ascend_or_leave(state, hero.id, rules).transitioned
    assert state.current_level_id == d1_id

    up1 = next(e for e in d1.exits if e.get("kind") == "up")
    hero.pos = (d1_id, up1["pos"][0], up1["pos"][1])
    assert ascend_or_leave(state, hero.id, rules).transitioned
    assert hero.pos == (ow.id, dx, dy)
    ways = [name for name in heard if name == "gate" or name.startswith("stairs")]
    assert ways == ["gate"] * 2 + ["stairs_down"] * 2 + ["stairs_up"] * 2


def test_leave_town_via_border_and_ascend() -> None:
    state, rules = _make_world()
    hero = state.player()
    ow = state.levels["ow:0,0"]
    town_ex = next(e for e in ow.exits if e.get("loc_kind") == "town")
    tx, ty = town_ex["pos"]

    # Enter town, move to south border, walk off edge -> back on overworld.
    hero.pos = (ow.id, tx, ty)
    assert descend_or_enter(
        state, hero.id, rules, level_provider=provide_location_level
    ).transitioned
    town = state.levels[state.current_level_id]
    assert town.kind == "town"
    hero.pos = (town.id, town.width // 2, town.height - 1)
    assert move_or_bump(
        state, hero.id, 0, 1, rules, edge_transition=handle_overworld_edge
    ).transitioned
    assert hero.pos == (ow.id, tx, ty)

    # Re-enter town, stand on south border, press '<' -> back on overworld.
    assert descend_or_enter(
        state, hero.id, rules, level_provider=provide_location_level
    ).transitioned
    hero.pos = (town.id, town.width // 2, town.height - 1)
    assert ascend_or_leave(state, hero.id, rules).transitioned
    assert hero.pos == (ow.id, tx, ty)
