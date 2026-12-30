"""Tests for food, water and sleep, and for dungeon bosses with their unique items."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.engine.actions import handle_post_effects, move_or_bump, use_item
from udom.engine.bosses import boss_of, last_floor
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.items import FOOD_VALUES
from udom.engine.level import provide_location_level
from udom.engine.needs import (
    NEEDS,
    SKIN_SIPS,
    drink,
    levels,
    sips,
    sleep,
    tick_needs,
    water_beside,
)
from udom.engine.ops import apply_ops
from udom.engine.save import load_game, save_game
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.client import InProcessRules
from udom.rules.content import apply_content
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
RDEF = RULES.define()


def _set(state: GameState, **needs: float) -> None:
    state.player().state["needs"] = {**{n.id: 100.0 for n in NEEDS}, **needs}


def _text(state: GameState) -> str:
    return "\n".join(m.text for m in state.messages)


def _dungeon(seed: int) -> GameState:
    """Enter a dungeon and walk down to its last floor."""
    state = new_game(RULES, seed=seed)
    world = next(lv for lv in state.levels.values() if lv.kind == "overworld_chunk")
    here = provide_location_level(state, world, {"pos": [1, 1], "loc_kind": "dungeon"}, RDEF)
    while here is not None:
        state.current_level_id, x, y = here
        state.player().pos = here
        level = state.current_level()
        down = next((e for e in level.exits if e.get("kind") == "down"), None)
        if down is None:
            break
        here = provide_location_level(state, level, down, RDEF)
    return state


def test_empty_meters_warn_then_weaken_then_kill() -> None:
    state = new_game(RULES, seed=3)
    _set(state, food=30.05, water=10.05)
    state.turn = 1
    tick_needs(state, RULES)
    assert "You are hungry" in _text(state) and "You are parched" in _text(state)
    assert "weakened" in state.player().statuses

    _set(state, food=0)
    state.player().stats["hp"] = 1.0
    state.turn = 4
    tick_needs(state, RULES)
    assert not state.alive
    assert "Starved to death" in state.cause_of_death


def test_old_saves_start_full_and_god_mode_stops_the_meters() -> None:
    state = new_game(RULES, seed=3)
    state.player().state.pop("needs", None)
    assert set(levels(state.player()).values()) == {100.0}
    state.god_mode = True
    _set(state, food=50)
    tick_needs(state, RULES)
    assert levels(state.player())["food"] == 50


def test_eating_fills_the_food_meter() -> None:
    state = new_game(RULES, seed=3)
    tpl = next(t for t in RDEF["item_templates"] if t["id"] in FOOD_VALUES)
    food = spawn_entity_from_template(
        state.entities, "item", tpl, state.current_level_id, *state.player().pos[1:]
    )
    food.pos = None
    state.player().inventory.append(food.id)
    _set(state, food=20)
    assert use_item(state, state.player_id, food.id, RULES).ok
    assert levels(state.player())["food"] == 20 + FOOD_VALUES[tpl["id"]]


def test_waterskin_runs_out_and_refills_next_to_water() -> None:
    state = new_game(RULES, seed=3)
    player, level = state.player(), state.current_level()
    _, x, y = player.pos
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            level.set_tile(x + dx, y + dy, "floor")
    for _ in range(SKIN_SIPS):
        _set(state, water=20)
        assert drink(state, RULES)
        assert levels(player)["water"] == 55
    assert not drink(state, RULES)
    water = next(t["id"] for t in RDEF["terrain"] if "water" in t.get("tags", ()))
    level.set_tile(x + 1, y, water)
    assert drink(state, RULES)
    assert levels(player)["water"] == 100 and sips(player) == SKIN_SIPS


def _on_dry_floor() -> GameState:
    state = new_game(RULES, seed=3)
    _, x, y = state.player().pos
    for dx in range(-2, 3):
        for dy in range(-2, 3):
            state.current_level().set_tile(x + dx, y + dy, "floor")
    return state


@pytest.mark.parametrize(
    ("keys", "pack"), [(["D"], True), (["UP", "ENTER"], True), (["ENTER"], False)]
)
def test_the_use_list_offers_the_waterskin(keys: list[str], pack: bool) -> None:
    state = _on_dry_floor()
    player = state.player()
    if not pack:
        player.inventory.clear()
        player.equipment.clear()
    carried = list(player.inventory)
    _set(state, water=20)
    engine = GameEngine(state, RULES, BufferScreen(80, 25, keys=keys))
    assert engine.handle_player_key("q") > 0
    assert levels(player)["water"] == 55 and sips(player) == SKIN_SIPS - 1
    assert player.inventory == carried


def test_walking_into_water_drinks_and_an_empty_skin_points_to_it() -> None:
    state = _on_dry_floor()
    player, level = state.player(), state.current_level()
    _, x, y = player.pos
    level.set_tile(x + 2, y, "water")
    level.mark_visible({(x + 2, y)})
    player.state["waterskin"] = 0
    _set(state, water=20)
    assert not drink(state, RULES)
    assert "about 2 steps east" in _text(state)
    assert move_or_bump(state, player.id, 1, 0, RULES).ok
    assert "is beside you: j to drink" in _text(state)
    assert move_or_bump(state, player.id, 1, 0, RULES).ok
    assert player.pos == (level.id, x + 1, y)
    assert levels(player)["water"] == 100 and sips(player) == SKIN_SIPS
    assert not move_or_bump(state, player.id, 1, 0, RULES).ok
    themed = apply_content(RDEF, {"terrain": {"water": {"name": "Quicksilver Canal"}}})
    assert water_beside(state, themed) == "Quicksilver Canal (water)"


def test_a_flask_quenches_thirst_and_is_not_wasted() -> None:
    state = _on_dry_floor()
    player = state.player()
    tpl = next(t for t in RDEF["item_templates"] if t["id"] == "water_flask")
    flask = spawn_entity_from_template(state.entities, "item", tpl, "", 0, 0)
    flask.pos = None
    player.inventory.append(flask.id)
    _set(state)
    assert not use_item(state, player.id, flask.id, RULES).ok and flask.id in player.inventory
    _set(state, water=20)
    assert use_item(state, player.id, flask.id, RULES).ok
    assert levels(player)["water"] == 80


def test_sleep_restores_and_a_wound_ends_it() -> None:
    state = new_game(RULES, seed=3)
    state.current_level().visible = set()
    player = state.player()
    player.stats["hp"] = 5.0

    def _turn(hurt_at: int = 0) -> None:
        state.turn += 1
        if state.turn == hurt_at:
            player.stats["hp"] -= 1
        tick_needs(state, RULES, asleep=True)

    _set(state, sleep=80)
    sleep(state, RULES, _turn, lambda: True)
    assert levels(player)["sleep"] == 100 and player.stats["hp"] > 5

    _set(state, sleep=20)
    stop = state.turn + 7
    sleep(state, RULES, lambda: _turn(stop), lambda: True)
    assert state.turn == stop and "Pain wakes you" in _text(state)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_last_floor_has_a_boss_and_no_way_down(seed: int, tmp_path: Path) -> None:
    state = _dungeon(seed)
    level = state.current_level()
    assert level.depth == last_floor(state.seed, level.id.rsplit(":", 1)[0])
    boss = boss_of(state, level.id)
    assert boss is not None

    apply_ops(state, [{"op": "damage", "target": boss.id, "amount": 999.0}], RDEF)
    handle_post_effects(state, RULES, state.player_id, [boss.id])
    assert boss_of(state, level.id) is None
    prize = _prize(state)
    slot = prize.state["slot"]
    stock = [t["stats"] for t in RDEF["item_templates"] if t.get("slot") == slot]
    stat = "dmg_max" if slot == "main_hand" else "armor"
    assert prize.stats[stat] > max(float(s.get(stat, 0)) for s in stock)

    loaded = load_game(save_game(state, saves_dir=tmp_path), graveyard_root=tmp_path / "gy")
    kept = _prize(loaded)
    assert (kept.name, kept.stats, kept.state) == (prize.name, prize.stats, prize.state)


def _prize(state: GameState) -> Entity:
    uniques = [e for e in state.entities.all() if e.state.get("unique")]
    (item,) = [e for e in uniques if not e.state.get("asking")]  # Merchants have some, too.
    return item


def test_inventory_opens_an_item_page_that_can_equip_it(tmp_path: Path) -> None:
    state = new_game(RULES, seed=3, offline_mode=True)
    player = state.player()
    worn = next(iter(player.equipment.values()))
    screen = BufferScreen(80, 25, keys=["ENTER"])
    engine = GameEngine(state, RULES, screen)
    with pytest.raises(EOFError):
        engine._run_inventory()
    page = screen.render_text()
    assert state.entities.require(worn).name in page and "[e/j] take off" in page

    engine.screen = BufferScreen(80, 25, keys=["ENTER", "e"])
    assert engine._run_inventory() > 0
    assert worn not in player.equipment.values()
    engine.screen = BufferScreen(80, 25, keys=["DOWN", "ENTER", "ESC", "ESC"])
    assert engine._run_inventory() == 0
