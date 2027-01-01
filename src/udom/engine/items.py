"""Consistent item stat formatting and mention annotation across UI and GM."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from udom.engine.luck import LUCKY_BONUS
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.entities import Entity, EntityStore
    from udom.engine.game import GameState

SLOT_LABELS: dict[str, str] = {
    "main_hand": "main",
    "off_hand": "off-hand",
    "body": "body",
    "head": "head",
    "feet": "feet",
    "neck": "neck",
    "ring_l": "ring",
    "ring_r": "ring",
    "ranged": "ranged",
    "missile": "ammo",
}

_ATTR_LABELS: tuple[tuple[str, str], ...] = (
    ("str_bonus", "STR"),
    ("dex_bonus", "DEX"),
    ("con_bonus", "CON"),
    ("int_bonus", "INT"),
    ("wil_bonus", "WIL"),
    ("cha_bonus", "CHA"),
    ("luck_bonus", "LUCK"),
)

# How much of a 0-100 meter food and drink fill, by template id. Anything else that is tagged
# as food, such as the GM's own creations, uses the default.
FOOD_VALUES: dict[str, float] = {"ration": 50.0, "bread_loaf": 35.0}
_DEFAULT_FOOD = 35.0
DRINK_VALUES: dict[str, float] = {"water_flask": 60.0, "spiced_cider": 40.0}
_DEFAULT_DRINK = 40.0
_POTION_WATER = 10.0

_HANDLED_KEYS: frozenset[str] = frozenset(
    {
        "dmg_min",
        "dmg_max",
        "to_hit",
        "range",
        "armor",
        "heal_hp",
        "heal_pp",
        "cure",
        "grant_status_hasted",
        "grant_status_blessed",
        "grant_status_lucky",
        "luck_gain",
        "aoe_dmg",
        "reveal_radius",
        "gold_amount",
        "value",
        "bundle",
        *(k for k, _ in _ATTR_LABELS),
    }
)


def _money_label(rules_def: Mapping[str, Any] | None) -> str:
    if rules_def and rules_def.get("themed"):
        return stat_name(dict(rules_def), "gold")
    return "Au"


def _fmt_num(val: float) -> str:
    if float(val).is_integer():
        return str(int(round(val)))
    return f"{val:g}"


def _fmt_signed(val: float) -> str:
    if float(val).is_integer():
        return f"{int(round(val)):+d}"
    return f"{val:+g}"


def _template_for(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None
) -> Mapping[str, Any] | None:
    if not rules_def:
        return None
    if isinstance(item_or_tpl, Mapping):
        tid = item_or_tpl.get("id") or item_or_tpl.get("template_id")
    else:
        tid = getattr(item_or_tpl, "template_id", None)
    if not tid:
        return None
    for tpl in rules_def.get("item_templates", ()):
        if isinstance(tpl, Mapping) and tpl.get("id") == tid:
            return tpl
    return None


def item_slot(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> str | None:
    """Return the equipment slot ID for an item entity or template, or ``None``.

    Ammo has none: the weapon takes it from the pack.
    """
    if is_weapon_ammo(item_or_tpl, rules_def):
        return None
    tpl = _template_for(item_or_tpl, rules_def)
    if tpl is not None and tpl.get("slot"):
        return str(tpl["slot"])
    if isinstance(item_or_tpl, Mapping):
        slot = item_or_tpl.get("slot")
        return str(slot) if slot else None
    state = getattr(item_or_tpl, "state", None)
    if isinstance(state, Mapping) and state.get("slot"):
        return str(state["slot"])
    return None


RING_SLOTS: tuple[str, ...] = ("ring_l", "ring_r")


def place_for(
    item: Entity, worn: Mapping[str, int], rules_def: Mapping[str, Any] | None = None
) -> str | None:
    """Return the slot where ``item`` is worn or would go, or ``None`` if it can't be worn.

    A ring fits on both hands: it goes on a free one, and else on the hand it was made for.
    """
    slot = item_slot(item, rules_def)
    if slot not in RING_SLOTS:
        return slot
    known = (rules_def or {}).get("slots") or RING_SLOTS
    hands = [slot, *(s for s in RING_SLOTS if s != slot and s in known)]
    on = next((s for s in hands if worn.get(s) == item.id), None)
    return on or next((s for s in hands if s not in worn), slot)


# The hero holds one weapon at a time, in one of these slots.
WEAPON_SLOTS: tuple[str, ...] = ("main_hand", "ranged")
_RANGED_TAGS: frozenset[str] = frozenset({"ranged", "ammo", "throwable", "missile"})
_AMMO_TAG_PREFIX = "ammo_type:"
_FALLBACK_AMMO_LABELS: dict[str, str] = {
    "light_ammo": "Light Ammo",
    "arrow_ammo": "Arrows",
    "bolt_ammo": "Bolts",
    "scatter_ammo": "Shot",
}
_EXPENDED_ERAS: frozenset[str] = frozenset({"blackpowder", "modern", "scifi"})


def item_qty(item: Any) -> int:
    """Return stack quantity of an item entity (always >= 1)."""
    if isinstance(item, Mapping):
        return max(1, int(item.get("qty", 1) or 1))
    return max(1, int(getattr(item, "qty", 1) or 1))


def pile_qty(pile: Iterable[Any]) -> int:
    """Return total unit count across a pile of item entities."""
    return sum(item_qty(item) for item in pile)


def _all_tags(item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None) -> set[str]:
    _, tags, _ = _identity(item_or_tpl)
    tpl = _template_for(item_or_tpl, rules_def)
    if tpl is not None:
        tags |= {str(t) for t in tpl.get("tags", ())}
    return tags


def item_ammo_type(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> str:
    """Return the ``ammo_type`` id (e.g. ``'arrow_ammo'``) for a launcher or ammo, or ``''``."""
    for tag in sorted(_all_tags(item_or_tpl, rules_def)):
        if tag.startswith(_AMMO_TAG_PREFIX):
            return tag[len(_AMMO_TAG_PREFIX) :]
    return ""


def _pluralize_ammo(name: str) -> str:
    low = name.lower()
    if low.endswith(("s", "shot", "ammo", "lead")):
        return name
    if low.endswith(("ch", "sh", "x")):
        return f"{name}es"
    return f"{name}s"


def ammo_type_label(ammo_type: str, rules_def: Mapping[str, Any] | None = None) -> str:
    """Return an era-matched label for ``ammo_type`` derived from the active ruleset."""
    if not ammo_type:
        return ""
    if rules_def:
        for tpl in rules_def.get("item_templates", ()):
            if not isinstance(tpl, Mapping):
                continue
            if str(tpl.get("category", "")) != "missile":
                continue
            if item_ammo_type(tpl, rules_def) == ammo_type:
                name = str(tpl.get("name", "")).strip()
                if name:
                    return _pluralize_ammo(name)
    return _FALLBACK_AMMO_LABELS.get(ammo_type, ammo_type.replace("_", " ").title())


def is_launcher(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for bows, slings, crossbows, and firearms that consume ammo."""
    slot = item_slot(item_or_tpl, rules_def)
    if slot == "ranged":
        return True
    tpl = _template_for(item_or_tpl, rules_def)
    category = str(
        (tpl or {}).get("category")
        or (item_or_tpl.get("category", "") if isinstance(item_or_tpl, Mapping) else "")
    )
    tags = _all_tags(item_or_tpl, rules_def)
    return category == "weapon" and "ranged" in tags


def is_ammo_item(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for expendable/recoverable projectiles and thrown ammo stacks."""
    if is_launcher(item_or_tpl, rules_def):
        return False
    tpl = _template_for(item_or_tpl, rules_def)
    category = str(
        (tpl or {}).get("category")
        or (item_or_tpl.get("category", "") if isinstance(item_or_tpl, Mapping) else "")
    )
    tags = _all_tags(item_or_tpl, rules_def)
    return category == "missile" or "ammo" in tags


def is_weapon_ammo(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for ammo that only a matching weapon can use, unlike throwing knives."""
    tags = _all_tags(item_or_tpl, rules_def)
    return "ammo" in tags and bool(item_ammo_type(item_or_tpl, rules_def))


def is_self_thrown(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for items meant to be thrown directly by hand without a launcher."""
    tags = _all_tags(item_or_tpl, rules_def)
    return bool({"self_thrown", "throwable"} & tags) and not item_ammo_type(
        item_or_tpl, rules_def
    )


def is_stackable_item(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for items that stack via ``Entity.qty``."""
    return is_ammo_item(item_or_tpl, rules_def) or is_lockpick(item_or_tpl)


def is_lockpick(item_or_tpl: Any) -> bool:
    """Return ``True`` for what opens a lock and breaks when it fails."""
    return "lockpick" in _all_tags(item_or_tpl, None)


def is_expended_ammo(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for bullets/shells/cells that are consumed (0% floor recovery)."""
    if is_self_thrown(item_or_tpl, rules_def):
        return False
    tags = _all_tags(item_or_tpl, rules_def)
    if "expended" in tags:
        return True
    era = str((rules_def or {}).get("tech_era") or "").lower()
    return era in _EXPENDED_ERAS


def is_ranged_item(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for shooting/ranged weapons, throwables, and expendable ammo."""
    slot = item_slot(item_or_tpl, rules_def)
    if slot in ("ranged", "missile"):
        return True
    tpl = _template_for(item_or_tpl, rules_def)
    if tpl is not None and str(tpl.get("category", "")) == "missile":
        return True
    if isinstance(item_or_tpl, Mapping) and str(item_or_tpl.get("category", "")) == "missile":
        return True
    if _all_tags(item_or_tpl, rules_def) & _RANGED_TAGS:
        return True
    return float(_extract_stats(item_or_tpl, rules_def).get("range", 0) or 0) > 0


def can_shoot_now(
    item: Entity, actor: Entity, rules_def: Mapping[str, Any] | None = None
) -> bool:
    """Return ``True`` for the ranged weapon in hand and for anything meant to be thrown."""
    if is_launcher(item, rules_def):
        return item.id in actor.equipment.values()
    return is_ranged_item(item, rules_def) and not is_weapon_ammo(item, rules_def)


def find_matching_ammo(
    actor: Entity,
    launcher: Any,
    store: EntityStore,
    rules_def: Mapping[str, Any] | None = None,
) -> Entity | None:
    """Return the first stack in the pack that ``launcher`` can fire."""
    want = item_ammo_type(launcher, rules_def)
    if not want:
        return None
    for iid in actor.inventory:
        item = store.get(iid)
        if (
            item is not None
            and is_ammo_item(item, rules_def)
            and item_ammo_type(item, rules_def) == want
        ):
            return item
    return None


def total_matching_ammo(
    actor: Entity,
    launcher_or_type: Any,
    store: EntityStore,
    rules_def: Mapping[str, Any] | None = None,
) -> int:
    """Sum total rounds matching ``launcher_or_type`` across ``actor.inventory``."""
    want = (
        launcher_or_type
        if isinstance(launcher_or_type, str)
        else item_ammo_type(launcher_or_type, rules_def)
    )
    if not want:
        return 0
    total = 0
    for iid in actor.inventory:
        item = store.get(iid)
        if (
            item is not None
            and is_ammo_item(item, rules_def)
            and item_ammo_type(item, rules_def) == want
        ):
            total += item_qty(item)
    return total


def player_carried_ammo_types(
    state: GameState, rules_def: Mapping[str, Any] | None = None
) -> list[str]:
    """Return unique ``ammo_type`` ids of ranged launchers the player carries."""
    player = state.entities.get(state.player_id)
    if player is None:
        return []
    found: list[str] = []
    # Check equipped launcher first so its ammo type leads the list.
    eq_id = player.equipment.get("ranged")
    ordered = ([eq_id] if eq_id is not None else []) + [
        iid for iid in player.inventory if iid != eq_id
    ]
    for iid in ordered:
        item = state.entities.get(iid)
        if item is None or not is_launcher(item, rules_def):
            continue
        atype = item_ammo_type(item, rules_def)
        if atype and atype not in found:
            found.append(atype)
    return found


def item_hands(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> int:
    """Return how many hands a weapon takes, 1 or 2, or 0 for anything that isn't a weapon."""
    slot = item_slot(item_or_tpl, rules_def)
    if slot != "main_hand" and not is_launcher(item_or_tpl, rules_def):
        return 0
    tpl = _template_for(item_or_tpl, rules_def)
    own = item_or_tpl if isinstance(item_or_tpl, Mapping) else getattr(item_or_tpl, "state", {})
    for source in (tpl or {}, own):
        if source.get("hands") in (1, 2):
            return int(source["hands"])
    heavy = "heavy" in _all_tags(item_or_tpl, rules_def)
    return 2 if heavy or slot != "main_hand" else 1


def equipment_with(
    entity: Entity, item: Entity, store: EntityStore, rules_def: Mapping[str, Any] | None = None
) -> dict[str, int]:
    """Return what ``entity`` would wear with ``item`` put on.

    There is one weapon in hand, melee or ranged, and a shield needs a free hand beside it.
    """
    worn = dict(entity.equipment)
    slot = place_for(item, worn, rules_def)
    if slot is None:
        return worn
    if slot == "missile" and is_launcher(item, rules_def):
        slot = "ranged"
    if slot in WEAPON_SLOTS:
        for other in WEAPON_SLOTS:
            worn.pop(other, None)
        if item_hands(item, rules_def) == 2:
            worn.pop("off_hand", None)
    elif slot == "off_hand":
        for other in WEAPON_SLOTS:
            held = store.get(worn.get(other, -1))
            if held is not None and item_hands(held, rules_def) == 2:
                del worn[other]
    worn[slot] = item.id
    return worn


def wear_kit_item(
    entity: Entity,
    item: Entity,
    store: EntityStore,
    rules_def: Mapping[str, Any] | None = None,
    *,
    prefer: str = "ranged",
) -> None:
    """Put on a piece of a starting kit if its place is free.

    Of a melee and a ranged weapon, the one for the slot ``prefer`` ends up in hand.
    """
    slot = place_for(item, entity.equipment, rules_def)
    if slot is None or slot in entity.equipment:
        return
    worn = equipment_with(entity, item, store, rules_def)
    if slot == prefer or set(entity.equipment) <= set(worn):
        entity.equipment = worn


def mend_launchers(store: EntityStore, rules_def: Mapping[str, Any] | None = None) -> None:
    """Bring items made before their template became a launcher in line with it."""
    for item in store.all():
        if item.kind != "item" or "range" in item.stats or not is_launcher(item, rules_def):
            continue
        if (tpl := _template_for(item, rules_def)) is not None and "range" in tpl.get("stats", {}):
            item.stats["range"] = float(tpl["stats"]["range"])
            item.glyph = str(tpl.get("glyph") or item.glyph)
            item.tags = list(dict.fromkeys([*item.tags, *tpl.get("tags", ())]))


def migrate_ranged_slots(
    entity: Entity, store: EntityStore, rules_def: Mapping[str, Any] | None = None
) -> list[Entity]:
    """Bring older equipment in line with today's slots and return what had to come off.

    Launchers move from ``'missile'`` to ``'ranged'``, ammo goes back to the pack, and of two
    weapons, or a two-handed weapon and a shield, only the melee weapon or the weapon stays.
    """
    worn = entity.equipment
    off: list[Entity] = []
    item = store.get(worn.get("missile", -1))
    if item is not None and is_launcher(item, rules_def):
        worn.setdefault("ranged", worn.pop("missile"))
    elif item is not None and is_weapon_ammo(item, rules_def):
        del worn["missile"]
        # The ammo that was ready tells which weapon the hero wants to use.
        want = item_ammo_type(item, rules_def)
        for other in filter(None, map(store.get, entity.inventory)):
            if is_launcher(other, rules_def) and item_ammo_type(other, rules_def) == want:
                sets = entity.state.setdefault("weapon_sets", {})
                sets.setdefault("ranged", {"ranged": other.id})
                break
    held = store.get(worn.get("main_hand", -1))
    if held is not None and item_slot(held, rules_def) == "ranged":
        worn.setdefault("ranged", worn.pop("main_hand"))
    if "main_hand" in worn and "ranged" in worn:
        bow = store.get(worn.pop("ranged"))
        if bow is not None:
            entity.state.setdefault("weapon_sets", {})["ranged"] = {"ranged": bow.id}
            off.append(bow)
    weapon = next((w for s in WEAPON_SLOTS if (w := store.get(worn.get(s, -1)))), None)
    if weapon is not None and "off_hand" in worn and item_hands(weapon, rules_def) == 2:
        shield = store.get(worn.pop("off_hand"))
        if shield is not None:
            off.append(shield)
    return off


def held_weapon(entity: Entity, store: EntityStore) -> Entity | None:
    """Return the weapon in hand, melee or ranged."""
    return next((w for s in WEAPON_SLOTS if (w := store.get(entity.equipment.get(s, -1)))), None)


def other_set(entity: Entity) -> list[int]:
    """Return the weapon that is put away for a quick change, and the shield used with it."""
    sets = entity.state.get("weapon_sets", {})
    found: list[int] = []
    for slot in WEAPON_SLOTS:
        kept = sets.get(slot, {})
        if slot in entity.equipment or kept.get(slot) not in entity.inventory:
            continue
        found += [kept[s] for s in (slot, "off_hand") if kept.get(s) in entity.inventory]
    return [i for i in dict.fromkeys(found) if i not in entity.equipment.values()]


def weapon_to_swap_to(
    entity: Entity,
    store: EntityStore,
    rules_def: Mapping[str, Any] | None = None,
    slot: str | None = None,
) -> Entity | None:
    """Return the weapon of the other kind: the one used last, else the best in the pack.

    ``slot`` asks for one kind, which matters with empty hands.
    """
    kinds = ("main_hand",) if "ranged" in entity.equipment else ("ranged",)
    if held_weapon(entity, store) is None:
        kinds = WEAPON_SLOTS
    if slot is not None:
        kinds = (slot,)
    pack = [e for i in entity.inventory if (e := store.get(i)) is not None]

    def _worth(item: Entity) -> tuple[bool, float]:
        loaded = not is_launcher(item, rules_def) or total_matching_ammo(
            entity, item, store, rules_def
        )
        return bool(loaded), sum(float(item.stats.get(k, 0)) for k in ("dmg_min", "dmg_max"))

    for kind in kinds:
        fitting = [i for i in pack if item_slot(i, rules_def) == kind]
        used = entity.state.get("weapon_sets", {}).get(kind, {}).get(kind)
        last = next((i for i in fitting if i.id == used), None)
        if last is not None or fitting:
            return last or max(fitting, key=_worth)
    return None


def _identity(item_or_tpl: Any) -> tuple[str, set[str], str]:
    """Return the template id, tags and glyph of an item entity or template."""
    if isinstance(item_or_tpl, Mapping):
        tid = item_or_tpl.get("template_id") or item_or_tpl.get("id")
        tags, glyph = item_or_tpl.get("tags"), item_or_tpl.get("glyph")
    else:
        tid = getattr(item_or_tpl, "template_id", None)
        tags, glyph = getattr(item_or_tpl, "tags", None), getattr(item_or_tpl, "glyph", "")
    return str(tid or ""), {str(t) for t in tags or ()}, str(glyph or "")


def food_value(item_or_tpl: Any) -> float:
    """Return how much of the food meter eating the item fills."""
    tid, tags, _ = _identity(item_or_tpl)
    return FOOD_VALUES.get(tid, _DEFAULT_FOOD) if "food" in tags else 0.0


def drink_value(item_or_tpl: Any) -> float:
    """Return how much of the water meter drinking the item fills."""
    tid, tags, glyph = _identity(item_or_tpl)
    if "drink" in tags:
        return DRINK_VALUES.get(tid, _DEFAULT_DRINK)
    potion = "consumable" in tags and (glyph == "!" or "potion" in tid)
    return _POTION_WATER if potion else 0.0


def _extract_stats(
    item_or_tpl: Any, rules_def: Mapping[str, Any] | None = None
) -> Mapping[str, Any]:
    if isinstance(item_or_tpl, Mapping):
        if "stats" in item_or_tpl and isinstance(item_or_tpl["stats"], Mapping):
            return item_or_tpl["stats"]
        return item_or_tpl
    raw = getattr(item_or_tpl, "stats", None)
    if isinstance(raw, Mapping) and raw:
        return raw
    tpl = _template_for(item_or_tpl, rules_def)
    if tpl is not None and isinstance(tpl.get("stats"), Mapping):
        return tpl["stats"]
    return {}


def _cured(rules_def: Mapping[str, Any] | None) -> str:
    """Return what this world calls the two conditions that a cure ends."""
    names = {s["id"]: str(s["name"]) for s in (rules_def or {}).get("statuses", ())}
    plain = {"poisoned": "poison", "bleeding": "bleed"}
    return "/".join(
        word if names.get(sid, sid).lower() == sid else names[sid] for sid, word in plain.items()
    )


def format_item_stats(
    item_or_tpl: Any,
    *,
    slot: str | None = None,
    rules_def: Mapping[str, Any] | None = None,
    include_slot: bool = False,
    include_value: bool = False,
) -> str:
    """Format an item's mechanical stats into a concise, human-readable string."""
    own_state = getattr(item_or_tpl, "state", None)
    if isinstance(own_state, Mapping) and own_state.get("unknown"):
        return "not recognized"
    stats = _extract_stats(item_or_tpl, rules_def)
    parts: list[str] = []
    if "book" in (getattr(item_or_tpl, "tags", None) or ()):
        from udom.engine.books import describe_book

        parts += describe_book(item_or_tpl, dict(rules_def or {})).split(", ")
    resolved_slot = slot if slot is not None else item_slot(item_or_tpl, rules_def)
    if include_slot and resolved_slot:
        parts.append(SLOT_LABELS.get(resolved_slot, resolved_slot.replace("_", "-")))

    dmin = float(stats.get("dmg_min", 0) or 0)
    dmax = float(stats.get("dmg_max", 0) or 0)
    if dmin > 0 or dmax > 0:
        parts.append(f"Dmg {_fmt_num(dmin)}-{_fmt_num(max(dmin, dmax))}")

    to_hit = float(stats.get("to_hit", 0) or 0)
    if to_hit != 0:
        parts.append(f"{_fmt_signed(to_hit)} Hit")

    rng = float(stats.get("range", 0) or 0)
    if rng > 0:
        parts.append(f"Rng {_fmt_num(rng)}")

    atype = item_ammo_type(item_or_tpl, rules_def)
    if atype:
        lbl = ammo_type_label(atype, rules_def)
        if is_launcher(item_or_tpl, rules_def):
            parts.append(f"uses {lbl}")
        elif is_ammo_item(item_or_tpl, rules_def):
            parts.append(f"ammo: {lbl}")

    armor = float(stats.get("armor", 0) or 0)
    if armor != 0:
        parts.append(f"{_fmt_signed(armor)} Arm")

    for key, label in _ATTR_LABELS:
        val = float(stats.get(key, 0) or 0)
        if val != 0:
            parts.append(f"{_fmt_signed(val)} {label}")

    from udom.engine.skills import SKILLS, skill_bonus_key

    _gun_eras = {"blackpowder", "modern", "scifi"}
    use_guns = str((rules_def or {}).get("tech_era") or "").lower() in _gun_eras
    skill_bonus_keys: set[str] = set()
    for sk in SKILLS:
        skey = skill_bonus_key(sk.id)
        skill_bonus_keys.add(skey)
        sval = float(stats.get(skey, 0) or 0)
        if sval != 0:
            parts.append(f"{_fmt_signed(sval)} {sk.gun_name if use_guns else sk.name}")

    hands = item_hands(item_or_tpl, rules_def)
    if hands:
        parts.append(f"{hands}H")

    heal_hp = float(stats.get("heal_hp", 0) or 0)
    if heal_hp > 0:
        parts.append(f"+{_fmt_num(heal_hp)} HP")

    heal_pp = float(stats.get("heal_pp", 0) or 0)
    if heal_pp > 0:
        parts.append(f"+{_fmt_num(heal_pp)} PP")

    if float(stats.get("cure", 0) or 0) > 0:
        parts.append(f"Cures {_cured(rules_def)}")

    haste = float(stats.get("grant_status_hasted", 0) or 0)
    if haste > 0:
        parts.append(f"+40% Speed for {_fmt_num(haste)}t")

    bless = float(stats.get("grant_status_blessed", 0) or 0)
    if bless > 0:
        from udom.rules.stock.core import BLESSED_ARMOR, BLESSED_TO_HIT

        parts.append(
            f"+{_fmt_num(BLESSED_ARMOR)} Arm & +{_fmt_num(BLESSED_TO_HIT)} Hit "
            f"for {_fmt_num(bless)}t"
        )

    lucky = float(stats.get("grant_status_lucky", 0) or 0)
    if lucky > 0:
        parts.append(f"+{LUCKY_BONUS} LUCK for {_fmt_num(lucky)}t")
    if gain := float(stats.get("luck_gain", 0) or 0):
        parts.append(f"+{_fmt_num(gain)} LUCK for good")

    aoe = float(stats.get("aoe_dmg", 0) or 0)
    if aoe > 0:
        parts.append(f"{_fmt_num(aoe)} AoE Fire")

    rev = float(stats.get("reveal_radius", 0) or 0)
    if rev > 0:
        parts.append(f"Reveal r{_fmt_num(rev)}")

    if food_value(item_or_tpl) > 0:
        parts.append(f"+{_fmt_num(food_value(item_or_tpl))} Food")
    if drink_value(item_or_tpl) > 0:
        parts.append(f"+{_fmt_num(drink_value(item_or_tpl))} Water")

    money = _money_label(rules_def)
    gold_amt = float(stats.get("gold_amount", 0) or 0)
    if gold_amt > 0:
        parts.append(f"+{_fmt_num(gold_amt)} {money}")

    for key in sorted(stats):
        if key in _HANDLED_KEYS or key in skill_bonus_keys:
            continue
        raw_v = stats[key]
        if isinstance(raw_v, (int, float)) and not isinstance(raw_v, bool) and raw_v != 0:
            parts.append(f"{key} {float(raw_v):+g}")

    val = float(stats.get("value", 0) or 0)
    if val > 0 and (include_value or not parts):
        parts.append(f"{_fmt_num(val)} {money}")

    return ", ".join(parts)


def format_item_label(
    item_or_tpl: Any,
    *,
    rules_def: Mapping[str, Any] | None = None,
    include_slot: bool = False,
    include_value: bool = False,
) -> str:
    """Return ``'<name> (<stats>)'`` when the item has stats, otherwise ``'<name>'``."""
    name = (
        str(item_or_tpl.get("name", ""))
        if isinstance(item_or_tpl, Mapping)
        else str(getattr(item_or_tpl, "name", ""))
    )
    stats_txt = format_item_stats(
        item_or_tpl,
        rules_def=rules_def,
        include_slot=include_slot,
        include_value=include_value,
    )
    return f"{name} ({stats_txt})" if stats_txt else name


def item_stats_by_name(
    state: GameState, rules_def: Mapping[str, Any] | None = None
) -> dict[str, str]:
    """Return ``{lowercase_item_name: stats_text}`` from templates and active items."""
    out: dict[str, str] = {}
    if rules_def:
        for tpl in rules_def.get("item_templates", ()):
            if not isinstance(tpl, Mapping):
                continue
            name = str(tpl.get("name", "")).strip()
            if not name:
                continue
            txt = format_item_stats(tpl, rules_def=rules_def)
            if txt:
                out[name.lower()] = txt
    # Live entities (inventory + current level) override template defaults if modified.
    player = state.entities.get(state.player_id)
    live_items: list[Any] = list(state.entities.items_on(state.current_level_id))
    if player is not None:
        for iid in player.inventory:
            ent = state.entities.get(iid)
            if ent is not None:
                live_items.append(ent)
    for ent in live_items:
        name = str(ent.name).strip()
        if not name:
            continue
        txt = format_item_stats(ent, rules_def=rules_def)
        if txt:
            out[name.lower()] = txt
    return out


def annotate_item_mentions(
    text: str,
    state: GameState,
    rules_def: Mapping[str, Any] | None = None,
) -> str:
    """Append ``(<stats>)`` to the first bare mention of each known item in ``text``."""
    if not text:
        return text
    stats_map = item_stats_by_name(state, rules_def)
    if not stats_map:
        return text
    # Longest names first so "Iron Shield" beats any shorter substring.
    names = sorted(stats_map.keys(), key=len, reverse=True)
    pattern = re.compile(
        r"(?<!\w)(" + "|".join(re.escape(n) for n in names) + r")(?!\w)",
        re.IGNORECASE,
    )
    annotated: set[str] = set()

    def _repl(match: re.Match[str]) -> str:
        word = match.group(1)
        low = word.lower()
        if low in annotated:
            return word
        # Never double-annotate when stats or metadata already follow in parentheses.
        after = text[match.end() : match.end() + 2]
        if after.startswith(" (") or after.startswith("("):
            annotated.add(low)
            return word
        annotated.add(low)
        return f"{word} ({stats_map[low]})"

    return pattern.sub(_repl, text)


def _effective_attr(snap: Any, attr_id: str) -> float:
    base = float(snap.stat(attr_id, 10.0))
    bkey = f"{attr_id}_bonus"
    bonus = 0.0
    for item in (getattr(snap, "equipment", None) or {}).values():
        if isinstance(item, Mapping):
            st = item.get("stats", {})
            if isinstance(st, Mapping):
                bonus += float(st.get(bkey, 0.0) or 0.0)
    return base + bonus


def format_equip_stat_changes(
    before_snap: Any,
    after_snap: Any,
    rules: Any = None,
) -> str:
    """Format before->after hero stat recalculations when equipment changes."""
    if rules is not None:
        b_drv = rules.derive(before_snap)
        a_drv = rules.derive(after_snap)
    else:
        from udom.rules.stock.core import derive as stock_derive

        b_drv = stock_derive(before_snap)
        a_drv = stock_derive(after_snap)

    changes: list[str] = []
    for attr_id, label in (
        ("str", "STR"),
        ("dex", "DEX"),
        ("con", "CON"),
        ("int", "INT"),
        ("wil", "WIL"),
        ("cha", "CHA"),
        ("luck", "LUCK"),
    ):
        bv = _effective_attr(before_snap, attr_id)
        av = _effective_attr(after_snap, attr_id)
        if round(bv, 2) != round(av, 2):
            changes.append(f"{label}: {_fmt_num(bv)}->{_fmt_num(av)}")

    b_min = int(round(float(b_drv.get("dmg_min", 0))))
    b_max = int(round(float(b_drv.get("dmg_max", 0))))
    a_min = int(round(float(a_drv.get("dmg_min", 0))))
    a_max = int(round(float(a_drv.get("dmg_max", 0))))
    if (b_min, b_max) != (a_min, a_max):
        changes.append(f"Dmg: {b_min}-{b_max}->{a_min}-{a_max}")

    for key, label in (
        ("to_hit", "Hit"),
        ("defense", "Def"),
        ("armor", "Arm"),
        ("spell_power", "Spl"),
        ("speed", "Spd"),
    ):
        bv = round(float(b_drv.get(key, 0)), 2)
        av = round(float(a_drv.get(key, 0)), 2)
        if bv != av:
            changes.append(f"{label}: {_fmt_num(bv)}->{_fmt_num(av)}")

    if changes:
        return ", ".join(changes)

    a_hit = _fmt_num(round(float(a_drv.get("to_hit", 0)), 2))
    a_def = _fmt_num(round(float(a_drv.get("defense", 0)), 2))
    a_arm = _fmt_num(round(float(a_drv.get("armor", 0)), 2))
    return (
        f"Stats unchanged (Dmg: {a_min}-{a_max}, Hit: {a_hit}, "
        f"Def: {a_def}, Arm: {a_arm})"
    )


def _alike(a: Entity, b: Entity) -> bool:
    """Tell whether two items differ in nothing but their id."""
    return all(
        getattr(a, f) == getattr(b, f)
        for f in ("name", "glyph", "color", "template_id", "tags", "stats", "statuses", "state")
    )


def pile_up(items: Iterable[Entity]) -> list[list[Entity]]:
    """Group identical items, in the order in which the first of each comes."""
    piles: list[list[Entity]] = []
    for item in items:
        pile = next((p for p in piles if _alike(p[0], item)), None)
        if pile is None:
            piles.append([item])
        else:
            pile.append(item)
    return piles


def pack_piles(owner: Entity, store: EntityStore) -> tuple[list[list[Entity]], list[list[Entity]]]:
    """Return what ``owner`` wears, one item per pile, and the piles of everything else."""
    items = [item for iid in owner.inventory if (item := store.get(iid)) is not None]
    slots = {iid: slot for slot, iid in owner.equipment.items()}
    order = list(SLOT_LABELS)
    worn = sorted(
        (item for item in items if item.id in slots),
        key=lambda i: order.index(slots[i.id]) if slots[i.id] in order else len(order),
    )
    return [[item] for item in worn], pile_up(i for i in items if i.id not in slots)
