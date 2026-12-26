"""Caster reference bot: casts abilities from range and manages PP/HP."""

from __future__ import annotations

from typing import Any

from udom.balance.bots import (
    fallback_wait,
    life_ratio,
    step_away,
    step_toward,
    try_heal,
    try_offensive_ability,
)
from udom.engine.actions import use_item
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface


class CasterBot:
    name = "caster"

    def act_duel(
        self,
        state: GameState,
        hero: Entity,
        target: Entity,
        rules: RulesInterface,
        rules_def: dict[str, Any],
    ) -> None:
        if life_ratio(hero, rules_def) < 0.45 and try_heal(state, hero, rules, rules_def):
            return
        if float(hero.stats.get("pp", 0.0)) < 4.0:
            for iid in list(hero.inventory):
                it = state.entities.get(iid)
                if it is not None and ("mana" in it.tags or "heal_pp" in it.stats):
                    if use_item(state, hero.id, it.id, rules).ok:
                        return
        if hero.pos is None or target.pos is None:
            fallback_wait(state, hero, rules)
            return
        dist = chebyshev((hero.pos[1], hero.pos[2]), (target.pos[1], target.pos[2]))
        if dist <= 1 and step_away(state, hero, (target.pos[1], target.pos[2]), rules, rules_def):
            return
        if try_offensive_ability(state, hero, target, rules, rules_def):
            return
        if not step_toward(state, hero, (target.pos[1], target.pos[2]), rules):
            fallback_wait(state, hero, rules)
