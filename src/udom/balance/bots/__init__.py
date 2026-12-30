"""Reference bots for headless balance simulations (BALANCE.md §2).

Bots use only public action APIs and ruleset ``define()`` metadata so they work
for any generated ruleset.
"""

from __future__ import annotations

from typing import Any, Protocol

from udom.engine.actions import (
    equip,
    move_or_bump,
    terrain_map,
    use_ability,
    use_item,
    wait,
)
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.engine.items import equipment_with, place_for
from udom.rules.api import chebyshev
from udom.rules.client import RulesInterface


class Bot(Protocol):
    name: str

    def act_duel(
        self,
        state: GameState,
        hero: Entity,
        target: Entity,
        rules: RulesInterface,
        rules_def: dict[str, Any],
    ) -> None: ...


def life_ratio(hero: Entity, rules_def: dict[str, Any]) -> float:
    life = str(rules_def.get("life_stat", "hp"))
    cur = float(hero.stats.get(life, 0.0))
    mx = max(1.0, float(hero.stats.get(f"{life}_max", cur)))
    return cur / mx


def try_heal(
    state: GameState, hero: Entity, rules: RulesInterface, rules_def: dict[str, Any]
) -> bool:
    for iid in list(hero.inventory):
        it = state.entities.get(iid)
        if it is not None and ("healing" in it.tags or "heal_hp" in it.stats):
            return use_item(state, hero.id, it.id, rules).ok
    # Try self-targeting abilities that cost PP if any exist.
    for aid in hero.state.get("abilities", ()):
        if aid in ("mend_wounds", "second_wind", "first_aid"):
            if use_ability(state, hero.id, aid, None, rules).ok:
                return True
    return False


def try_buff(state: GameState, hero: Entity, rules: RulesInterface) -> bool:
    for iid in list(hero.inventory):
        it = state.entities.get(iid)
        if it is not None and ("buff" in it.tags or "holy" in it.tags):
            if "blessed" not in hero.statuses and "hasted" not in hero.statuses:
                return use_item(state, hero.id, it.id, rules).ok
    return False


def step_toward(
    state: GameState, hero: Entity, target_pos: tuple[int, int], rules: RulesInterface
) -> bool:
    if hero.pos is None:
        return False
    hx, hy = hero.pos[1], hero.pos[2]
    tx, ty = target_pos
    dx = 0 if tx == hx else (1 if tx > hx else -1)
    dy = 0 if ty == hy else (1 if ty > hy else -1)
    for cdx, cdy in ((dx, dy), (dx, 0), (0, dy)):
        if cdx == 0 and cdy == 0:
            continue
        if move_or_bump(state, hero.id, cdx, cdy, rules).ok:
            return True
    return False


def step_away(
    state: GameState,
    hero: Entity,
    threat_pos: tuple[int, int],
    rules: RulesInterface,
    rules_def: dict[str, Any],
) -> bool:
    if hero.pos is None:
        return False
    lvl = state.current_level()
    tdefs = terrain_map(rules_def)
    hx, hy = hero.pos[1], hero.pos[2]
    cur_d = chebyshev((hx, hy), threat_pos)
    best_d = cur_d
    best: tuple[int, int] | None = None
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            nx, ny = hx + dx, hy + dy
            if not lvl.is_passable(nx, ny, tdefs):
                continue
            if state.entities.actor_at(lvl.id, nx, ny) is not None:
                continue
            d = chebyshev((nx, ny), threat_pos)
            if d > best_d:
                best_d = d
                best = (dx, dy)
    if best is not None:
        return move_or_bump(state, hero.id, best[0], best[1], rules).ok
    return False


def try_offensive_ability(
    state: GameState,
    hero: Entity,
    target: Entity,
    rules: RulesInterface,
    rules_def: dict[str, Any],
) -> bool:
    if hero.pos is None or target.pos is None:
        return False
    ab_map = {a["id"]: a for a in rules_def.get("abilities", ())}
    dist = chebyshev((hero.pos[1], hero.pos[2]), (target.pos[1], target.pos[2]))
    for aid in hero.state.get("abilities", ()):
        ab = ab_map.get(aid)
        if ab is None or ab.get("targeting") == "self":
            continue
        if dist <= int(ab.get("range", 1)):
            if use_ability(state, hero.id, aid, (target.pos[1], target.pos[2]), rules).ok:
                return True
    return False


def try_equip_best(state: GameState, hero: Entity, rules_def: dict[str, Any]) -> bool:
    for iid in list(hero.inventory):
        it = state.entities.get(iid)
        if it is None:
            continue
        slot = place_for(it, hero.equipment, rules_def)
        if slot is None or slot in hero.equipment:
            continue
        # Only what fills a free place: nothing that is in use has to make room for it.
        if set(hero.equipment) <= set(equipment_with(hero, it, state.entities, rules_def)):
            return equip(state, hero.id, iid, rules_def).ok
    return False


def fallback_wait(state: GameState, hero: Entity, rules: RulesInterface) -> None:
    wait(state, hero.id, rules)


def get_bot(name: str) -> Any:
    """Return a reference bot instance by name."""
    from udom.balance.bots.brute import BruteBot
    from udom.balance.bots.caster import CasterBot
    from udom.balance.bots.explorer import ExplorerBot
    from udom.balance.bots.skirmisher import SkirmisherBot
    from udom.balance.bots.survivor import SurvivorBot

    registry: dict[str, Any] = {
        "brute": BruteBot(),
        "caster": CasterBot(),
        "skirmisher": SkirmisherBot(),
        "survivor": SurvivorBot(),
        "explorer": ExplorerBot(),
    }
    return registry[name]
