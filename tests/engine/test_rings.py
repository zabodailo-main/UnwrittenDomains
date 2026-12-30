"""A ring goes on whichever hand is free."""

from __future__ import annotations

from typing import Any

import pytest
from tests.engine.test_ranged_ammo import _arena, _give

from udom.engine.actions import equip, unequip
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.ui.screen import BufferScreen
from udom.ui.views.inventory import render_item_detail


def _rings() -> tuple[Any, dict[str, Any], GameState, list[Entity]]:
    """Return a hero with three rings in the pack, all made for the left hand."""
    rules, rdef, state = _arena()
    state.player().equipment.clear()
    rings = [_give(state, rdef, tid) for tid in ("ring_might", "ring_ward", "ring_might")]
    return rules, rdef, state, rings


def _worn(state: GameState) -> set[int]:
    return set(state.player().equipment.values())


def _page(state: GameState, ring: Entity, rules: Any) -> str:
    screen = BufferScreen(120, 40)
    render_item_detail(screen, state, ring, rules)
    return screen.render_text()


@pytest.mark.parametrize("off", [0, 1])
def test_a_new_ring_takes_the_hand_that_was_freed(off: int) -> None:
    rules, rdef, state, rings = _rings()
    hero = state.player()
    for ring in rings[:2]:
        assert equip(state, hero.id, ring.id, rdef, rules=rules).ok
    assert _worn(state) == {rings[0].id, rings[1].id}
    slot = next(s for s, i in hero.equipment.items() if i == rings[off].id)
    unequip(state, hero.id, slot, rules=rules)
    assert "If you put it on:" in _page(state, rings[2], rules)
    equip(state, hero.id, rings[2].id, rdef, rules=rules)
    assert _worn(state) == {rings[1 - off].id, rings[2].id}


def test_with_both_hands_full_one_ring_makes_room_and_none_is_worn_twice() -> None:
    rules, rdef, state, rings = _rings()
    hero = state.player()
    for ring in rings[:2]:
        equip(state, hero.id, ring.id, rdef, rules=rules)
    equip(state, hero.id, rings[1].id, rdef, rules=rules)  # Once more, on the other hand.
    assert sorted(hero.equipment.values()) == sorted(r.id for r in rings[:2])
    for ring in rings[:2]:
        page = _page(state, ring, rules)
        assert "in use now" in page and "take off" in page
    assert f"Instead of your {rings[0].name}:" in _page(state, rings[2], rules)
    equip(state, hero.id, rings[2].id, rdef, rules=rules)
    assert _worn(state) == {rings[1].id, rings[2].id}
