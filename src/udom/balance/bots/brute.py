"""Brute reference bot: advances into melee and heals below 30% life."""

from __future__ import annotations

from typing import Any

from udom.balance.bots import (
    fallback_wait,
    life_ratio,
    step_toward,
    try_heal,
    try_offensive_ability,
)
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface


class BruteBot:
    name = "brute"

    def act_duel(
        self,
        state: GameState,
        hero: Entity,
        target: Entity,
        rules: RulesInterface,
        rules_def: dict[str, Any],
    ) -> None:
        if life_ratio(hero, rules_def) < 0.30 and try_heal(state, hero, rules, rules_def):
            return
        if hero.pos is None or target.pos is None:
            fallback_wait(state, hero, rules)
            return
        dist = chebyshev((hero.pos[1], hero.pos[2]), (target.pos[1], target.pos[2]))
        if dist == 1 and try_offensive_ability(state, hero, target, rules, rules_def):
            return
        if not step_toward(state, hero, (target.pos[1], target.pos[2]), rules):
            fallback_wait(state, hero, rules)
