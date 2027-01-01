"""What the dead leave behind, gold on the floor, and containers in dungeons."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.books import book_in_container
from udom.engine.cues import cue
from udom.engine.entities import Entity
from udom.engine.items import (
    is_ammo_item,
    is_lockpick,
    item_ammo_type,
    item_qty,
    player_carried_ammo_types,
)
from udom.engine.luck import drop_luck, hero_roll
from udom.engine.recognition import disguise
from udom.engine.rng import Rng, derive_seed
from udom.engine.skills import skill_ranks
from udom.gm.chat_subjects import item_taken
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

_DROP_CHANCE = 45  # Percent of killed creatures that leave an item.
# The dearest item a creature or container of danger ``d`` holds: base + d * step.
_VALUE_BASE, _VALUE_STEP = 30, 25

# How often each category of item turns up, by who carried it.
_ANYTHING = {
    "food": 18,
    "drink": 18,
    "potion": 20,
    "weapon": 14,
    "armor": 11,
    "shield": 5,
    "missile": 12,
    "scroll": 7,
    "ring": 2,
    "amulet": 2,
    "tool": 14,
}
_BEAST = {"food": 50, "drink": 30, "potion": 8, "missile": 6, "ring": 3, "amulet": 3}
_GRAVE = {
    "drink": 15,
    "weapon": 27,
    "armor": 20,
    "shield": 8,
    "scroll": 12,
    "ring": 9,
    "amulet": 9,
    "tool": 8,
}
_BEAST_TAGS = frozenset({"beast", "vermin", "insect", "plant"})
_GRAVE_TAGS = frozenset({"undead", "construct"})

_SMALL = (("Crate", "brown"), ("Barrel", "brown"), ("Chest", "yellow"))
_GLYPH = "&"
_CHESTS_LOCKED = 60  # Percent of the small chests. The main one always is.
_GUN_ERAS = frozenset({"blackpowder", "modern", "scifi"})


def ammo_bundle_qty(
    tpl: dict[str, Any], rng: Rng, tech_era: str = ""
) -> int:
    """Roll a generous ammo bundle size scaled for reusable vs expended rounds."""
    base = max(4, int(tpl.get("stats", {}).get("bundle", 10) or 10))
    if str(tech_era or "").lower() in _GUN_ERAS or "expended" in tpl.get("tags", ()):
        base = int(round(base * 1.5))
    lo = max(3, int(round(base * 0.65)))
    hi = max(lo, int(round(base * 1.35)))
    return rng.randint(lo, hi)


def roll_ammo_template(
    rules_def: dict[str, Any],
    rng: Rng,
    danger: int,
    preferred_types: tuple[str, ...] | list[str] = (),
    *,
    force_preferred: bool = False,
) -> dict[str, Any] | None:
    """Pick an ammo template, biasing 70% toward the player's carried weapon ammo types."""
    all_ammo = [
        t for t in rules_def.get("item_templates", ()) if is_ammo_item(t, rules_def)
    ]
    if not all_ammo:
        return None
    if force_preferred and preferred_types:
        want = rng.choice(list(preferred_types))
        matching = [t for t in all_ammo if item_ammo_type(t, rules_def) == want]
        if matching:
            return rng.choice(matching)
    candidates = [
        t
        for t in _affordable(list(rules_def.get("item_templates", ())), max(danger, 2))
        if is_ammo_item(t, rules_def)
    ]
    if not candidates:
        candidates = all_ammo
    if preferred_types and rng.randint(1, 100) <= 70:
        want = rng.choice(list(preferred_types))
        matching = [t for t in candidates if item_ammo_type(t, rules_def) == want]
        if matching:
            return rng.choice(matching)
    return rng.choice(candidates)


def _affordable(templates: list[dict[str, Any]], danger: int) -> list[dict[str, Any]]:
    top = _VALUE_BASE + _VALUE_STEP * max(1, danger)
    return [t for t in templates if float(t.get("stats", {}).get("value", 0)) <= top]


def roll_item(
    rules_def: dict[str, Any], rng: Rng, danger: int, weights: dict[str, int] | None = None
) -> dict[str, Any] | None:
    """Pick an item template that suits ``danger``, by category first."""
    by_category: dict[str, list[dict[str, Any]]] = {}
    for tpl in _affordable(list(rules_def.get("item_templates", ())), danger):
        by_category.setdefault(str(tpl.get("category", "")), []).append(tpl)
    odds = {c: w for c, w in (weights or _ANYTHING).items() if c in by_category}
    if not odds:
        return None
    roll = rng.randint(1, sum(odds.values()))
    for category, weight in odds.items():
        roll -= weight
        if roll <= 0:
            return rng.choice(by_category[category])
    return None


def _drop(
    state: GameState,
    tpl: dict[str, Any],
    pos: tuple[str, int, int],
    *,
    rules_def: dict[str, Any] | None = None,
    rng: Rng | None = None,
) -> Entity:
    from udom.gen.fallback._common import spawn_entity_from_template

    ent = spawn_entity_from_template(state.entities, "item", tpl, *pos)
    if is_ammo_item(tpl, rules_def) and rng is not None:
        era = str((rules_def or {}).get("tech_era") or "")
        ent.qty = ammo_bundle_qty(tpl, rng, era)
    elif is_lockpick(tpl) and rng is not None:
        ent.qty = rng.randint(1, 3)
    disguise(state, ent, rules_def or {})
    return ent


def _weights_for(victim: Entity) -> dict[str, int]:
    if victim.tags & _BEAST_TAGS:
        return _BEAST
    if victim.tags & _GRAVE_TAGS:
        return _GRAVE
    return _ANYTHING


def _divine_luck(state: GameState) -> tuple[int, int, str]:
    """Return ``(loot_luck, danger_shift, label)`` from the hero's active divine state."""
    player = state.entities.get(state.player_id)
    div = (player.state.get("divine") if player is not None else None) or {}
    if not isinstance(div, dict):
        return 0, 0, ""
    luck = int(div.get("loot_luck", 0) or 0)
    if luck == 0:
        return 0, 0, ""
    shift = 2 if luck >= 35 else (1 if luck >= 20 else (-1 if luck <= -15 else 0))
    lbl = (
        str(div.get("favor_short", "god"))
        if luck > 0
        else str(div.get("wrath_short", "god"))
    )
    return luck, shift, lbl


def drop_loot(
    state: GameState, victim: Entity, rules_def: dict[str, Any], *, gold: int = 0
) -> list[Entity]:
    """Leave gold, and sometimes an item, where ``victim`` fell. A boss always has an item."""
    if victim.pos is None:
        return []
    rng = Rng(derive_seed(state.seed, f"loot:{victim.id}"))
    luck, danger_shift, luck_god = _divine_luck(state)
    player = state.player()
    scavenging = 2 * skill_ranks(
        player.state, equipment=player.equipment, store=state.entities
    )["scavenging"]
    chance = max(15, min(85, _DROP_CHANCE + scavenging + luck // 2))
    dropped: list[Entity] = []
    is_boss = bool(victim.state.get("boss"))
    preferred_ammo = player_carried_ammo_types(state, rules_def)
    d100 = 0 if is_boss else rng.randint(1, 100)
    bent = hero_roll(state, rng, "find", d100, wins=lambda r: r <= chance, low_is_good=True)
    d100 = bent.value
    if is_boss or d100 <= chance:
        danger = max(1, int(victim.stats.get("danger", 1)) + danger_shift)
        tpl = roll_item(rules_def, rng, danger, _weights_for(victim))
        if tpl is not None:
            if is_ammo_item(tpl, rules_def) and preferred_ammo:
                biased = roll_ammo_template(rules_def, rng, danger, preferred_ammo)
                if biased is not None:
                    tpl = biased
            dropped.append(_drop(state, tpl, victim.pos, rules_def=rules_def, rng=rng))
    is_ranged_foe = "ranged" in victim.tags or victim.ai == "ranged_kite"
    if is_ranged_foe and not any(is_ammo_item(d, rules_def) for d in dropped):
        if rng.randint(1, 100) <= 60:
            danger = max(1, int(victim.stats.get("danger", 1)) + danger_shift)
            atpl = roll_ammo_template(rules_def, rng, danger, preferred_ammo)
            if atpl is not None:
                dropped.append(_drop(state, atpl, victim.pos, rules_def=rules_def, rng=rng))
    luck_tag = f" {luck // 2:+d}% {luck_god}" if luck else ""
    skill_tag = f" +{scavenging}% scavenging" if scavenging else ""
    tier_tag = f" tier{danger_shift:+d}" if danger_shift else ""
    outcome = dropped[0].name if dropped else "none"
    if is_boss:
        state.add_message(
            f"Loot roll ({victim.name}): boss drop{luck_tag}{tier_tag} -> {outcome}",
            importance="math",
        )
    else:
        cmp_op = "<=" if d100 <= chance else ">"
        state.add_message(
            f"Loot roll ({victim.name}): d100 {d100}{cmp_op}{chance}%{bent.note}"
            f" (base {_DROP_CHANCE}%{skill_tag}{luck_tag}{tier_tag}) -> {outcome}",
            importance="math",
        )
    if (luck_item := drop_luck(state, victim)) is not None:
        dropped.append(luck_item)
    names = [
        f"{item_qty(item)} {item.name}" if item_qty(item) > 1 else item.name
        for item in dropped
    ]
    if gold > 0:
        dropped.append(drop_gold(state, gold, victim.pos, rules_def))
        names.append(dropped[-1].name)
    if names:
        state.add_message(f"{victim.name} drops {' and '.join(names)}.")
    return dropped


def drop_gold(
    state: GameState, amount: int, pos: tuple[str, int, int], rules_def: dict[str, Any]
) -> Entity:
    """Put a pile of money on the floor."""
    return state.entities.create(
        "item",
        f"{amount} {stat_name(rules_def, 'gold').lower()}",
        "$",
        "yellow",
        pos=pos,
        tags={"gold"},
        stats={"gold_amount": float(amount), "value": float(amount)},
    )


def take_from_floor(state: GameState, rules_def: dict[str, Any]) -> None:
    """Open the containers and collect the money on the hero's tile."""
    player = state.player()
    if player.pos is None:
        return
    for item in state.entities.at(*player.pos, kind="item"):
        if is_container(item) and not item.state.get("lock"):
            _open(state, item, rules_def)
        elif item.stats.get("gold_amount"):
            amount = int(item.stats["gold_amount"])
            _add_gold(state, amount)
            cue(state, "coins")
            state.entities.remove(item.id)
            item_taken(state, item.name)
            state.add_message(f"You pick up {amount} {stat_name(rules_def, 'gold').lower()}.")


def _add_gold(state: GameState, amount: int) -> None:
    stats = state.player().stats
    stats["gold"] = float(stats.get("gold", 0)) + amount


# --- Containers ---------------------------------------------------------------------------


def is_container(item: Entity) -> bool:
    """Tell whether an item on the floor is a chest, crate or barrel."""
    return "container" in item.tags


def put_container(
    state: GameState, level: Level, rng: Rng, tile: tuple[int, int], *, danger: int
) -> None:
    """Put one small container on a tile."""
    name, color = rng.choice(_SMALL)
    state.entities.create(
        "item",
        name,
        _GLYPH,
        color,
        pos=(level.id, *tile),
        tags={"container"},
        state={"danger": danger, "main": False},
    )


def place_containers(
    state: GameState,
    level: Level,
    rules_def: dict[str, Any],
    *,
    beside: tuple[int, int] | None = None,
) -> None:
    """Put one to three containers on a new floor, and the main chest next to ``beside``."""
    from udom.engine.actions import terrain_map
    from udom.engine.locks import lock_box, plugs_way
    from udom.engine.needs import free_tiles

    rng = Rng(derive_seed(state.seed, f"{level.id}:containers"))
    lock_rng = Rng(derive_seed(state.seed, f"{level.id}:chest-locks"))
    tiles = free_tiles(state, level, rules_def)
    tdefs = terrain_map(rules_def)

    def _put(name: str, color: str, x: int, y: int, *, main: bool = False) -> None:
        box = state.entities.create(
            "item",
            name,
            _GLYPH,
            color,
            pos=(level.id, x, y),
            tags={"container"},
            state={"danger": level.danger, "main": main},
        )
        wanted = main or (name == "Chest" and lock_rng.randint(1, 100) <= _CHESTS_LOCKED)
        if wanted and not plugs_way(level, tdefs, (x, y)):
            lock_box(state, box, lock_rng)

    if beside is not None and tiles:
        bx, by = beside
        near = min(
            tiles,
            key=lambda t: (max(abs(t[0] - bx), abs(t[1] - by)), plugs_way(level, tdefs, t), t),
        )
        tiles.remove(near)
        _put("Treasure Chest", "magenta", *near, main=True)
    for _ in range(rng.randint(1, 3)):
        if tiles:
            _put(*rng.choice(_SMALL), *tiles.pop(rng.randrange(len(tiles))))


def _open(state: GameState, box: Entity, rules_def: dict[str, Any]) -> None:
    """Take the gold out of a container and spread its items on the floor below it."""
    assert box.pos is not None
    rng = Rng(derive_seed(state.seed, f"container:{box.id}"))
    luck, danger_shift, luck_god = _divine_luck(state)
    danger = max(1, int(box.state.get("danger", 1)))
    main = bool(box.state.get("main"))
    gold = danger * (rng.randint(35, 50) if main else rng.randint(3, 8))
    count = 3 if main else rng.randint(0, 2)
    eff_danger = max(1, danger + (4 if main else 0) + danger_shift)
    # The main chest holds better things than the floor around it.
    preferred_ammo = player_carried_ammo_types(state, rules_def)
    found = [roll_item(rules_def, rng, eff_danger) for _ in range(count)]
    items = []
    for tpl in found:
        if tpl is None:
            continue
        if is_ammo_item(tpl, rules_def) and preferred_ammo:
            biased = roll_ammo_template(rules_def, rng, eff_danger, preferred_ammo)
            if biased is not None:
                tpl = biased
        items.append(_drop(state, tpl, box.pos, rules_def=rules_def, rng=rng))
    book_rng = Rng(derive_seed(state.seed, f"book:{box.id}"))
    if (book := book_in_container(state, box, book_rng, rules_def)) is not None:
        book.pos = box.pos
        disguise(state, book, rules_def)
        items.append(book)
    if luck:
        state.add_message(
            f"Container luck ({box.name}): {luck:+d} {luck_god}, "
            f"danger {danger + (4 if main else 0)}->{eff_danger}",
            importance="math",
        )
    _add_gold(state, gold)
    state.entities.remove(box.id)
    item_labels = [
        f"{item_qty(i)} {i.name}" if item_qty(i) > 1 else i.name for i in items
    ]
    names = ", ".join([f"{gold} {stat_name(rules_def, 'gold').lower()}", *item_labels])
    state.add_message(
        f"You open the {box.name.lower()} and find {names}.", "important" if main else "normal"
    )
