"""Feats: what a skill at its PINNACLE may do all by itself while the hero uses it.

``pinnacles`` lists them and says who has which. This module rolls for them and does what they do.
The engine asks at each event (a blow, a meal, an opened lock...), and for a hero without the
feat the answer costs no dice.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from udom.engine.pinnacles import FEATS, pinnacle
from udom.engine.rng import Rng, derive_seed

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.engine.level import Level

Ops = list[dict[str, Any]]
VANISH_TURNS = 6
_HASTE_TURNS = 10
_BOSS_FACTOR = 3
_LEAP = 5  # How far a ricochet or a chain reaction gets.
_AILMENTS = ("poisoned", "bleeding", "burning")
_ATTRS = ("str", "dex", "con", "int", "wil", "cha", "luck")
_NOT_DOUBLED = frozenset({"value", "cure"})


def _dice(state: GameState) -> Rng:
    return state.rng.stream("feats")


def _has(state: GameState, key: str) -> int:
    hero = state.entities.get(state.player_id)
    return pinnacle(hero.state, key) if hero is not None else 0


def fires(state: GameState, key: str) -> bool:
    """Roll whether a feat of the hero happens now."""
    pct = _has(state, key)
    return bool(pct) and _dice(state).randint(1, 100) <= pct


def _line(key: str, text: str) -> str:
    return f"{FEATS[key].title}! {text}"


def _say(state: GameState, key: str, text: str) -> None:
    state.add_message(_line(key, text), "important")


def _told(key: str, text: str) -> dict[str, Any]:
    return {"op": "message", "text": _line(key, text)[:200], "importance": "important"}


def _is_boss(actor: Entity) -> bool:
    return bool(actor.state.get("boss") or "boss" in actor.tags)


def _stagger(foe: Entity, turns: int) -> None:
    foe.energy -= 100 * turns


def _enemies(state: GameState) -> list[Entity]:
    from udom.engine.actions import _is_hostile

    hero = state.player()
    actors = state.entities.actors_on(state.current_level_id)
    return [e for e in actors if e.pos is not None and _is_hostile(hero, e)]


def _around(
    state: GameState, center: Entity, reach: int, rules_def: Mapping[str, Any]
) -> list[Entity]:
    """Return the other enemies that something can get at from ``center``, the nearest first."""
    from udom.engine.actions import terrain_map
    from udom.engine.fov import has_line_of_sight
    from udom.rules.api import chebyshev

    if center.pos is None:
        return []
    here, level = center.pos[1:], state.levels[center.pos[0]]
    tdefs = terrain_map(dict(rules_def))
    found = [
        (chebyshev(here, e.pos[1:]), e.id, e)
        for e in _enemies(state)
        if e.id != center.id and e.pos is not None and e.pos[0] == level.id
    ]
    return [
        e
        for away, _, e in sorted(found, key=lambda f: f[:2])
        if away <= reach and e.pos and has_line_of_sight(level, here, e.pos[1:], tdefs)
    ]


def _wound(state: GameState, foe: Entity, amount: float, key: str) -> dict[str, Any]:
    return {
        "op": "damage",
        "target": foe.id,
        "amount": amount,
        "kind": "physical",
        "source": state.player_id,
        "math": f"{FEATS[key].title}: {foe.name} takes {amount:g}",
    }


def _hits(ops: Iterable[dict[str, Any]], target_id: int | None, source: int) -> Ops:
    return [
        op
        for op in ops
        if op.get("op") == "damage"
        and op.get("source") == source
        and float(op.get("amount", 0)) > 0
        and target_id in (None, op.get("target"))
    ]


def _multiply(hit: dict[str, Any], factor: int, key: str) -> None:
    hit["amount"] = float(hit["amount"]) * factor
    hit["math"] = f"{str(hit.get('math', ''))[:150]} | x{factor} {FEATS[key].title}"


# --- Fighting -----------------------------------------------------------------------------


def strike(
    state: GameState, ops: Ops, target: Entity, skill: str, rules_def: Mapping[str, Any]
) -> Ops:
    """Let the feats of the hero add to a blow or shot at ``target``."""
    ops = [dict(op) for op in ops]
    found = _hits(ops, target.id, state.player_id)
    if not found:
        return ops
    hit, hero = found[0], state.player()
    amount = float(hit["amount"])  # Of a deadly hit, others only get the ordinary part.
    life = str(rules_def.get("life_stat", "hp"))

    deadly = {"melee": "behead", "small_guns": "headshot"}.get(skill, "")
    unaware = not target.state.get("alerted")
    key = next(
        (k for k, may in (("ambush", unaware), (deadly, bool(deadly))) if may and fires(state, k)),
        "",
    )
    if key and _is_boss(target):
        _multiply(hit, _BOSS_FACTOR, key)
        ops.append(_told(key, f"{target.name} is hit three times as hard."))
    elif key:
        hit["deadly"] = True
        hit["amount"] = max(float(hit["amount"]), float(target.stats.get(life, 1)))
        hit["math"] = f"{str(hit.get('math', ''))[:150]} | {FEATS[key].title}"
        ops.append(_told(key, f"{target.name} dies on the spot."))
    else:
        for key, factor, may in (("overkill", 3, skill == "big_guns"), ("weak_spot", 2, True)):
            if may and fires(state, key):
                _multiply(hit, factor, key)
                ops.append(_told(key, f"{target.name} is hit {factor} times as hard."))
    if not hit.get("deadly"):
        amount = float(hit["amount"])

    if skill == "melee":
        others = [e for e in _around(state, hero, 1, rules_def) if e.id != target.id]
        if others and fires(state, "whirlwind"):
            ops.append(_told("whirlwind", "You spin and hit everyone around you."))
            ops += [_wound(state, e, amount, "whirlwind") for e in others]
        if fires(state, "red_thirst"):
            more = max(1, int(amount / 2))
            ops.append({"op": "heal", "target": hero.id, "amount": more, "stat": life})
            ops.append(_told("red_thirst", f"The blood of {target.name} heals you (+{more} HP)."))
        if fires(state, "flying_kick"):
            ops += _throw_back(hero, target, "flying_kick")
    elif skill == "small_guns":
        if fires(state, "ricochet") and (near := _around(state, target, _LEAP, rules_def)):
            ops.append(_told("ricochet", f"The shot flies on and hits {near[0].name}."))
            ops.append(_wound(state, near[0], amount, "ricochet"))
        if fires(state, "pinned"):
            _stagger(target, 3)
            ops.append(_told("pinned", f"{target.name} can't move for 3 turns."))
    elif skill == "big_guns":
        if fires(state, "explosion") and (near := _around(state, target, 1, rules_def)):
            ops.append(_told("explosion", f"It tears up everyone around {target.name}."))
            half = max(1, int(amount / 2))
            ops += [_wound(state, e, half, "explosion") for e in near]
        if fires(state, "shockwave"):
            ops += _throw_back(hero, target, "shockwave")

    if not target.state.get("robbed") and fires(state, "light_fingers"):
        from udom.rules.content import stat_name

        target.state["robbed"] = True
        money = _dice(state).randint(3, 8) * (2 + int(target.stats.get("danger", 1)))
        ops.append({"op": "mod_stat", "target": hero.id, "stat": "gold", "delta": money})
        label = stat_name(dict(rules_def), "gold").lower()
        ops.append(_told("light_fingers", f"You take {money} {label} from {target.name}."))
    return ops


def _throw_back(hero: Entity, target: Entity, key: str) -> Ops:
    assert hero.pos is not None
    _stagger(target, 2)
    return [
        {"op": "knockback", "target": target.id, "from": [*hero.pos[1:]], "distance": 3},
        _told(key, f"{target.name} flies through the air."),
    ]


def cast(
    state: GameState, ops: Ops, cost: tuple[str, float], rules_def: Mapping[str, Any]
) -> Ops:
    """Let the feats of the hero add to an ability."""
    ops = heal([dict(op) for op in ops], state, rules_def)
    hits = _hits(ops, None, state.player_id)
    if hits and fires(state, "weak_spot"):
        for hit in hits:
            _multiply(hit, 2, "weak_spot")
        ops.append(_told("weak_spot", "It hurts twice as much."))
    if hits and fires(state, "echo"):
        ops.append(_told("echo", "It hits a second time."))
        ops += [dict(hit) for hit in hits]
    if hits and _has(state, "chain"):
        struck = {hit["target"] for hit in hits}
        first = state.entities.get(hits[0]["target"])
        near = _around(state, first, _LEAP, rules_def) if first is not None else []
        foe = next((e for e in near if e.id not in struck), None)
        if foe is not None and fires(state, "chain"):
            kind = hits[0].get("kind", "physical")
            ops.append(_told("chain", f"It leaps to {foe.name}."))
            ops.append({**_wound(state, foe, hits[0]["amount"], "chain"), "kind": kind})
    if cost[1] > 0 and fires(state, "free_magic"):
        ops.append(
            {"op": "mod_stat", "target": state.player_id, "stat": cost[0], "delta": cost[1]}
        )
        ops.append(_told("free_magic", f"You get {cost[1]:g} {cost[0].upper()} back."))
    return ops


def suffer(state: GameState, ops: Ops, attacker: Entity, rules_def: Mapping[str, Any]) -> Ops:
    """Let the feats of the hero answer a hit by ``attacker``."""
    found = _hits(ops, state.player_id, attacker.id)
    if not found:
        return ops
    if fires(state, "side_step"):
        return [_told("side_step", f"{attacker.name} hits nothing but air.")]
    if fires(state, "not_today"):
        return [_told("not_today", f"The hit of {attacker.name} does nothing to you.")]
    hero, ops = state.player(), list(ops)
    life = str(rules_def.get("life_stat", "hp"))
    amount = sum(float(op["amount"]) for op in found)
    if amount >= float(hero.stats.get(life, 1)):
        return ops
    if fires(state, "porcupine"):
        ops.append(_told("porcupine", f"{attacker.name} hurts itself on you."))
        ops.append(_wound(state, attacker, amount, "porcupine"))
    if not attacker.state.get("scarred") and fires(state, "scars"):
        attacker.state["scarred"] = True
        for stat in (f"{life}_max", life):
            ops.append({"op": "mod_stat", "target": hero.id, "stat": stat, "delta": 1})
        ops.append(_told("scars", "One more scar: +1 maximum HP for good."))
    if fires(state, "vanish"):
        hero.state["unseen_until"] = state.turn + VANISH_TURNS
        for foe in _enemies(state):
            foe.state["alerted"] = False
        ops.append(_told("vanish", f"Nobody sees you for {VANISH_TURNS} turns."))
    return ops


def overlooks(state: GameState, actor: Entity, sees_hero: bool) -> bool:
    """Tell whether an enemy takes no notice of the hero, who vanished or talked it over."""
    hero = state.player()
    if int(hero.state.get("unseen_until", 0)) > state.turn or actor.state.get("charmed"):
        return True
    if not sees_hero or actor.state.get("alerted") or _is_boss(actor):
        return False
    if actor.state.get("addressed") or not _has(state, "let_us_talk"):
        return False
    actor.state["addressed"] = True
    if not fires(state, "let_us_talk"):
        return False
    actor.state["charmed"] = True
    _say(state, "let_us_talk", f"{actor.name} nods and lets you be.")
    return True


def provoke(state: GameState, foe: Entity) -> None:
    """End the peace with somebody whom the hero has just hurt."""
    state.player().state.pop("unseen_until", None)
    if foe.state.pop("charmed", None):
        foe.state["alerted"] = True


def spoils(state: GameState, victim: Entity, gold: int, rules_def: dict[str, Any]) -> int:
    """Do what the hero's feats do after a kill. Returns the money that the victim leaves."""
    from udom.engine.bosses import forge_unique
    from udom.engine.items import format_item_label
    from udom.engine.loot import _drop, _weights_for, roll_item

    hero, life = state.player(), str(rules_def.get("life_stat", "hp"))
    danger = max(1, int(victim.stats.get("danger", 1)))
    if fires(state, "trophy"):
        top = float(hero.stats.get(f"{life}_max", 1))
        now = float(hero.stats.get(life, 0))
        hero.stats[life] = min(top, now + max(1, int(top / 5)))
        if hero.stats[life] > now:
            _say(state, "trophy", f"You feel better (+{hero.stats[life] - now:g} HP).")
    if gold > 0 and fires(state, "gold_teeth"):
        gold *= 10
        _say(state, "gold_teeth", f"{victim.name} had a fortune in its mouth.")
    if victim.pos is None:
        return gold
    if fires(state, "two_pockets"):
        tpl = roll_item(rules_def, _dice(state), danger, _weights_for(victim))
        if tpl is not None:
            item = _drop(state, tpl, victim.pos, rules_def=rules_def, rng=_dice(state))
            _say(state, "two_pockets", f"{victim.name} also had {item.name}.")
    if fires(state, "butcher"):
        foods = [t for t in rules_def.get("item_templates", ()) if "food" in t.get("tags", ())]
        if foods:
            item = _drop(state, _dice(state).choice(foods), victim.pos, rules_def=rules_def)
            _say(state, "butcher", f"You make {item.name} out of {victim.name}.")
    if fires(state, "heirloom"):
        unique = forge_unique(
            state,
            Rng(derive_seed(state.seed, f"heirloom:{victim.id}")),
            danger,
            victim.name,
            f"An heirloom of {victim.name}.",
            rules_def,
        )
        if unique is not None:
            unique.pos = victim.pos
            label = format_item_label(unique, rules_def=rules_def)
            _say(state, "heirloom", f"{victim.name} leaves {label}.")
    return gold


# --- Body and road ------------------------------------------------------------------------


def heal(ops: Ops, state: GameState, rules_def: Mapping[str, Any]) -> Ops:
    """Let the feats of First Aid add to healing."""
    life, hero = str(rules_def.get("life_stat", "hp")), state.player()
    heals = [
        op
        for op in ops
        if op.get("op") == "heal" and op.get("target") == hero.id
        and (op.get("stat") or life) == life
    ]
    if not heals:
        return ops
    ops = list(ops)
    if fires(state, "miracle"):
        top = float(hero.stats.get(f"{life}_max", 1))
        ops.append({"op": "heal", "target": hero.id, "amount": top, "stat": life})
        ops += [{"op": "remove_status", "target": hero.id, "status": s} for s in _AILMENTS]
        ops.append(_told("miracle", "All your wounds close."))
    if fires(state, "adrenaline"):
        ops.append(
            {"op": "add_status", "target": hero.id, "status": "hasted", "turns": _HASTE_TURNS}
        )
        ops.append(_told("adrenaline", f"You are fast for {_HASTE_TURNS} turns."))
    return ops


def keeps(state: GameState, item: Entity, *, text: bool) -> bool:
    """Tell whether an item that was just used stays in the pack."""
    if text:
        if fires(state, "photographic"):
            _say(state, "photographic", f"You keep the {item.name}.")
            return True
    elif item.stats.get("heal_hp") and fires(state, "steady_hands"):
        _say(state, "steady_hands", f"There is still some {item.name} left.")
        return True
    return False


def after_reading(state: GameState, rules_def: Mapping[str, Any]) -> None:
    """Do what the hero's feats do after reading a book or scroll."""
    from udom.rules.content import stat_name

    hero = state.player()
    if fires(state, "between_lines"):
        most = {s["id"]: float(s.get("max", 99)) for s in rules_def.get("stats", ())}
        attrs = [a for a in _ATTRS if a in hero.stats and hero.stats[a] < most.get(a, 99)]
        if attrs:
            attr = _dice(state).choice(attrs)
            hero.stats[attr] = float(hero.stats[attr]) + 1
            _say(state, "between_lines", f"+1 {stat_name(dict(rules_def), attr)} for good.")
    visible = state.current_level().visible
    foes = [e for e in _enemies(state) if e.pos is not None and e.pos[1:] in visible]
    if foes and fires(state, "read_aloud"):
        for foe in foes:
            _stagger(foe, 3)
        _say(state, "read_aloud", "Everyone stops to listen for 3 turns.")


def feasts(state: GameState) -> bool:
    """Tell whether this meal or drink fills the hero in every way."""
    if not fires(state, "feast"):
        return False
    _say(state, "feast", "You are neither hungry nor thirsty any more.")
    return True


def step(state: GameState, cost: int) -> None:
    """Maybe give the time for a step back."""
    if fires(state, "quick_feet"):
        state.player().energy += cost


def arrive(state: GameState, level: Level, rules_def: dict[str, Any]) -> None:
    """Let a hero with sharp senses take in a place, once for each."""
    if not (_has(state, "sixth_sense") or _has(state, "hidden_cache")):
        return
    known = state.player().state.setdefault("sensed", [])
    if level.id in known:
        return
    known.append(level.id)
    if fires(state, "sixth_sense"):
        level.memory.update(range(level.width * level.height))
        _say(state, "sixth_sense", "You know your way around here.")
    if level.kind == "dungeon" and fires(state, "hidden_cache"):
        from udom.engine.loot import put_container
        from udom.engine.needs import free_tiles

        if tiles := free_tiles(state, level, rules_def):
            tile = _dice(state).choice(tiles)
            put_container(state, level, _dice(state), tile, danger=level.danger + 2)
            level.memory.add(level.index(*tile))
            _say(state, "hidden_cache", "You notice something that others walked past.")


# --- Locks, goods and finds ---------------------------------------------------------------


def lock_opened(state: GameState, level: Level, rules_def: dict[str, Any]) -> None:
    """Do what the hero's feats do after a lock gave way."""
    from udom.engine.locks import open_all
    from udom.engine.loot import _drop, roll_item

    hero = state.player()
    if fires(state, "double_bottom") and hero.pos is not None:
        tpl = roll_item(rules_def, _dice(state), level.danger + 3)
        if tpl is not None:
            item = _drop(state, tpl, hero.pos, rules_def=rules_def, rng=_dice(state))
            _say(state, "double_bottom", f"{item.name} falls out of the lock to your feet.")
    if fires(state, "open_sesame") and (more := open_all(state, level)):
        _say(state, "open_sesame", f"You hear {more} more lock{'s' * (more > 1)} click open.")


def _deal(state: GameState, merchant: Entity, key: str) -> bool:
    """Roll for a feat that each delivery of goods allows once, or buying would pay for itself."""
    delivery = int(merchant.state.get("stocked", 0))
    if merchant.state.get("generous") == delivery or not fires(state, key):
        return False
    merchant.state["generous"] = delivery
    return True


def is_free(state: GameState, merchant: Entity, item: Entity) -> bool:
    """Tell whether the merchant gives the hero an item for nothing."""
    if not _deal(state, merchant, "on_the_house"):
        return False
    _say(state, "on_the_house", f"{merchant.name} wants no money for {item.name}.")
    return True


def gift_with(state: GameState, merchant: Entity) -> Entity | None:
    """Return what the merchant adds to a purchase, if anything."""
    goods = [
        e
        for i in merchant.inventory
        if (e := state.entities.get(i)) is not None and not e.state.get("unique")
    ]
    if not goods or not _deal(state, merchant, "one_more"):
        return None
    extra = _dice(state).choice(goods)
    _say(state, "one_more", f"{merchant.name} adds {extra.name} for free.")
    return extra


def _is_gear(item: Entity, rules_def: dict[str, Any]) -> bool:
    from udom.engine.items import is_ammo_item, is_stackable_item, item_slot

    return bool(
        item_slot(item, rules_def)
        and not is_stackable_item(item, rules_def)
        and not is_ammo_item(item, rules_def)
    )


def appraise(
    state: GameState,
    item: Entity,
    rules_def: dict[str, Any],
    *,
    recognized: bool = False,
    bought: bool = False,
) -> None:
    """Let the feats of Appraisal look at gear that is new to the hero, or at a recognized thing."""
    from udom.engine.items import format_item_label
    from udom.engine.recognition import is_unknown

    if not any(_has(state, k) for k in ("hidden_quality", "collectors_eye")):
        return
    gear = _is_gear(item, rules_def)
    if (gear or recognized) and not is_unknown(item) and not item.state.get("appraised"):
        item.state["appraised"] = True
        if fires(state, "hidden_quality") and _improve(state, item, gear):
            label = format_item_label(item, rules_def=rules_def)
            _say(state, "hidden_quality", f"There is more to it: {label}.")
        # Goods that gain value in the shop could be sold right back at a profit.
        if not bought and item.stats.get("value") and fires(state, "collectors_eye"):
            item.stats["value"] = float(item.stats["value"]) * 3
            _say(state, "collectors_eye", f"{item.name} is worth {item.stats['value']:g}.")


def new_level(state: GameState, rules_def: dict[str, Any]) -> None:
    """Maybe find one more bonus in something that the hero wears."""
    from udom.engine.items import format_item_label

    worn = (state.entities.get(i) for i in dict.fromkeys(state.player().equipment.values()))
    gear = [e for e in worn if e is not None and _is_gear(e, rules_def)]
    if not gear or not fires(state, "second_look"):
        return
    item = _dice(state).choice(gear)
    if _improve(state, item, gear=True):
        label = format_item_label(item, rules_def=rules_def)
        _say(state, "second_look", f"You never noticed this before: {label}.")


def _improve(state: GameState, item: Entity, gear: bool) -> bool:
    """Give gear one more bonus, and make anything else work twice as well."""
    from udom.engine.skills import SKILLS, skill_bonus_key

    if gear:
        keys = [*(f"{a}_bonus" for a in _ATTRS), *(skill_bonus_key(s.id) for s in SKILLS)]
        keys = [k for k in keys if not item.stats.get(k)]
        if not keys:
            return False
        key = _dice(state).choice(keys)
        most = 2 + int(state.player().stats.get("level", 1)) // 10
        item.stats[key] = float(_dice(state).randint(1, most))
        return True
    better = [k for k, v in item.stats.items() if k not in _NOT_DOUBLED and v > 0]
    for key in better:
        item.stats[key] = float(item.stats[key]) * 2
    return bool(better)
