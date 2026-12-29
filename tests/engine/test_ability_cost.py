"""Abilities cost what they say, and world laws can't make them free."""

from __future__ import annotations

from typing import Any

import pytest

from udom.engine.actions import terrain_map, use_ability
from udom.engine.game import GameState, new_game
from udom.engine.skills import ability_cost
from udom.rules.api import Ctx
from udom.rules.client import InProcessRules


class GenerousRules(InProcessRules):
    """A world whose laws give PP back for every kill."""

    def on_kill(self, ctx: Ctx) -> list[dict[str, Any]]:
        assert ctx.actor is not None
        refund = {"op": "heal", "target": ctx.actor.id, "stat": "pp", "amount": 3}
        return [*super().on_kill(ctx), refund, dict(refund)]


def _wizard(rules: InProcessRules, lore: int, victims: int) -> tuple[GameState, tuple[int, int]]:
    state = new_game(rules, seed=11, class_id="wizard")
    hero = state.player()
    hero.state["skills"] = {"lore": lore}
    hero.state["abilities"] = ["arcane_bolt", "cinder_burst"]
    hero.stats.update(pp=50.0, pp_max=99.0)
    level = state.current_level()
    assert hero.pos is not None
    x, y = hero.pos[1], hero.pos[2]
    free = [
        (x + dx, y + dy)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        if (dx or dy)
        and level.in_bounds(x + dx, y + dy)
        and level.is_passable(x + dx, y + dy, terrain_map(rules.define()))
        and state.entities.actor_at(level.id, x + dx, y + dy) is None
    ]
    for spot in free[:victims]:
        state.entities.create(
            "actor", "Rat", "r", "red", pos=(level.id, *spot),
            stats={"hp": 1.0, "hp_max": 1.0, "xp_value": 0.0}, tags={"hostile"},
        )
    return state, free[victims // 2]


def _defn(rules: InProcessRules, ability_id: str) -> dict[str, Any]:
    return next(a for a in rules.define()["abilities"] if a["id"] == ability_id)


@pytest.mark.parametrize("lore", [0, 4, 10])
@pytest.mark.parametrize(("ability_id", "victims"), [("arcane_bolt", 1), ("cinder_burst", 3)])
def test_killing_with_an_ability_still_costs_pp(
    ability_id: str, victims: int, lore: int
) -> None:
    rules = GenerousRules()
    state, spot = _wizard(rules, lore, victims)
    hero = state.player()
    cost = ability_cost(_defn(rules, ability_id), hero.state)
    assert use_ability(state, hero.id, ability_id, spot, rules).ok
    assert not any(e.name == "Rat" and e.stats.get("hp", 0) > 0 for e in state.entities.all())
    assert 50 - cost < hero.stats["pp"] <= 50 - cost / 2


def test_the_shown_cost_is_the_one_needed_and_charged() -> None:
    rules = InProcessRules()
    state, spot = _wizard(rules, 4, 1)
    hero = state.player()
    cost = ability_cost(_defn(rules, "arcane_bolt"), hero.state)
    assert cost < _defn(rules, "arcane_bolt")["cost"]["amount"]
    hero.stats["pp"] = cost - 1.0
    assert not use_ability(state, hero.id, "arcane_bolt", spot, rules).ok
    hero.stats["pp"] = float(cost)
    assert use_ability(state, hero.id, "arcane_bolt", spot, rules).ok
    assert hero.stats["pp"] < cost


def test_savings_never_exceed_half_the_cost() -> None:
    bolt = {"cost": {"stat": "pp", "amount": 5}}
    assert ability_cost(bolt, {"skills": {"lore": 10}, "divine": {"pp_discount": 2}}) == 3
    assert ability_cost({"cost": {"stat": "hp", "amount": 5}}, {"skills": {"lore": 10}}) == 5
