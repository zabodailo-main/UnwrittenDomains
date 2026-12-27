"""Tests for all 19 closed effect ops and invalid-op rejection."""

from __future__ import annotations

import math

from udom.engine.entities import EntityStore
from udom.engine.game import GameState
from udom.engine.level import Level
from udom.engine.ops import apply_ops
from udom.engine.rng import RngManager
from udom.rules.api import ops

RULES_DEF = {
    "life_stat": "hp",
    "stats": [
        {"id": "str", "min": 1, "max": 99},
        {"id": "hp", "min": 0, "max": 999, "max_stat": "hp_max"},
        {"id": "hp_max", "min": 1, "max": 999},
        {"id": "xp", "min": 0, "max": 100000},
    ],
    "terrain": [
        {"id": "floor", "passable": True, "transparent": True},
        {"id": "wall", "passable": False, "transparent": False},
    ],
    "statuses": [{"id": "poisoned", "max_turns": 50}],
    "item_templates": [{"id": "potion", "name": "Potion", "glyph": "!", "color": "red"}],
    "monster_templates": [
        {
            "id": "rat",
            "name": "Rat",
            "glyph": "r",
            "color": "brown",
            "stats": {"hp": 5, "hp_max": 5},
        }
    ],
    "piety": {"min": -100, "max": 100},
}


def _make_state() -> tuple[GameState, int, int]:
    store = EntityStore()
    hero = store.create(
        "actor",
        "Hero",
        "@",
        "white",
        pos=("lvl:0", 2, 2),
        stats={"str": 10, "hp": 20, "hp_max": 25, "xp": 0},
    )
    foe = store.create(
        "actor",
        "Rat",
        "r",
        "brown",
        pos=("lvl:0", 3, 2),
        stats={"str": 4, "hp": 10, "hp_max": 10},
    )
    terrain = ["floor"] * (10 * 10)
    terrain[0] = "wall"
    lvl = Level(
        id="lvl:0", kind="dungeon", name="Test", danger=1, width=10, height=10, terrain=terrain
    )
    state = GameState(
        run_id="t",
        seed=1,
        player_id=hero.id,
        current_level_id="lvl:0",
        entities=store,
        levels={"lvl:0": lvl},
        rng=RngManager(1),
    )
    return state, hero.id, foe.id


def test_all_valid_ops() -> None:
    state, hero_id, foe_id = _make_state()
    res = apply_ops(
        state,
        [
            ops.damage(foe_id, 4, "physical", hero_id),
            ops.heal(hero_id, 100),  # capped at hp_max=25
            ops.mod_stat(hero_id, "str", 2),
            ops.set_stat(hero_id, "str", 15),
            ops.add_status(foe_id, "poisoned", 5, {"dmg": 1}),
            ops.remove_status(foe_id, "poisoned"),
            ops.move(hero_id, (2, 3)),
            ops.knockback(foe_id, (2, 2), 2),
            ops.spawn("rat", (7, 7), "hostile"),
            ops.give_item(hero_id, template_id="potion", count=2),
            ops.take_item(hero_id, template_id="potion", count=1),
            ops.set_state(hero_id, "blessed", True),
            ops.grant_xp(hero_id, 25),
            ops.piety("sol", 10),
            ops.reveal(pos=(5, 5), radius=1),
            ops.message("A battle begins."),
            ops.chronicle("kill", "Slew a rat.", 0.3, ["combat"]),
            ops.destroy(foe_id),
            ops.noop(),
        ],
        RULES_DEF,
    )
    assert res.rejected == []
    assert res.applied == 19
    hero = state.entities.require(hero_id)
    assert hero.stats["hp"] == 25.0
    assert hero.stats["str"] == 15.0
    assert hero.stats["xp"] == 25.0
    assert hero.pos == ("lvl:0", 2, 3)
    assert len(hero.inventory) == 1
    assert hero.state["blessed"] is True
    assert state.piety["sol"] == 10
    assert state.entities.get(foe_id) is None
    assert len(res.spawned_ids) == 3  # 1 rat + 2 potions
    assert state.levels["lvl:0"].is_remembered(5, 5)
    assert [m.text for m in state.story_messages()] == ["A battle begins."]
    assert state.messages[0].text == "Rat takes 4 physical damage | HP 10->6/10"
    assert len(state.chronicle) == 1


def test_invalid_ops_rejected_without_crash() -> None:
    state, hero_id, _ = _make_state()
    bad_ops = [
        "not a dict",
        {"op": "explode"},
        {"op": "damage", "target": 9999, "amount": 5},
        {"op": "damage", "target": hero_id, "amount": math.nan},
        {"op": "damage", "target": hero_id, "amount": -3},
        {"op": "heal", "target": hero_id, "amount": 5, "stat": "bogus"},
        {"op": "mod_stat", "target": hero_id, "stat": "bogus", "delta": 1},
        {"op": "set_stat", "target": hero_id, "stat": "str", "value": math.inf},
        {"op": "add_status", "target": hero_id, "status": "bogus", "turns": 3},
        {"op": "add_status", "target": hero_id, "status": "poisoned", "turns": 0},
        {"op": "move", "target": hero_id, "pos": (0, 0)},  # wall
        {"op": "move", "target": hero_id, "pos": (99, 99)},  # OOB
        {"op": "spawn", "template_id": "dragon_missing", "pos": (4, 4)},
        {"op": "spawn", "template_id": "rat", "pos": (0, 0)},  # wall
        {"op": "set_state", "target": hero_id, "key": "bad", "value": object()},
        {"op": "message", "text": "x" * 201},
        {"op": "destroy", "target": hero_id},  # cannot destroy player
        {"op": "give_item", "target": hero_id, "template_id": "nope"},
        {"op": "take_item", "target": hero_id, "template_id": "potion"},
        {"op": "grant_xp", "target": hero_id, "amount": -5},
    ]
    res = apply_ops(state, bad_ops, RULES_DEF)
    assert res.applied == 0
    assert len(res.rejected) == len(bad_ops)
