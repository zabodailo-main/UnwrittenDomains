"""Survivor reference bot: uses buffs, heals early, retreats when low."""

from __future__ import annotations

from typing import Any

from udom.balance.bots import (
    fallback_wait,
    life_ratio,
    step_away,
    step_toward,
    try_buff,
    try_heal,
    try_offensive_ability,
)
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface


class SurvivorBot:
    name = "survivor"

    def act_duel(
        self,
        state: GameState,
        hero: Entity,
        target: Entity,
        rules: RulesInterface,
        rules_def: dict[str, Any],
    ) -> None:
        hp_r = life_ratio(hero, rules_def)
        if hp_r < 0.50 and try_heal(state, hero, rules, rules_def):
            return
        if try_buff(state, hero, rules):
            return
        if hero.pos is None or target.pos is None:
            fallback_wait(state, hero, rules)
            return
        dist = chebyshev((hero.pos[1], hero.pos[2]), (target.pos[1], target.pos[2]))
        if hp_r < 0.25 and step_away(state, hero, (target.pos[1], target.pos[2]), rules, rules_def):
            return
        if try_offensive_ability(state, hero, target, rules, rules_def):
            return
        if dist >= 1 and step_toward(state, hero, (target.pos[1], target.pos[2]), rules):
            return
        fallback_wait(state, hero, rules)
