"""Choose the best gear in the pack for a fight, as far as the hero knows it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from udom.engine.entities import Entity, EntityStore
from udom.engine.items import (
    RING_SLOTS,
    WEAPON_SLOTS,
    held_weapon,
    is_launcher,
    item_hands,
    item_slot,
    total_matching_ammo,
)
from udom.engine.skills import skill_bonus_key

# About what one point adds to the hero's hits, damage and defense in `derive`.
_WORTH = {
    "armor": 2.0,
    "to_hit": 1.0,
    "dmg_min": 0.75,
    "dmg_max": 0.75,
    "dex_bonus": 1.5,
    "con_bonus": 1.5,
    "str_bonus": 1.0,
    "luck_bonus": 1.0,
    "int_bonus": 0.5,
    "wil_bonus": 0.5,
    "cha_bonus": 0.25,
    skill_bonus_key("endurance"): 1.0,
    skill_bonus_key("stealth"): 0.6,
}
_CASTER = {"int_bonus": 1.5, "wil_bonus": 1.0, "str_bonus": 0.5}
_FIGHTING = {"main_hand": ("melee",), "ranged": ("small_guns", "big_guns")}
_OTHER_SKILL = 0.2


def gear_score(item: Entity, hero: Entity, kind: str = "main_hand") -> float:
    """Return how much ``item`` helps ``hero`` in a fight with a ``kind`` of weapon."""
    worth = dict(_WORTH)
    base = {k: float(hero.stats.get(k, 0)) for k in ("str", "dex", "int", "wil")}
    if max(base["int"], base["wil"]) > max(base["str"], base["dex"]):
        worth |= _CASTER
    worth |= {skill_bonus_key(s): 1.2 for s in _FIGHTING.get(kind, ())}
    return sum(
        float(val) * worth.get(key, _OTHER_SKILL if key.startswith("skill_") else 0.0)
        for key, val in item.stats.items()
        if isinstance(val, (int, float))
    )


def best_outfit(
    hero: Entity, store: EntityStore, rules_def: Mapping[str, Any], part: str = ""
) -> dict[str, int]:
    """Return what the hero would wear at his best, by slot.

    ``part`` limits the change to the ``weapon`` with its shield, or to the ``apparel``. The hero
    keeps to the kind of weapon in hand, melee or ranged. Unrecognized things are left alone, and
    so is what is worn if nothing is better.
    """
    worn = dict(hero.equipment)
    on = set(worn.values())
    held = held_weapon(hero, store)
    by_slot: dict[str, list[Entity]] = {}
    for iid in hero.inventory:
        item = store.get(iid)
        slot = item_slot(item, rules_def) if item is not None else None
        if item is None or slot is None or (item.state.get("unknown") and iid not in on):
            continue
        slot = "ranged" if is_launcher(item, rules_def) else slot
        by_slot.setdefault("ring" if slot in RING_SLOTS else slot, []).append(item)

    kind = next((s for s in WEAPON_SLOTS if s in worn), "main_hand")
    arms = {
        "main_hand": by_slot.get("main_hand", []),
        "ranged": [
            e
            for e in by_slot.get("ranged", [])
            if e is held or total_matching_ammo(hero, e, store, rules_def)
        ],
    }
    if not arms[kind]:
        kind = next((s for s in WEAPON_SLOTS if arms[s]), kind)

    def rank(item: Entity) -> tuple[float, bool]:
        return gear_score(item, hero, kind), item.id in on

    best = dict(worn)
    if part != "weapon":
        for slot, items in by_slot.items():
            if slot not in (*WEAPON_SLOTS, "off_hand", "missile", "ring"):
                best[slot] = max(items, key=rank).id
        rings = sorted(by_slot.get("ring", []), key=rank, reverse=True)[: len(RING_SLOTS)]
        kept = {s: worn[s] for s in RING_SLOTS if worn.get(s) in {r.id for r in rings}}
        free = [s for s in RING_SLOTS if s not in kept]
        new = [r.id for r in rings if r.id not in kept.values()]
        best = {s: i for s, i in best.items() if s not in RING_SLOTS}
        best |= kept | dict(zip(free, new, strict=False))

    shield = max(by_slot.get("off_hand", []), key=rank, default=None)
    choices: list[Entity | None] = [held] if part == "apparel" else [*arms[kind]]
    sets: list[tuple[float, bool, dict[str, int]]] = []
    for weapon in choices or [None]:
        hands = {kind: weapon} if weapon is not None else {}
        if shield is not None and (weapon is None or item_hands(weapon, rules_def) < 2):
            hands["off_hand"] = shield
        ids = {s: e.id for s, e in hands.items()}
        same = all(worn.get(s) == i for s, i in ids.items())
        sets.append((sum(rank(e)[0] for e in hands.values()), same, ids))
    hands_now = (*WEAPON_SLOTS, "off_hand")
    return {s: i for s, i in best.items() if s not in hands_now} | max(
        sets, key=lambda s: s[:2]
    )[2]
