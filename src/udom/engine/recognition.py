"""Unknown things: what the hero finds has a plain name until they recognize or try it.

An unknown item keeps its true template, tags and stats, so all rules work on it as ever. Only
its name and color are changed, and the true ones wait in ``item.state["unknown"]``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from udom.engine import feats
from udom.engine.items import place_for
from udom.engine.luck import hero_roll
from udom.engine.rng import Rng, derive_seed
from udom.engine.skills import (
    BOOK_RANK,
    SCROLL_RANK,
    gear_attr_bonuses,
    skill_bonus_key,
    skill_ranks,
)
from udom.rules.gifts import gift

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

NOT_RECOGNIZED = "not recognized"
BASE_CHANCE, PER_RANK, PER_INT = 25, 8, 3
_MIN_CHANCE, _MAX_CHANCE = 5, 95

_COLORS = (
    ("Red", "red"),
    ("Green", "green"),
    ("Yellow", "yellow"),
    ("Blue", "blue"),
    ("Purple", "magenta"),
    ("Teal", "cyan"),
    ("White", "white"),
    ("Grey", "grey"),
)
_MARKS = ("", "Striped ", "Spotted ", "Marked ", "Stained ", "Scratched ")
_GUN_ERAS = frozenset({"blackpowder", "modern", "scifi"})
_NOUNS = {"potion": "Potion", "ring": "Ring", "amulet": "Amulet", "book": "Book"}
_MODERN_NOUNS = {**_NOUNS, "potion": "Vial"}
# Ordinary gear shows what it is. This weapon has a power that doesn't show.
_ODD_WEAPONS = frozenset({"ember_blade"})
# A themed world may call a scroll's slot a grenade or a device, which nobody has to read.
_TEXT = re.compile(
    r"\b(?:scrolls?|books?|tomes?|maps?|charts?|blueprints?|manuals?|letters?|parchments?|"
    r"holotapes?|notes?|pages?|papers?|codex|grimoires?|scriptures?|psalms?|writs?|runes?|"
    r"texts?|plans?|journals?|diar(?:y|ies)|guides?|schematics?|folios?|tablets?|verses?)\b"
)


def is_unknown(item: Any) -> bool:
    """Tell whether the hero has yet to recognize an item."""
    return bool(getattr(item, "state", None) and item.state.get("unknown"))


def true_name(item: Entity) -> str:
    """Return an item's own name, even if the hero doesn't know it."""
    return str(item.state["unknown"]["name"]) if is_unknown(item) else item.name


def _category(item: Entity, rules_def: dict[str, Any]) -> str:
    if "book" in item.tags:
        return "book"
    templates = rules_def.get("item_templates", ())
    return next(
        (str(t.get("category", "")) for t in templates if t["id"] == item.template_id), ""
    )


def reading_rank(item: Entity, rules_def: dict[str, Any]) -> int:
    """Return the rank of Reading that using an item asks for, 0 for what isn't a text."""
    category = _category(item, rules_def)
    if category == "book":
        return int(item.state.get("reading", BOOK_RANK))
    if category == "scroll" and _TEXT.search(true_name(item).lower()):
        return SCROLL_RANK
    return 0


def reading_aid(state: GameState, needed: int, rules_def: dict[str, Any]) -> str:
    """Name gear in the pack that would let the hero read a text of rank ``needed``, if any.

    Unknown things are left out, because that would tell what they are.
    """
    hero, key = state.player(), skill_bonus_key("reading")
    rank = skill_ranks(hero.state, equipment=hero.equipment, store=state.entities)["reading"]
    fits: list[tuple[int, str]] = []
    for item in (state.entities.get(i) for i in hero.inventory):
        if item is None or is_unknown(item) or not item.stats.get(key):
            continue
        slot = place_for(item, hero.equipment, rules_def)
        worn = state.entities.get(hero.equipment.get(slot, -1)) if slot else item
        bonus = int(item.stats[key])
        lost = int(worn.stats.get(key, 0)) if worn is not None else 0
        if slot and worn is not item and rank + bonus - lost >= needed:
            fits.append((bonus, item.name))
    if not fits:
        return ""
    bonus, name = max(fits)
    return f"Equip your {name} to read it: it gives +{bonus} Reading."


def _noun(item: Entity, rules_def: dict[str, Any]) -> str:
    category = _category(item, rules_def)
    modern = str(rules_def.get("tech_era") or "").lower() in _GUN_ERAS
    if category == "scroll":
        if not reading_rank(item, rules_def):
            return "Device"
        return "Papers" if modern else "Scroll"
    if item.template_id in _ODD_WEAPONS:
        return "Weapon"
    return (_MODERN_NOUNS if modern else _NOUNS).get(category, "")


def _look_of(state: GameState, tid: str, noun: str) -> tuple[str, str]:
    """Return the words for a kind of unknown thing and its color, the same for all of a run."""
    looks = state.player().state.setdefault("unknown_looks", {})
    if tid not in looks:
        order = list(_COLORS)
        Rng(derive_seed(state.seed, f"looks:{noun}")).shuffle(order)
        taken = set(looks.values())
        looks[tid] = next(
            (
                look
                for mark in _MARKS
                for color, _ in order
                if (look := f"{mark}{color} {noun}") not in taken
            ),
            f"Odd {noun}",
        )
    look = str(looks[tid])
    return look, next((c for word, c in _COLORS if f"{word} " in look), "white")


def disguise(state: GameState, item: Entity, rules_def: dict[str, Any]) -> None:
    """Give a found item a plain name, if it is of a kind that the hero has yet to learn."""
    player = state.entities.get(state.player_id)
    tid = item.template_id
    if player is None or not tid or is_unknown(item) or tid in player.state.get("known_items", ()):
        return
    if item.state.get("unique") and "book" not in item.tags:
        return
    noun = _noun(item, rules_def)
    if not noun:
        return
    look, color = _look_of(state, tid, noun)
    item.state["unknown"] = {"name": item.name, "color": item.color, "tried": 0}
    item.name, item.color = f"Unknown {look}", color


def disguise_floor(state: GameState, level_id: str, rules_def: dict[str, Any]) -> None:
    """Disguise what lies around on a new level."""
    for item in state.entities.items_on(level_id):
        disguise(state, item, rules_def)


def learn_kinds(state: GameState, template_ids: Iterable[str | None]) -> None:
    """Remember kinds of things, and give everything of these kinds its true name back."""
    known = state.player().state.setdefault("known_items", [])
    new = {t for t in template_ids if t and t not in known}
    known += sorted(new)
    if not new:
        return
    for item in state.entities.all():
        if item.template_id in new and is_unknown(item):
            true = item.state.pop("unknown")
            item.name, item.color = str(true["name"]), str(true["color"])


def recognize(state: GameState, item: Entity) -> bool:
    """Let the hero know what an item is. Returns whether that was news."""
    if item.template_id is None:
        return False
    news = is_unknown(item)
    learn_kinds(state, [item.template_id])
    return news


def chance(state: GameState) -> int:
    """Return the hero's percentage to recognize a thing."""
    player = state.player()
    ranks = skill_ranks(player.state, equipment=player.equipment, store=state.entities)
    gear = gear_attr_bonuses(player.equipment, state.entities)
    wits = float(player.stats.get("int", 10)) + gear["int"] - 10
    raw = BASE_CHANCE + PER_RANK * ranks["appraisal"] + PER_INT * wits
    return max(_MIN_CHANCE, min(_MAX_CHANCE, int(raw) + gift(state, "insight")))


def study(state: GameState, item: Entity, rules_def: dict[str, Any]) -> bool:
    """Try to recognize an unknown thing. Trying again helps only with a better chance."""
    if not is_unknown(item):
        return False
    player = state.player()
    pack = [e for i in player.inventory if (e := state.entities.get(i)) is not None]
    alike = [e for e in (*pack, item) if e.template_id == item.template_id and is_unknown(e)]
    percent = chance(state)
    if percent <= int(item.state["unknown"]["tried"]):
        return False
    ranks = skill_ranks(player.state, equipment=player.equipment, store=state.entities)
    if reading_rank(item, rules_def) and not ranks["reading"]:
        return False
    for e in alike:
        e.state["unknown"]["tried"] = percent
    dice = Rng(state.rng.stream("recognize").next_u64())
    roll = dice.randint(1, 100)
    bent = hero_roll(state, dice, "know", roll, wins=lambda r: r <= percent, low_is_good=True)
    roll = bent.value
    look, known = item.name, roll <= percent
    state.add_message(
        f"Recognize roll ({look}): d100 {roll}{'<=' if known else '>'}{percent}%{bent.note} "
        f"({BASE_CHANCE}% +{PER_RANK}%/rank of Appraisal, INT) -> "
        f"{'recognized' if known else 'no idea'}",
        "math",
    )
    if known:
        from udom.engine.items import format_item_label

        recognize(state, item)
        state.add_message(
            f"You recognize the {look}: {format_item_label(item, rules_def=rules_def)}.",
            "important",
        )
        feats.appraise(state, item, rules_def, recognized=True)
    return known


def study_pack(state: GameState, rules_def: dict[str, Any]) -> None:
    """Look at everything unknown in the pack again, once for each kind."""
    seen: set[str | None] = set()
    for iid in list(state.player().inventory):
        item = state.entities.get(iid)
        if item is not None and is_unknown(item) and item.template_id not in seen:
            seen.add(item.template_id)
            study(state, item, rules_def)


def seen_as(item: Entity) -> tuple[str, set[str]]:
    """Return the template id and tags that the hero, and so the Game Master, may know."""
    if not is_unknown(item):
        return item.template_id or "", set(item.tags)
    noun = item.name.rsplit(" ", 1)[-1].lower()
    kind = {"vial": "potion", "papers": "scroll", "device": "scroll"}.get(noun, noun)
    return "", {"unknown", kind, *(item.tags & {"consumable", "weapon", "jewelry", "book"})}
