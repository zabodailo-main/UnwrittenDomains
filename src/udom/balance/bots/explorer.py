"""Explorer full-run bot: fights, loots, equips, heals, and descends dungeon levels."""

from __future__ import annotations

from typing import Any

from udom.balance.bots import (
    fallback_wait,
    life_ratio,
    step_toward,
    try_equip_best,
    try_heal,
    try_offensive_ability,
)
from udom.engine.actions import pickup
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface


class ExplorerBot:
    name = "explorer"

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
        if try_offensive_ability(state, hero, target, rules, rules_def):
            return
        if target.pos is not None and step_toward(
            state, hero, (target.pos[1], target.pos[2]), rules
        ):
            return
        fallback_wait(state, hero, rules)

    def act_explore(
        self,
        state: GameState,
        hero: Entity,
        rules: RulesInterface,
        rules_def: dict[str, Any],
    ) -> bool:
        """Execute one dungeon exploration turn. Returns ``True`` when descending."""
        if hero.pos is None:
            fallback_wait(state, hero, rules)
            return False
        lvl = state.current_level()
        hx, hy = hero.pos[1], hero.pos[2]

        if life_ratio(hero, rules_def) < 0.45 and try_heal(state, hero, rules, rules_def):
            return False

        foes = [
            e
            for e in state.entities.actors_on(lvl.id)
            if e.id != hero.id and e.faction == "hostile" and e.pos is not None
        ]
        if foes:
            foes.sort(key=lambda f: chebyshev((hx, hy), (f.pos[1], f.pos[2])))
            target = foes[0]
            dist = chebyshev((hx, hy), (target.pos[1], target.pos[2]))
            if dist <= 6:
                if try_offensive_ability(state, hero, target, rules, rules_def):
                    return False
                if step_toward(state, hero, (target.pos[1], target.pos[2]), rules):
                    return False

        if state.entities.at(lvl.id, hx, hy, kind="item"):
            if pickup(state, hero.id).ok:
                try_equip_best(state, hero, rules_def)
                return False

        down = next((e for e in lvl.exits if e.get("kind") == "down"), None)
        if down is not None:
            tx, ty = int(down["pos"][0]), int(down["pos"][1])
            if (hx, hy) == (tx, ty):
                return True
            if step_toward(state, hero, (tx, ty), rules):
                return False

        fallback_wait(state, hero, rules)
        return False
