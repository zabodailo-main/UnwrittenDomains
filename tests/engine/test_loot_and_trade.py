"""Tests for what creatures and containers leave, and for merchants at dungeon entrances."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from udom.engine.actions import equip, handle_post_effects, move_or_bump, pickup, unequip
from udom.engine.bosses import boss_of
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.level import provide_location_level
from udom.engine.loot import is_container
from udom.engine.priests import is_priest
from udom.engine.save import load_game, save_game
from udom.engine.trade import (
    buy,
    buy_price,
    ensure_merchants,
    greet,
    is_merchant,
    sell,
    sell_price,
    unique_offer,
)
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.autopilot import Autopilot, Order
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.inventory import pack_sections
from udom.ui.views.trade import render_trade

RULES = InProcessRules()
RDEF = RULES.define()
_STEP_KEYS = {(0, 1): "2", (0, -1): "8", (1, 0): "6", (-1, 0): "4"}


def _merchant(state: GameState) -> Entity:
    return next(e for e in state.entities.actors_on(state.current_level_id) if is_merchant(e))


def _gold(state: GameState) -> int:
    return int(state.player().stats["gold"])


def _item(state: GameState, template_id: str) -> Entity:
    tpl = next(t for t in RDEF["item_templates"] if t["id"] == template_id)
    item = spawn_entity_from_template(state.entities, "item", tpl, "", 0, 0)
    item.pos = None
    return item


def _beside(state: GameState, target: Entity) -> tuple[int, int]:
    """Put the hero next to ``target`` and return the step towards it."""
    assert target.pos is not None
    level, x, y = target.pos
    tdefs = {t["id"]: t for t in RDEF["terrain"]}
    for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, -1), (1, -1), (-1, 1)):
        free = state.levels[level].is_passable(x - dx, y - dy, tdefs)
        if free and state.entities.actor_at(level, x - dx, y - dy) is None:
            state.player().pos = (level, x - dx, y - dy)
            state.current_level_id = level
            return dx, dy
    raise AssertionError("no free tile")


def _kill(state: GameState, template_id: str) -> list[Entity]:
    """Kill a creature east of the hero and return what lies there."""
    level, x, y = state.player().pos or ("", 0, 0)
    tpl = next(t for t in RDEF["monster_templates"] if t["id"] == template_id)
    foe = spawn_entity_from_template(state.entities, "actor", tpl, level, x + 1, y)
    foe.stats["hp"] = 0.0
    handle_post_effects(state, RULES, state.player_id, [foe.id])
    return state.entities.at(level, x + 1, y, kind="item")


def test_kills_leave_gold_on_the_floor_and_walking_onto_it_collects_it() -> None:
    state = new_game(RULES, seed=5)
    before = _gold(state)
    pile = next(i for i in _kill(state, "orc_raider") if i.stats.get("gold_amount"))
    assert _gold(state) == before
    assert move_or_bump(state, state.player_id, 1, 0, RULES).ok
    assert _gold(state) == before + pile.stats["gold_amount"]
    assert pile.id not in state.entities


def test_creatures_leave_items_that_suit_them() -> None:
    state = new_game(RULES, seed=5)
    by_id = {t["id"]: t for t in RDEF["item_templates"]}
    found: dict[str, set[str]] = {"cave_rat": set(), "goblin_scout": set()}
    drops = 0
    for kind, categories in found.items():
        for _ in range(150):
            for item in _kill(state, kind):
                if item.template_id:
                    drops += 1
                    assert item.stats["value"] <= 55
                    categories.add(by_id[item.template_id]["category"])
                state.entities.remove(item.id)
    assert 90 < drops < 180
    assert {"food", "potion", "weapon", "armor"} <= found["goblin_scout"]
    assert all("drink" in categories for categories in found.values())
    assert "food" in found["cave_rat"] and not found["cave_rat"] & {"weapon", "armor", "shield"}


@pytest.mark.parametrize("seed", [3, 11])
def test_every_floor_has_containers_and_the_last_has_the_main_chest(seed: int) -> None:
    state = new_game(RULES, seed=seed)
    world = state.current_level()
    here = provide_location_level(state, world, {"pos": [1, 1], "loc_kind": "dungeon"}, RDEF)
    richest = 0
    while here is not None:
        level = state.levels[here[0]]
        boxes = [i for i in state.entities.items_on(level.id) if is_container(i)]
        assert boxes
        last = boss_of(state, level.id)
        assert [bool(b.state["main"]) for b in boxes].count(True) == (1 if last else 0)
        for box in boxes:
            step = _beside(state, box)
            box.state.pop("lock", None)
            pos, before = box.pos, _gold(state)
            assert move_or_bump(state, state.player_id, *step, RULES).ok
            assert box.id not in state.entities
            got = _gold(state) - before
            assert got > 0
            if box.state["main"]:
                assert last is not None and last.pos is not None and pos is not None
                assert max(abs(pos[1] - last.pos[1]), abs(pos[2] - last.pos[2])) <= 2
                assert got > richest and len(state.entities.at(*pos, kind="item")) >= 3
            richest = max(richest, got)
        down = next((e for e in level.exits if e.get("kind") == "down"), None)
        here = provide_location_level(state, level, down, RDEF) if down else None


def test_a_container_cannot_be_picked_up_and_the_autopilot_opens_it() -> None:
    state = new_game(RULES, seed=5)
    level, x, y = state.player().pos or ("", 0, 0)
    here, ahead = (
        state.entities.create(
            "item", "Crate", "&", "brown", pos=(level, tx, y), tags={"container"}
        )
        for tx in (x, x + 1)
    )
    assert not pickup(state, state.player_id).ok
    assert here.id in state.entities
    pilot = Autopilot()
    pilot.start(state, RDEF, Order("pickup", "fetching Crate", entity_id=ahead.id))
    assert pilot.act(state, RULES)
    assert ahead.id not in state.entities
    assert "We got the Crate" in pilot.notice(state, RDEF)


def test_a_merchant_stands_at_every_dungeon_entrance_and_old_saves_get_one(tmp_path: Path) -> None:
    state = new_game(RULES, seed=5)
    merchant = _merchant(state)
    entrance = next(e for e in state.current_level().exits if e["loc_kind"] == "dungeon")
    assert merchant.pos is not None
    ex, ey = entrance["pos"]
    assert max(abs(merchant.pos[1] - ex), abs(merchant.pos[2] - ey)) == 1
    assert state.current_level().tile_at(merchant.pos[1], merchant.pos[2]) != "road"

    state.entities.remove(merchant.id)
    del entrance["merchant"]
    loaded = load_game(save_game(state, tmp_path))
    GameEngine(loaded, RULES, BufferScreen(80, 25))
    assert _merchant(loaded).inventory
    ensure_merchants(loaded, loaded.current_level(), RDEF)
    count = sum(
        is_merchant(e) and not is_priest(e)
        for e in loaded.entities.actors_on(loaded.current_level_id)
    )
    dungeons = [e for e in loaded.current_level().exits if e["loc_kind"] == "dungeon"]
    assert count == len(dungeons)


def test_charisma_and_bargaining_improve_both_prices() -> None:
    state = new_game(RULES, seed=5)
    hero = state.player()
    sword = _item(state, "long_sword")

    def _prices(cha: int, rank: int) -> tuple[int, int]:
        hero.stats["cha"] = float(cha)
        hero.state["skills"] = {"persuasion": rank}
        return buy_price(state, sword, RULES), sell_price(state, sword, RULES)

    poor, charming, haggler = _prices(8, 0), _prices(16, 0), _prices(8, 4)
    for better in (charming, haggler):
        assert better[0] < poor[0] and better[1] > poor[1]
    # Buying to sell again never pays, whoever trades.
    for item in (sword, _item(state, "sling_stone"), _item(state, "plate_armor")):
        for cha in (1, 10, 40):
            for rank in (0, 10):
                hero.stats["cha"], hero.state["skills"] = float(cha), {"persuasion": rank}
                assert sell_price(state, item, RULES) < buy_price(state, item, RULES)


def test_worn_charisma_counts() -> None:
    state = new_game(RULES, seed=5)
    ring = _item(state, "ring_might")
    sword = _item(state, "long_sword")
    before = buy_price(state, sword, RULES), sell_price(state, sword, RULES)
    ring.stats["cha_bonus"] = 6.0
    state.player().inventory.append(ring.id)
    state.player().equipment["ring_l"] = ring.id
    after = buy_price(state, sword, RULES), sell_price(state, sword, RULES)
    assert after[0] < before[0] and after[1] > before[1]


def test_buying_and_selling_moves_goods_and_gold() -> None:
    state = new_game(RULES, seed=5)
    merchant, hero = _merchant(state), state.player()
    sword = _item(state, "long_sword")
    merchant.inventory.append(sword.id)
    hero.stats["gold"] = 0.0
    assert "more" in buy(state, merchant, sword.id, RULES)
    assert sword.id in merchant.inventory

    hero.stats["gold"] = 500.0
    cost = buy_price(state, sword, RULES)
    buy(state, merchant, sword.id, RULES)
    assert _gold(state) == 500 - cost and sword.id in hero.inventory

    hero.equipment["main_hand"] = sword.id
    assert "Take it off" in sell(state, merchant, sword.id, RULES)
    del hero.equipment["main_hand"]
    paid = sell_price(state, sword, RULES)
    sell(state, merchant, sword.id, RULES)
    assert _gold(state) == 500 - cost + paid
    assert sword.id in merchant.inventory and sword.id not in hero.inventory


@pytest.mark.parametrize("size", [(80, 25), (50, 18)])
def test_walking_into_a_merchant_opens_the_trade_screen(size: tuple[int, int]) -> None:
    state = new_game(RULES, seed=5)
    merchant, hero = _merchant(state), state.player()
    dx, dy = _beside(state, merchant)
    hero.stats["gold"] = 500.0
    piles = [pile for _, _, part in pack_sections(state, merchant, RDEF) for pile in part]
    wares = piles[1][0]
    shots: list[str] = []

    class _Screen(BufferScreen):
        def get_key(self) -> Any:
            shots.append(self.render_text())
            return super().get_key()

    screen = _Screen(*size, keys=["\t", "DOWN", "ENTER", "\t", "ESC"])
    engine = GameEngine(state, RULES, screen)
    key = _STEP_KEYS[dx, dy]
    assert engine.handle_player_key(key) > 0
    assert wares.id in hero.inventory and _gold(state) < 500
    assert "Your purse: 500" in shots[0] and "Charisma" in shots[0]
    assert "You buy" in shots[3]
    assert wares.name[:12] in shots[4]


def test_what_is_worn_is_listed_first_but_not_chosen_for_sale() -> None:
    state = new_game(RULES, seed=5)
    dx, dy = _beside(state, _merchant(state))
    hero = state.player()
    worn, spare, ration = (_item(state, t) for t in ("iron_helm", "iron_helm", "ration"))
    hero.inventory[:] = [ration.id, spare.id, worn.id]
    hero.equipment = {"head": worn.id}
    shots: list[str] = []

    class _Screen(BufferScreen):
        def get_key(self) -> Any:
            shots.append(self.render_text())
            return super().get_key()

    screen = _Screen(80, 25, keys=["ENTER", "ESC"])
    GameEngine(state, RULES, screen).handle_player_key(_STEP_KEYS[dx, dy])
    order = ["Equipped (not for sale)", "[equipped]", "Apparel", ">[", "Food and drink"]
    at = [shots[0].index(text) for text in order]
    assert at == sorted(at)
    assert set(hero.inventory) == {worn.id, ration.id}


def test_a_unique_item_is_only_sold_on_the_second_enter() -> None:
    state = new_game(RULES, seed=5)
    dx, dy = _beside(state, _merchant(state))
    crown = _item(state, "iron_helm")
    crown.state["unique"] = True
    state.player().inventory[:] = [crown.id]
    key = _STEP_KEYS[dx, dy]
    screen = BufferScreen(80, 25, keys=["ENTER", "ESC"])
    GameEngine(state, RULES, screen).handle_player_key(key)
    assert crown.id in state.player().inventory
    screen = BufferScreen(80, 25, keys=["ENTER", "ENTER", "ESC"])
    GameEngine(state, RULES, screen).handle_player_key(key)
    assert crown.id not in state.player().inventory


def test_trade_opens_on_buying_with_nothing_to_sell() -> None:
    state = new_game(RULES, seed=5)
    dx, dy = _beside(state, _merchant(state))
    hero = state.player()
    hero.inventory[:] = list(hero.equipment.values())
    screen = BufferScreen(80, 25, keys=["ESC"])
    GameEngine(state, RULES, screen).handle_player_key(_STEP_KEYS[dx, dy])
    assert "[ENTER] buy" in screen.render_text()


def test_each_merchant_sells_one_unique_item_for_its_effects(tmp_path: Path) -> None:
    prices: set[int] = set()
    for seed in range(1, 13):
        state = new_game(RULES, seed=seed)
        merchant = _merchant(state)
        greet(state, merchant, RDEF)
        rare = unique_offer(state, merchant)
        assert rare is not None and rare.pos is None
        for charisma in (1.0, 10.0, 60.0):
            state.player().stats["cha"] = charisma
            assert 500 <= buy_price(state, rare, RULES) <= 5000
            assert sell_price(state, rare, RULES) < 500
        prices.add(rare.state["asking"])
    assert len(prices) > 3

    state.player().stats["gold"] = 9000.0
    buy(state, merchant, rare.id, RULES)
    assert rare.id in state.player().inventory
    state = load_game(save_game(state, saves_dir=tmp_path), graveyard_root=tmp_path / "gy")
    merchant = state.entities.require(merchant.id)
    state.turn += 5000
    greet(state, merchant, RDEF)
    assert merchant.inventory and unique_offer(state, merchant) is None


def test_selling_from_a_pile_sells_one() -> None:
    state = new_game(RULES, seed=5)
    dx, dy = _beside(state, _merchant(state))
    helms = [_item(state, "iron_helm").id for _ in range(2)]
    state.player().inventory[:] = helms
    screen = BufferScreen(80, 25, keys=["ENTER", "ESC"])
    assert GameEngine(state, RULES, screen).handle_player_key(_STEP_KEYS[dx, dy]) > 0
    assert state.player().inventory == helms[1:]


def test_the_other_weapon_set_is_not_for_sale() -> None:
    state = new_game(RULES, seed=5)
    merchant, hero = _merchant(state), state.player()
    dx, dy = _beside(state, merchant)
    sword, bow, spare = (_item(state, t) for t in ("short_sword", "short_bow", "short_bow"))
    hero.inventory[:] = [spare.id, bow.id, sword.id]
    hero.equipment.clear()
    hero.state.pop("weapon_sets", None)
    for weapon in (bow, sword):
        assert equip(state, hero.id, weapon.id, RDEF, rules=RULES).ok
    assert "other weapon set" in sell(state, merchant, bow.id, RULES)

    screen = BufferScreen(80, 25)
    render_trade(screen, state, merchant, RULES, selling=True)
    rows = screen.render_text().splitlines()
    top = next(i for i, r in enumerate(rows) if "not for sale" in r)
    assert any("[other set]" in r for r in rows[top : top + 3])
    # The same bow without a set is still for sale, and the cursor starts on it.
    screen = BufferScreen(80, 25, keys=["ENTER", "ESC"])
    assert GameEngine(state, RULES, screen).handle_player_key(_STEP_KEYS[dx, dy]) > 0
    assert sorted(hero.inventory) == sorted([bow.id, sword.id])

    assert equip(state, hero.id, bow.id, RDEF, rules=RULES).ok
    unequip(state, hero.id, "ranged", rules=RULES)
    sell(state, merchant, bow.id, RULES)
    assert bow.id in merchant.inventory
    assert "other weapon set" in sell(state, merchant, sword.id, RULES)
