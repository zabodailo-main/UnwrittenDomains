"""Integration tests driving scripted action sequences against The Old Law."""

from __future__ import annotations

from udom.engine.actions import (
    ascend_or_leave,
    descend_or_enter,
    drop,
    equip,
    look_at,
    move_or_bump,
    pickup,
    throw_or_shoot,
    tick_actor_turn,
    unequip,
    use_ability,
    use_item,
    wait,
)
from udom.engine.entities import EntityStore
from udom.engine.game import GameState
from udom.engine.level import Level
from udom.engine.rng import Rng, RngManager
from udom.rules.api import Rng as ApiRng
from udom.rules.client import InProcessRules


def _setup_arena() -> tuple[GameState, InProcessRules, int]:
    rules = InProcessRules()
    rdef = rules.define()
    store = EntityStore()
    ch = rules.create_character("human", "fighter", ApiRng(42))
    hero = store.create(
        "actor",
        "Hero",
        "@",
        "white",
        pos=("lvl:1", 2, 2),
        tags={"player"},
        stats=ch["stats"],
        state=ch["state"],
        faction="player",
    )
    items_by_id = {t["id"]: t for t in rdef["item_templates"]}
    for tid in ch["inventory"]:
        tpl = items_by_id[tid]
        it = store.create(
            "item",
            tpl["name"],
            tpl["glyph"],
            tpl["color"],
            pos=None,
            template_id=tid,
            tags=set(tpl.get("tags", ())),
            stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
        )
        hero.inventory.append(it.id)

    terrain = ["floor"] * (12 * 10)
    terrain[9 * 12 + 0] = "wall"
    lvl1 = Level(
        id="lvl:1",
        kind="dungeon",
        name="Upper Crypt",
        danger=1,
        width=12,
        height=10,
        terrain=terrain,
    )
    lvl1.set_tile(4, 2, "door_closed")
    lvl1.set_tile(8, 2, "stairs_down")
    lvl1.exits.append({"pos": [8, 2], "kind": "down", "to_level": "lvl:2", "to_pos": [1, 1]})

    lvl2 = Level(
        id="lvl:2",
        kind="dungeon",
        name="Lower Crypt",
        danger=2,
        width=10,
        height=10,
        terrain=["floor"] * 100,
    )
    lvl2.set_tile(1, 1, "stairs_up")
    lvl2.exits.append({"pos": [1, 1], "kind": "up", "to_level": "lvl:1", "to_pos": [8, 2]})

    state = GameState(
        run_id="act_test",
        seed=99,
        player_id=hero.id,
        current_level_id="lvl:1",
        entities=store,
        levels={"lvl:1": lvl1, "lvl:2": lvl2},
        rng=RngManager(99),
    )
    assert isinstance(state.rng.stream("combat"), Rng)
    return state, rules, hero.id


def test_scripted_dungeon_actions() -> None:
    state, rules, hero_id = _setup_arena()
    rdef = rules.define()
    hero = state.entities.require(hero_id)

    # Equip starting sword, unequip, re-equip.
    sword_id = next(
        iid for iid in hero.inventory if state.entities.require(iid).template_id == "short_sword"
    )
    assert equip(state, hero_id, sword_id, rdef).ok
    assert hero.equipment["main_hand"] == sword_id
    assert unequip(state, hero_id, "main_hand").ok
    assert "main_hand" not in hero.equipment
    assert equip(state, hero_id, sword_id, rdef).ok

    # Drop and pick up sword.
    assert drop(state, hero_id, sword_id).ok
    assert sword_id not in hero.inventory
    assert pickup(state, hero_id, sword_id).ok
    assert sword_id in hero.inventory

    # Move, open closed door, step onto stairs, descend & ascend.
    assert move_or_bump(state, hero_id, 1, 0, rules).ok  # (3, 2)
    assert move_or_bump(state, hero_id, 1, 0, rules).ok  # opens door at (4, 2)
    assert state.levels["lvl:1"].tile_at(4, 2) == "door_open"
    for _ in range(5):
        assert move_or_bump(state, hero_id, 1, 0, rules).ok
    assert hero.pos == ("lvl:1", 8, 2)
    assert descend_or_enter(state, hero_id, rules).transitioned
    assert state.current_level_id == "lvl:2"
    assert ascend_or_leave(state, hero_id, rules).transitioned
    assert state.current_level_id == "lvl:1"

    # Wait & look.
    assert wait(state, hero_id, rules).ok
    state.levels["lvl:1"].mark_visible([(8, 2)])
    info = look_at(state, 8, 2, rdef)
    assert info["seen"] and info["terrain"] == "stairs_down"


def test_combat_kill_ability_and_consumable() -> None:
    state, rules, hero_id = _setup_arena()
    rdef = rules.define()
    hero = state.entities.require(hero_id)
    hero.pos = ("lvl:1", 2, 2)
    sword_id = next(
        iid for iid in hero.inventory if state.entities.require(iid).template_id == "short_sword"
    )
    equip(state, hero_id, sword_id, rdef)

    # Spawn a weak rat adjacent and kill it with bumps + power strike.
    rat = state.entities.create(
        "actor",
        "Cave Rat",
        "r",
        "brown",
        pos=("lvl:1", 3, 2),
        template_id="cave_rat",
        tags={"beast"},
        stats={"hp": 6, "hp_max": 6, "str": 4, "dex": 6, "xp_value": 70, "danger": 1},
        faction="hostile",
        ai="chase",
    )
    hero.stats["hp"] = 15.0
    potion_id = next(
        iid for iid in hero.inventory if state.entities.require(iid).template_id == "healing_potion"
    )
    assert use_item(state, hero_id, potion_id, rules).ok
    assert hero.stats["hp"] > 15.0

    # Use ability on adjacent rat.
    use_ability(state, hero_id, "power_strike", (3, 2), rules)
    for _ in range(10):
        if state.entities.get(rat.id) is None:
            break
        move_or_bump(state, hero_id, 1, 0, rules)
    assert state.entities.get(rat.id) is None
    assert hero.stats["level"] >= 2.0  # 70 XP crosses level 2 (60 XP)

    # Ranged throw.
    arrow = state.entities.create(
        "item",
        "Throwing Knife",
        "-",
        "grey",
        pos=None,
        template_id="throwing_knife",
        tags={"ammo", "throwable"},
        stats={"dmg_min": 2, "dmg_max": 4, "range": 7},
    )
    hero.inventory.append(arrow.id)
    # Closed door at (4, 2) blocks LOS; open tile at (6, 4) succeeds.
    assert not throw_or_shoot(state, hero_id, arrow.id, (6, 2), rules).ok
    assert throw_or_shoot(state, hero_id, arrow.id, (6, 4), rules).ok
    assert arrow.pos == ("lvl:1", 6, 4)

    # Tick status expiration.
    hero.statuses["hasted"] = {"turns_left": 1, "data": {}}
    tick_actor_turn(state, hero_id, rules)
    assert "hasted" not in hero.statuses
