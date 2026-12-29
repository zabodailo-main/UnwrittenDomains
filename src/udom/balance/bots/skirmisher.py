"""Skirmisher reference bot: kites and relies on ranged attacks/ammo."""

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
from udom.engine.actions import equip, throw_or_shoot
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.engine.items import (
    can_shoot_now,
    find_matching_ammo,
    is_launcher,
    weapon_to_swap_to,
)
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface


class SkirmisherBot:
    name = "skirmisher"

    def act_duel(
        self,
        state: GameState,
        hero: Entity,
        target: Entity,
        rules: RulesInterface,
        rules_def: dict[str, Any],
    ) -> None:
        if life_ratio(hero, rules_def) < 0.35 and try_heal(state, hero, rules, rules_def):
            return
        if hero.pos is None or target.pos is None:
            fallback_wait(state, hero, rules)
            return
        dist = chebyshev((hero.pos[1], hero.pos[2]), (target.pos[1], target.pos[2]))
        if dist <= 1 and step_away(state, hero, (target.pos[1], target.pos[2]), rules, rules_def):
            return
        spare = weapon_to_swap_to(hero, state.entities, rules_def)
        if spare is not None:
            bow = is_launcher(spare, rules_def)
            loaded = bow and find_matching_ammo(hero, spare, state.entities, rules_def)
            if (loaded and 3 <= dist <= 7) or (dist <= 1 and not bow):
                if equip(state, hero.id, spare.id, rules_def, rules=rules).ok:
                    return
        if 2 <= dist <= 7:
            for iid in list(hero.inventory):
                it = state.entities.get(iid)
                if it is not None and can_shoot_now(it, hero, rules_def):
                    if throw_or_shoot(
                        state, hero.id, it.id, (target.pos[1], target.pos[2]), rules
                    ).ok:
                        return
            if try_offensive_ability(state, hero, target, rules, rules_def):
                return
        if not step_toward(state, hero, (target.pos[1], target.pos[2]), rules):
            fallback_wait(state, hero, rules)
