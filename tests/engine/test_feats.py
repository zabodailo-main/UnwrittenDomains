"""Tests for what skills at their pinnacle do by chance. The chance is 100% here."""

from __future__ import annotations

from typing import Any

import pytest

from udom.engine import feats
from udom.engine.actions import (
    check_level_up,
    kick_lock,
    move_or_bump,
    pickup,
    throw_or_shoot,
    use_item,
)
from udom.engine.entities import Entity
from udom.engine.game import GameState, new_game, update_fov
from udom.engine.monster_ai import run_monster_turn
from udom.engine.ops import apply_ops
from udom.engine.pinnacles import (
    BOONS,
    FEATS,
    PINNACLE_KEY,
    draw_boons,
    settle_pinnacles,
    world_boons,
)
from udom.engine.save import deserialize_state, serialize_state
from udom.engine.skills import SKILLS
from udom.engine.trade import buy
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.client import InProcessRules

ATTRS = ("str", "dex", "con", "int", "wil", "cha", "luck")


def _game(*keys: str) -> tuple[InProcessRules, GameState]:
    """Return a hero with these feats alone in a bare room."""
    rules = InProcessRules()
    state = new_game(rules, seed=11)
    hero, level = state.player(), state.current_level()
    for ent in list(state.entities.on_level(level.id)):
        if ent.id != hero.id:
            state.entities.remove(ent.id)
    for y in range(1, 12):
        for x in range(1, 20):
            level.set_tile(x, y, "floor")
    hero.pos = (level.id, 5, 5)
    hero.stats.update(hp=50, hp_max=100)
    hero.state[PINNACLE_KEY] = {
        skill.id: {"key": key, "amount": 100} for skill, key in zip(SKILLS, keys, strict=False)
    }
    update_fov(state, rules.define())
    return rules, state


def _foe(state: GameState, x: int, y: int, *, hp: float = 500, **extra: Any) -> Entity:
    return state.entities.create(
        "actor", "Ghoul", "g", "red", pos=(state.current_level_id, x, y), faction="hostile",
        stats={"hp": hp, "hp_max": hp, "atk": 6, "def": 0, "danger": 2, "level": 2},
        ai="chase", state={"alerted": True, **extra},
    )  # fmt: skip


def _hit(state: GameState, target: Entity, amount: float = 10) -> list[dict[str, Any]]:
    return [{"op": "damage", "target": target.id, "amount": amount, "source": state.player_id}]


def _item(state: GameState, rules: InProcessRules, want: str) -> Entity:
    tpl = next(t for t in rules.define()["item_templates"] if want in t.get("stats", {}))
    hero = state.player()
    assert hero.pos is not None
    return spawn_entity_from_template(state.entities, "item", tpl, *hero.pos)


def _log(state: GameState) -> str:
    return "\n".join(m.text for m in state.messages)


def test_every_skill_has_feats_and_most_draws_give_one() -> None:
    ids = [s.id for s in SKILLS]
    for skill in ids:
        assert sum(skill in b.kin for b in FEATS.values()) >= 3
    drawn = [b["key"] in FEATS for seed in range(100) for b in draw_boons(seed, ids).values()]
    assert 0.65 < sum(drawn) / len(drawn) < 0.85


def test_a_world_from_before_the_feats_draws_again() -> None:
    _, state = _game()
    flat = {
        s.id: next(k for k, b in BOONS.items() if s.id in b.kin and k not in FEATS) for s in SKILLS
    }
    state.world_concept[PINNACLE_KEY] = {
        s: {"key": k, "amount": BOONS[k].low} for s, k in flat.items()
    }
    settle_pinnacles(state)
    boons = world_boons(state.world_concept)
    assert any(b["key"] in FEATS for b in boons.values())
    settle_pinnacles(state)
    assert world_boons(state.world_concept) == boons


@pytest.mark.parametrize(
    ("key", "skill"), [("behead", "melee"), ("headshot", "small_guns"), ("ambush", "big_guns")]
)
def test_deadly_feats_end_it_at_once_but_not_for_a_boss(key: str, skill: str) -> None:
    rules, state = _game(key)
    rdef = rules.define()
    foe = _foe(state, 6, 5, alerted=False)
    assert feats.strike(state, _hit(state, foe), foe, skill, rdef)[0]["amount"] == 500
    state.player().stats["level"] = 39  # Where the hero's hits do much less.
    weak = _foe(state, 5, 6, alerted=False)
    apply_ops(state, feats.strike(state, _hit(state, weak), weak, skill, rdef), rdef)
    assert weak.stats["hp"] == 0
    boss = _foe(state, 6, 6, alerted=False, boss=True)
    assert feats.strike(state, _hit(state, boss), boss, skill, rdef)[0]["amount"] == 30
    foe.state["alerted"] = True
    awake = feats.strike(state, _hit(state, foe), foe, skill, rdef)[0]["amount"]
    assert awake == (10 if key == "ambush" else 500)
    assert feats.strike(state, [], foe, skill, rdef) == []


def test_blows_and_throws_reach_the_feats_through_the_game() -> None:
    for key in ("behead", "headshot"):
        rules, state = _game(key)
        foe = _foe(state, 6, 5)
        for _ in range(40):
            if state.entities.get(foe.id) is None:
                break
            if key == "behead":
                move_or_bump(state, state.player_id, 1, 0, rules)
                continue
            knife = state.entities.create(
                "item", "Knife", ")", "white", tags={"thrown", "weapon"},
                stats={"dmg_min": 1, "dmg_max": 2, "range": 8},
            )  # fmt: skip
            state.player().inventory.append(knife.id)
            throw_or_shoot(state, state.player_id, knife.id, (6, 5), rules)
        assert state.entities.get(foe.id) is None
        assert f"{FEATS[key].title}!" in _log(state)


def test_blows_and_shots_reach_others() -> None:
    for key, skill, amount in (
        ("whirlwind", "melee", 10),
        ("ricochet", "small_guns", 10),
        ("explosion", "big_guns", 5),
    ):
        rules, state = _game(key)
        foe, near = _foe(state, 6, 5), _foe(state, 6, 6)
        _foe(state, 15, 10)
        _foe(state, 6, 4).faction = "peaceful"
        ops = feats.strike(state, _hit(state, foe), foe, skill, rules.define())
        more = {op["target"]: op["amount"] for op in ops[1:] if op["op"] == "damage"}
        assert more == {near.id: amount}, key


def _attacked(key: str, *, hp: float = 500) -> tuple[GameState, Entity]:
    rules, state = _game(key)
    foe = _foe(state, 6, 5, hp=hp)
    foe.stats["atk"] = 12
    for _ in range(60):
        if FEATS[key].title in _log(state):
            break
        state.player().stats["hp"] = 50
        run_monster_turn(state, foe.id, rules)
    assert FEATS[key].title in _log(state)
    return state, foe


def test_hits_on_the_hero_can_come_to_nothing_or_come_back() -> None:
    for key in ("not_today", "side_step"):
        state, _ = _attacked(key)
        assert state.player().stats["hp"] == 50
    state, foe = _attacked("porcupine", hp=1)
    assert state.entities.get(foe.id) is None
    assert state.player().state["kills"] == 1 and state.alive
    state, foe = _attacked("scars")
    assert state.player().stats["hp_max"] == 101
    again = [{**_hit(state, state.player())[0], "source": foe.id}]
    assert feats.suffer(state, again, foe, InProcessRules().define()) == again


def test_a_vanished_hero_is_left_alone_until_the_next_hit() -> None:
    state, foe = _attacked("vanish")
    assert not foe.state["alerted"]
    assert feats.overlooks(state, foe, True)
    feats.provoke(state, foe)
    assert not feats.overlooks(state, foe, True)


def test_a_charmed_enemy_attacks_only_after_a_hit() -> None:
    rules, state = _game("let_us_talk")
    foe, boss = _foe(state, 6, 5, alerted=False), _foe(state, 5, 6, alerted=False, boss=True)
    for _ in range(20):
        run_monster_turn(state, foe.id, rules)
    assert state.player().stats["hp"] == 50
    assert not feats.overlooks(state, boss, True)
    feats.provoke(state, foe)
    assert not feats.overlooks(state, foe, True) and foe.state["alerted"]


def test_healing_feats() -> None:
    for key in ("miracle", "steady_hands"):
        rules, state = _game(key)
        potion, hero = _item(state, rules, "heal_hp"), state.player()
        hero.inventory.append(potion.id)
        hero.stats["hp"] = 1
        hero.statuses["poisoned"] = {"turns_left": 5, "data": {}}
        use_item(state, hero.id, potion.id, rules)
        cured = hero.stats["hp"] == hero.stats["hp_max"] and "poisoned" not in hero.statuses
        assert cured == (key == "miracle")
        assert (potion.id in hero.inventory) == (key == "steady_hands")
        assert (state.entities.get(potion.id) is potion) == (key == "steady_hands")


def test_abilities_hit_twice_leap_and_cost_nothing() -> None:
    for key in ("echo", "chain", "free_magic"):
        rules, state = _game(key)
        foe, other = _foe(state, 7, 5), _foe(state, 8, 6)
        ops = feats.cast(state, _hit(state, foe), ("en", 4), rules.define())
        hurt = [op["target"] for op in ops if op["op"] == "damage"]
        back = [op["delta"] for op in ops if op["op"] == "mod_stat"]
        want = {"echo": [foe.id] * 2, "chain": [foe.id, other.id], "free_magic": [foe.id]}
        assert hurt == want[key]
        assert back == ([4] if key == "free_magic" else [])


def test_the_dead_leave_more() -> None:
    for key in ("two_pockets", "butcher", "heirloom"):
        rules, state = _game(key)
        foe = _foe(state, 6, 5)
        assert foe.pos is not None
        assert feats.spoils(state, foe, 7, rules.define()) == 7
        left = state.entities.at(*foe.pos, kind="item")
        assert len(left) == 1, key
        assert bool(left[0].state.get("unique")) == (key == "heirloom")
    rules, state = _game("gold_teeth")
    assert feats.spoils(state, _foe(state, 6, 5), 7, rules.define()) == 70


def test_one_lock_opens_them_all() -> None:
    rules, state = _game("open_sesame")
    level = state.current_level()
    for x in (6, 12):
        level.set_tile(x, 5, "door_locked")
        level.locks[f"{x},5"] = 1
    for _ in range(60):
        if level.tile_at(6, 5) != "door_locked":
            break
        kick_lock(state, rules.define(), (6, 5))
        state.player().stats["hp"] = 50
    assert level.tile_at(12, 5) == "door_closed" and not level.locks


def test_a_new_place_is_sensed_once() -> None:
    rules, state = _game("sixth_sense", "hidden_cache")
    level = state.current_level()
    for ent in state.entities.items_on(level.id):
        state.entities.remove(ent.id)
    level.kind = "dungeon"
    state.player().state["sensed"] = []
    update_fov(state, rules.define())
    update_fov(state, rules.define())
    chests = [e for e in state.entities.items_on(level.id) if "container" in e.tags]
    assert len(chests) == 1 and len(level.memory) == level.width * level.height
    again = deserialize_state(serialize_state(state))
    assert again.player().state["sensed"] == [level.id]


def test_found_gear_gets_one_more_bonus_once() -> None:
    rules, state = _game("hidden_quality")
    hero = state.player()
    armor = _item(state, rules, "armor")
    before = set(armor.stats)
    for _ in range(2):
        armor.pos = hero.pos
        hero.inventory = [i for i in hero.inventory if i != armor.id]
        pickup(state, hero.id, rules_def=rules.define())
        (bonus,) = set(armor.stats) - before
        assert bonus.endswith("_bonus") and armor.stats[bonus] > 0


def test_shop_feats_happen_once_per_delivery() -> None:
    for key in ("on_the_house", "one_more"):
        rules, state = _game(key)
        hero = state.player()
        seller = state.entities.create(
            "actor", "Trader", "@", "green", pos=(state.current_level_id, 6, 5),
            tags={"merchant"}, faction="peaceful", state={"stocked": 3},
        )  # fmt: skip
        for _ in range(5):
            ware = _item(state, rules, "heal_hp")
            ware.pos = None
            seller.inventory.append(ware.id)
        hero.stats["gold"] = 9999
        size, paid = len(hero.inventory), []
        for _ in range(2):
            purse = hero.stats["gold"]
            buy(state, seller, seller.inventory[0], rules)
            paid.append(purse - hero.stats["gold"])
        assert (paid[0] == 0) == (key == "on_the_house") and paid[1] > 0
        assert len(hero.inventory) - size == (3 if key == "one_more" else 2)


def test_reading_feats() -> None:
    rules, state = _game("between_lines")
    hero = state.player()
    before = sum(hero.stats.get(a, 0) for a in ATTRS)
    feats.after_reading(state, rules.define())
    assert sum(hero.stats.get(a, 0) for a in ATTRS) == before + 1
    rules, state = _game("read_aloud")
    foe = _foe(state, 7, 5)
    energy = foe.energy
    feats.after_reading(state, rules.define())
    assert foe.energy == energy - 300


def test_a_hero_without_feats_gets_none() -> None:
    rules, state = _game()
    foe = _foe(state, 6, 5)
    ops = _hit(state, foe)
    assert feats.strike(state, ops, foe, "melee", rules.define()) == ops
    assert not any(feats.fires(state, k) for k in FEATS)


def test_a_new_level_reveals_a_bonus_in_worn_gear() -> None:
    rules, state = _game("second_look")
    hero = state.player()
    worn = {i: dict(state.entities.get(i).stats) for i in hero.equipment.values()}
    hero.stats["xp"] = rules.define()["xp_table"][1]
    assert check_level_up(state, hero, rules) == 1
    new = [k for i, old in worn.items() for k in set(state.entities.get(i).stats) - set(old)]
    assert len(new) == 1 and new[0].endswith("_bonus")
    assert "Second Look!" in _log(state)


@pytest.mark.parametrize("key", ["eureka", "insight"])
def test_a_pointless_bonus_is_drawn_again_and_the_others_stay(key: str) -> None:
    _, state = _game()
    settle_pinnacles(state)
    before = world_boons(state.world_concept)
    state.world_concept[PINNACLE_KEY]["appraisal"] = {"key": key, "amount": 50}
    state.player().state["skills"] = {"appraisal": 11}
    state.player().state[PINNACLE_KEY] = {"appraisal": {"key": key, "amount": 50}}
    settle_pinnacles(state)
    after = world_boons(state.world_concept)
    new = after.pop("appraisal")
    assert "appraisal" in BOONS[new["key"]].kin
    assert state.player().state[PINNACLE_KEY] == {"appraisal": new}
    before.pop("appraisal")
    assert after == before
