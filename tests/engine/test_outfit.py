"""The best gear of the pack, as the engine chooses it."""

from __future__ import annotations

from typing import Any

from udom.engine.entities import Entity
from udom.engine.game import GameState, new_game
from udom.engine.outfit import best_outfit
from udom.rules.client import InProcessRules

RULES = InProcessRules()
RDEF = RULES.define()


def _bare() -> GameState:
    state = new_game(RULES, seed=3)
    state.player().inventory.clear()
    state.player().equipment.clear()
    return state


def _give(state: GameState, slot: str, worn: str = "", hands: int = 0, **stats: Any) -> Entity:
    item = state.entities.create("item", f"{slot} {stats}", "*", "grey", stats=stats)
    item.state["slot"] = slot
    if hands:
        item.state["hands"] = hands
        item.tags = type(item.tags)(["weapon"])
    state.player().inventory.append(item.id)
    if worn:
        state.player().equipment[worn] = item.id
    return item


def _best(state: GameState, part: str = "") -> dict[str, int]:
    return best_outfit(state.player(), state.entities, RDEF, part)


def test_a_sword_with_a_shield_or_a_two_hander_whichever_is_more() -> None:
    state = _bare()
    great = _give(state, "main_hand", hands=2, dmg_min=10, dmg_max=20)
    sword = _give(state, "main_hand", hands=1, dmg_min=8, dmg_max=16)
    assert _best(state) == {"main_hand": great.id}
    shield = _give(state, "off_hand", armor=5)
    assert _best(state) == {"main_hand": sword.id, "off_hand": shield.id}


def test_both_hands_get_the_best_rings_and_equals_stay_on() -> None:
    state = _bare()
    weak = _give(state, "ring_l", worn="ring_l", armor=1)
    good = _give(state, "ring_r", worn="ring_r", armor=5)
    _give(state, "ring_r", armor=5)
    best = _give(state, "ring_r", armor=7)
    assert _best(state) == {"ring_l": best.id, "ring_r": good.id}
    assert weak.id not in _best(state).values()


def test_unrecognized_gear_gives_nothing_away_and_a_part_leaves_the_rest() -> None:
    state = _bare()
    cap = _give(state, "head", worn="head", armor=1)
    _give(state, "head", armor=30).state["unknown"] = True
    assert _best(state) == {"head": cap.id}
    helm = _give(state, "head", armor=3)
    knife = _give(state, "main_hand", hands=1, dmg_min=1, dmg_max=3)
    assert _best(state, "apparel") == {"head": helm.id}
    assert _best(state, "weapon") == {"head": cap.id, "main_hand": knife.id}


def test_a_bow_stays_a_bow_and_needs_ammo() -> None:
    state = _bare()
    bow = _give(state, "ranged", worn="ranged", hands=2, dmg_min=2, dmg_max=4)
    bow.tags = type(bow.tags)(["weapon", "ranged", "ammo_type:arrow_ammo"])
    gun = _give(state, "ranged", hands=2, dmg_min=20, dmg_max=40)
    gun.tags = type(gun.tags)(["weapon", "ranged", "ammo_type:light_ammo"])
    _give(state, "main_hand", hands=1, dmg_min=20, dmg_max=40)
    assert _best(state) == {"ranged": bow.id}
