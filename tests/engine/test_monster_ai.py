"""Scenario tests for all tag-driven monster AI behaviors."""

from __future__ import annotations

from udom.engine.entities import EntityStore
from udom.engine.game import GameState
from udom.engine.level import Level
from udom.engine.monster_ai import run_monster_turn
from udom.engine.rng import RngManager
from udom.rules.client import InProcessRules


def _arena() -> tuple[GameState, InProcessRules, int]:
    rules = InProcessRules()
    store = EntityStore()
    lvl = Level(
        id="arena",
        kind="dungeon",
        name="Arena",
        danger=1,
        width=16,
        height=10,
        terrain=["floor"] * 160,
    )
    hero = store.create(
        "actor",
        "Hero",
        "@",
        "white",
        pos=("arena", 5, 5),
        tags={"player"},
        stats={"hp": 60, "hp_max": 60, "str": 10, "dex": 10, "armor": 2, "level": 1},
        faction="player",
    )
    state = GameState(
        run_id="ai",
        seed=12,
        player_id=hero.id,
        current_level_id="arena",
        entities=store,
        levels={"arena": lvl},
        rng=RngManager(12),
    )
    return state, rules, hero.id


def test_chase_closes_distance() -> None:
    state, rules, _ = _arena()
    rat = state.entities.create(
        "actor",
        "Rat",
        "r",
        "brown",
        pos=("arena", 8, 5),
        stats={"hp": 10, "hp_max": 10, "atk": 3},
        faction="hostile",
        ai="chase",
    )
    run_monster_turn(state, rat.id, rules)
    assert rat.pos == ("arena", 7, 5)


def test_flee_low_hp_retreats() -> None:
    state, rules, _ = _arena()
    gob = state.entities.create(
        "actor",
        "Goblin",
        "g",
        "green",
        pos=("arena", 6, 5),
        stats={"hp": 2, "hp_max": 10, "atk": 3},
        faction="hostile",
        ai="flee_low_hp",
    )
    run_monster_turn(state, gob.id, rules)
    assert gob.pos is not None and gob.pos[1] > 6


def test_ranged_kite_backs_off_and_shoots() -> None:
    state, rules, _ = _arena()
    archer = state.entities.create(
        "actor",
        "Kobold",
        "k",
        "yellow",
        pos=("arena", 6, 5),
        stats={"hp": 10, "hp_max": 10, "atk": 4, "dex": 12},
        faction="hostile",
        ai="ranged_kite",
    )
    # Adjacent -> backs off.
    run_monster_turn(state, archer.id, rules)
    assert archer.pos is not None and archer.pos[1] > 6

    # At range -> fires missile (either hits or logs miss).
    archer.pos = ("arena", 9, 5)
    before_msgs = len(state.messages)
    run_monster_turn(state, archer.id, rules)
    assert archer.pos == ("arena", 9, 5)
    assert len(state.messages) > before_msgs


def test_pack_alerts_nearby_allies() -> None:
    state, rules, _ = _arena()
    w1 = state.entities.create(
        "actor",
        "Wolf A",
        "w",
        "white",
        pos=("arena", 8, 5),
        tags={"pack"},
        stats={"hp": 12, "hp_max": 12, "atk": 4},
        faction="hostile",
        ai="pack",
    )
    w2 = state.entities.create(
        "actor",
        "Wolf B",
        "w",
        "white",
        pos=("arena", 12, 5),
        tags={"pack"},
        stats={"hp": 12, "hp_max": 12, "atk": 4},
        faction="hostile",
        ai="pack",
    )
    assert not w2.state.get("alerted")
    run_monster_turn(state, w1.id, rules)
    assert w2.state.get("alerted") is True


def test_wander_moves_without_chasing_far_player() -> None:
    state, rules, _ = _arena()
    beetle = state.entities.create(
        "actor",
        "Beetle",
        "b",
        "grey",
        pos=("arena", 12, 5),
        stats={"hp": 12, "hp_max": 12, "atk": 3},
        faction="hostile",
        ai="wander",
    )
    start = beetle.pos
    run_monster_turn(state, beetle.id, rules)
    assert beetle.pos != start
