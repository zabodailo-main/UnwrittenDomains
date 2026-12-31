"""What a thing is made of, judged by its name and tags, and how that sounds.

``materials.json`` has the recipe of every material and the words that point to it: ``words``
name the material itself, ``kinds`` name things usually made of it. The shared library
(``shelf.py``) can add materials.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from functools import cache
from typing import Any

from udom.sound import shelf
from udom.sound.library import builtin
from udom.sound.struck import clean_struck

# "Steel-Toe Boots" are no steel, and neither is a "Brass-Capped Staff".
_TRIM = frozenset(
    "toe lined soled capped tipped studded bound wrapped lensed heeled trimmed inlaid".split()
)
# Only word endings that cannot belong to something else, as "ring" does in "spring".
_ENDINGS = (
    "sword", "blade", "bow", "axe", "staff", "wood", "bone", "helm", "hammer", "glass", "stone",
    "stick", "hide", "skin", "plate", "mail", "cloth", "leather", "scroll", "steel", "iron",
)
_SMALL = frozenset("light jewelry ammo throwable lockpick consumable".split())
_BIG = frozenset("heavy armor shield".split())
_SMALL_THINGS = frozenset("dagger knife dirk stiletto razor needle ring key pin badge".split())


@cache
def _index(_version: int) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, Any]]]:
    """Return the material of each word and of each kind of thing, and the recipes."""
    words: dict[str, str] = {}
    kinds: dict[str, str] = {}
    recipes: dict[str, dict[str, Any]] = {}
    for name, entry in (*shelf.materials().items(), *builtin("materials").items()):
        recipe = clean_struck(entry.get("recipe"))
        if recipe is None or name in recipes:
            continue
        recipes[name] = recipe
        for table, key in ((words, "words"), (kinds, "kinds")):
            found = entry.get(key)
            for word in found if isinstance(found, list) else ():
                table[str(word).lower()] = name
    return words, kinds, recipes


def material_names() -> list[str]:
    """Return every known material."""
    return sorted(_index(shelf.version())[2])


def material_recipe(material: str) -> dict[str, Any]:
    """Return the recipe of one of the ``material_names``."""
    return _index(shelf.version())[2][material]


def _look_up(table: Mapping[str, str], word: str) -> str | None:
    if found := table.get(word) or (table.get(word[:-1]) if word.endswith("s") else None):
        return found
    return next((table[e] for e in _ENDINGS if word.endswith(e) and e in table), None)


def _by_words(text: str) -> str | None:
    """Return the material that a name points to. The last word that says something counts."""
    words, kinds, _ = _index(shelf.version())
    parts = re.findall(r"[a-z]+", text.lower().replace("_", " "))
    made_of = kind = None
    for i, word in enumerate(parts):
        if i + 1 == len(parts) or parts[i + 1] not in _TRIM:
            made_of = _look_up(words, word) or made_of
        kind = _look_up(kinds, word) or kind
    # A blade rings like one in any metal, and also with leather around its grip.
    if kind == "blade" and made_of in (None, "metal", "leather", "cloth"):
        return "blade"
    return made_of or kind


def _of_consumable(name: str, tags: Collection[str]) -> str:
    _, kinds, _ = _index(shelf.version())
    parts = re.findall(r"[a-z]+", name.lower())
    if "book" in tags or "scroll" in tags or "scroll" in parts:
        return "paper"
    if parts[-1:] in (["tin"], ["can"]) or parts[:1] == ["canned"]:
        return "metal"
    if "food" in tags:
        return "food"
    found = next((kinds[w] for w in reversed(parts) if w in kinds), None)
    if found in ("plastic", "paper"):
        return found
    if not {"healing", "mana", "buff", "cure", "drink"}.isdisjoint(tags):
        return "bottle"
    return found or "bottle"


def _by_tags(tags: Collection[str]) -> str:
    if "jewelry" in tags or "shield" in tags or "blunt" in tags or "ammo" in tags:
        return "metal"
    if "focus" in tags or "ranged" in tags:
        return "wood"
    if "weapon" in tags:
        return "blade"
    return "leather" if "armor" in tags and "heavy" not in tags else "metal"


def material_of(name: str, template_id: str = "", tags: Collection[str] = ()) -> tuple[str, float]:
    """Return the material of an item, and its size from 0 to 1."""
    # What comes after "of" is about magic: a "Ring of Stone Skin" is made of metal.
    plain = re.split(r"\bof\b", name, maxsplit=1)[0]
    if "consumable" in tags:
        found = _of_consumable(name, tags)
    else:
        found = _by_words(plain) or _by_words(template_id) or _by_tags(tags)
    size = 0.5
    if "heavy" in tags:
        size = 0.95
    elif not _SMALL.isdisjoint(tags) or not tags:
        size = 0.12
    elif not _SMALL_THINGS.isdisjoint(plain.lower().split()):
        size = 0.2
    elif not _BIG.isdisjoint(tags):
        size = 0.7
    return found, size
