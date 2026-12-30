"""Ranged abilities are aimed: they can miss, and Perception and level improve critical hits."""

from __future__ import annotations

import re
from typing import Any

import pytest

from udom.engine.game import new_game
from udom.rules.api import Ctx, Rng
from udom.rules.client import InProcessRules, snapshot_entity

RULES = InProcessRules()
RANGED = ["arcane_bolt", "smite", "cinder_burst", "piercing_shot"]
AIM = re.compile(r"d100 \d+ \(miss 1-(\d+), crit (\d+)\+\)")


class FixedAim(Rng):
    """Dice with a chosen d100 roll and a middling damage roll."""

    def __init__(self, d100: int) -> None:
        super().__init__(1)
        self.d100 = d100

    def roll(self, n: int, sides: int) -> int:
        return self.d100 if sides == 100 else n

    def randint(self, a: int, b: int) -> int:
        return (a + b) // 2


def _use(
    ability: str, d100: int, *, perception: int = 0, level: int = 1, foe_dex: float = 10.0
) -> tuple[int, str, list[dict[str, Any]]]:
    """Use an ability on one target and return its damage, the log text and all effects."""
    state = new_game(RULES, seed=11, class_id="wizard")
    hero = state.player()
    hero.state["skills"] = {"perception": perception}
    hero.stats.update(pp=99.0, pp_max=99.0, level=float(level))
    assert hero.pos is not None
    foe = state.entities.create(
        "actor", "Rat", "r", "red", pos=hero.pos,
        stats={"hp": 500.0, "hp_max": 500.0, "dex": foe_dex}, tags={"hostile"},
    )
    target = snapshot_entity(foe, state.entities)
    done = RULES.ability(
        Ctx(
            rng=FixedAim(d100), actor=snapshot_entity(hero, state.entities),
            target=target, targets=[target], ability_id=ability,
        )
    )
    dealt = sum(int(op["amount"]) for op in done if op["op"] == "damage")
    return dealt, "\n".join(op.get("math") or op.get("text", "") for op in done), done


def _chances(**kw: Any) -> tuple[int, int]:
    found = AIM.search(_use("arcane_bolt", 50, **kw)[1])
    assert found
    return int(found[1]), 101 - int(found[2])


@pytest.mark.parametrize("ability", RANGED)
def test_a_ranged_ability_can_miss_and_still_costs_energy(ability: str) -> None:
    dealt, text, done = _use(ability, 1)
    assert dealt == 0 and "misses Rat" in text
    assert {op["op"] for op in done} == {"mod_stat", "message"}
    assert next(op["delta"] for op in done if op["op"] == "mod_stat") < 0


@pytest.mark.parametrize("ability", RANGED)
def test_a_critical_hit_does_more_with_perception_and_level(ability: str) -> None:
    plain = _use(ability, 50, level=10)[0]
    crit, text, _ = _use(ability, 100, level=10)
    assert crit > plain > 0 and "critical hit" in text
    assert _use(ability, 100, level=30)[0] / _use(ability, 50, level=30)[0] > crit / plain
    keen = _use(ability, 100, level=10, perception=10)[0]
    assert keen / _use(ability, 50, level=10, perception=10)[0] > crit / plain


def test_perception_lowers_misses_and_raises_critical_chance() -> None:
    miss, crit = _chances(foe_dex=25.0)
    keen_miss, keen_crit = _chances(foe_dex=25.0, perception=5)
    assert keen_miss < miss and keen_crit == crit + 10


def test_the_miss_chance_stays_between_1_and_19_percent() -> None:
    assert _chances(perception=10, level=20)[0] == 1
    assert _chances(foe_dex=99.0)[0] == 19


def test_a_blow_needs_no_aim() -> None:
    dealt, text, _ = _use("power_strike", 1)
    assert dealt > 0 and "always hits" in text
