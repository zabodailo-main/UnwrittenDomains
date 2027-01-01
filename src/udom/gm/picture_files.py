"""Pictures as files: ``<folder>/<name>-<color>-<traits>_<number>.webp``.

Folders and names use plain words, so people and programs can find a picture without opening it.
What the name cannot hold is stored inside the file, so a file keeps its meaning when it is
copied to another machine.
"""

from __future__ import annotations

import itertools
import os
import re
import threading
from pathlib import Path
from typing import Any

from udom.ai.language import latin
from udom.ui.art import art_from_file, art_id, art_to_file, dominant_colors

# Numbers 0 to 9. A subject with this many pictures is not drawn again.
MAX_PER_NAME = 10
# Scenes of one moment. They are never used again, so they are neither matched nor shared.
MOMENTS = "moments"
SCENES = "loading-scenes"

# Held while names are chosen or changed, because a sync runs beside the game.
NAMES_LOCK = threading.Lock()

_LIVING = {
    "goblins": "goblin hobgoblin",
    "orcs": "orc",
    "elves": "elf drow",
    "dwarves": "dwarf",
    "halflings": "halfling hobbit gnome",
    "kobolds": "kobold",
    "trolls": "troll",
    "ogres": "ogre",
    "giants": "giant colossus titan cyclops",
    "dragons": "dragon drake wyrm wyvern",
    "rats": "rat mouse",
    "dogs": "dog hound jackal hyena",
    "wolves": "wolf warg",
    "cats": "cat lion tiger panther lynx",
    "bears": "bear",
    "horses": "horse pony mare stallion",
    "monkeys": "monkey marmoset ape baboon",
    "goats": "goat ram sheep",
    "boars": "boar hog pig",
    "birds": "bird crow raven owl hawk eagle vulture",
    "bats": "bat",
    "snakes": "snake serpent viper cobra",
    "lizards": "lizard crocodile gecko",
    "frogs": "frog toad",
    "fish": "fish shark eel",
    "slimes": "slime ooze jelly",
}
_OTHER_CREATURES = {
    "insect": {
        "beetles": "beetle scarab",
        "spiders": "spider tarantula",
        "wasps": "wasp hornet bee",
        "scorpions": "scorpion",
        "ants": "ant termite",
    },
    "undead": {
        "skeletons": "skeleton skull",
        "zombies": "zombie ghoul",
        "ghosts": "ghost wraith wight shade specter spectre phantom",
        "vampires": "vampire",
        "liches": "lich",
    },
    "spirit": {
        "demons": "demon devil imp fiend",
        "ghosts": "ghost wraith shade specter spectre phantom",
        "wisps": "wisp",
        "elementals": "elemental",
    },
    "machine": {"golems": "golem", "turrets": "turret", "robots": "robot android drone"},
    "plant": {"mushrooms": "mushroom fungus spore", "flowers": "flower lotus bloom"},
}
_ITEMS = {
    "swords": "sword blade scimitar sabre saber rapier katana longsword shortsword cutlass machete",
    "knives": "knife dagger dirk stiletto",
    "axes": "axe hatchet cleaver",
    "hammers": "hammer mace maul gavel club mallet cudgel",
    "spears": "spear pike lance halberd glaive trident javelin harpoon",
    "sickles": "sickle scythe",
    "flails": "flail whip",
    "staves": "staff stave wand rod baton crozier",
    "crossbows": "crossbow arbalest",
    "bows": "bow longbow shortbow",
    "slings": "sling",
    "guns": "gun rifle pistol revolver musket shotgun blaster carbine cannon scattergun popgun "
    "launcher",
    "arrows": "arrow bolt quiver",
    "darts": "dart",
    "bullets": "bullet cartridge shell slug cell canister glande stone",
    "shields": "shield buckler",
    "helmets": "helmet helm cap casque hat hood crown mask",
    "boots": "boot shoe slipper sandal",
    "gloves": "glove gauntlet",
    "belts": "belt buckle",
    "robes": "robe coat cloak cape frock",
    "armor": "armor armour mail hauberk plate jerkin tunic vest cuirass",
    "rings": "ring",
    "bracelets": "bracelet cuff bangle",
    "brooches": "brooch",
    "amulets": "amulet locket pendant medallion necklace talisman",
    "potions": "potion elixir tonic tincture draught cordial phial vial flask bottle",
    "scrolls": "scroll parchment",
    "maps": "map chart",
    "books": "book tome grimoire",
    "coins": "coin",
    "gems": "gem jewel crystal diamond ruby emerald",
    "bags": "bag pouch sack purse",
    "chests": "chest",
    "keys": "key",
    "torches": "torch lantern lamp candle",
}
_PLACES = {
    "towns": "town city village",
    "castles": "castle fortress stronghold",
    "houses": "house hall mansion kiosk",
    "vaults": "vault",
    "towers": "tower belfry watchtower lighthouse",
    "dungeons": "dungeon crypt tomb",
    "caves": "cave cavern grotto",
    "forests": "forest wood grove",
    "mountains": "mountain peak canyon",
    "bridges": "bridge span",
    "taverns": "tavern inn teahouse",
    "shops": "shop market booth stall apothecary",
    "temples": "temple shrine altar chapel",
    "ruins": "ruin",
    "waters": "water spring fountain river lake pond waterfall",
    "vehicles": "gondola rickshaw barge skiff ship boat cart wagon carriage balloon",
}
_PEOPLE = {
    "knights": "knight paladin",
    "wizards": "wizard mage sorcerer witch warlock savant scholar",
    "priests": "priest monk cleric acolyte cantor",
    "thieves": "thief bandit pickpocket rogue robber",
    "guards": "guard sentry bailiff enforcer",
    "soldiers": "soldier warrior fighter archer spearman swordsman duelist",
    "merchants": "merchant trader vendor auctioneer peddler innkeeper",
    "smiths": "smith blacksmith",
}


def _by_word(*tables: dict[str, str]) -> dict[str, str]:
    return {
        word: folder
        for table in tables
        for folder, words in table.items()
        for word in (folder, *words.split())
    }


_LIVING_WORDS = _by_word(_LIVING)
_CREATURE_WORDS = {kind: _by_word(table) for kind, table in _OTHER_CREATURES.items()}
_ITEM_WORDS = _by_word(_ITEMS)
_BODY_ARMOR_WORDS = {w: f for w, f in _ITEM_WORDS.items() if f not in ("chests", "bullets")}
_PLACE_WORDS = _by_word(_PLACES)
_PEOPLE_WORDS = _by_word(_PEOPLE)
_ANY_WORDS = {
    **_PLACE_WORDS,
    **{w: f for words in _CREATURE_WORDS.values() for w, f in words.items()},
    **_ITEM_WORDS,
    **_LIVING_WORDS,
}
_FIGURES = (
    "goblins orcs elves dwarves halflings kobolds trolls ogres giants people humanoids gods"
).split()
_BEASTS = [*_LIVING, *(f for table in _OTHER_CREATURES.values() for f in table), "beasts"]
_SORTS = {
    **dict.fromkeys(_BEASTS, "beast"),
    **dict.fromkeys((*_FIGURES, *_PEOPLE), "figure"),
    **dict.fromkeys((*_ITEMS, "ammunition", "food", "jewelry", "treasure", "weapons"), "item"),
    **dict.fromkeys((*_PLACES, "places"), "place"),
}
_TYPE_FOLDERS = {
    "person": "people",
    "undead": "undead",
    "ranged weapon": "bows",
    "ammunition": "ammunition",
    "body armor": "armor",
    "headgear": "helmets",
    "footwear": "boots",
    "food": "food",
    "drink": "potions",
    "treasure": "treasure",
    "jewelry": "jewelry",
}
_COLORS = frozenset("red green blue yellow brown white grey cyan magenta".split())
_FILLER = _COLORS | frozenset(
    "a an and are as at by for from in into inside its of off on onto over that the their this "
    "through to under up when with".split()
)
# What follows one of these is only a detail: "a vessel carrying chests" is no chest.
_DETAIL = re.compile(
    r" (?:with|carrying|holding|bearing|clutching|hoisting|lugging|dragging|trailing|swinging|"
    r"aiming|wearing|draped|mounted|strapped|beneath|beside|behind|above|below|in|on|over) "
)
_TRAITS = 3
_NO_TYPE = "unknown"
_BROAD_TYPES = ("", None, "weapon", "ranged weapon", "ammunition")
_NAME_CHARS = 48


def subject_key(subject: str) -> str:
    """Return the gallery key: the name before any ``:``, without case or article."""
    name = " ".join(subject.split(":", 1)[0].lower().split())
    return re.sub(r"^(a|an|the) ", "", name)


def words_of(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", re.sub(r"['’]s?\b", "", text.lower())) if len(w) > 2]


def main_words(desc: str) -> list[str]:
    """Return the words of a description that say what is shown, without the details."""
    return words_of(_DETAIL.split(desc.lower())[0])


def _lookup(table: dict[str, str], word: str) -> str:
    for form in (word, word.removesuffix("s"), word.removesuffix("es")):
        if form in table:
            return table[form]
    return ""


def folder_of_word(word: str) -> str:
    """Return the folder that a single word stands for, or an empty string."""
    return _lookup(_ANY_WORDS, word) or _lookup(_PEOPLE_WORDS, word)


def sort_of(folder: str) -> str:
    """Return ``figure``, ``beast``, ``item``, ``place``, or an empty string if it is not known."""
    return _SORTS.get(folder, "")


def folder_for(about: dict[str, Any]) -> str:
    """Choose the folder from the name, then the description, then the type."""
    key, kind = str(about.get("key", "")), str(about.get("type", ""))
    if ", turn " in key:
        return MOMENTS
    if key.startswith("grave:"):
        return "graves"
    if kind == "god":
        return "gods"
    group = about.get("group")
    people, living = _PEOPLE_WORDS, _LIVING_WORDS
    if kind == "body armor":
        # It often has chest plates or a shell.
        table, people, living = _BODY_ARMOR_WORDS, {}, {}
    elif group == "item":
        table, people, living = _ITEM_WORDS, {}, {}
    elif kind in _CREATURE_WORDS:
        # A clockwork hound is a machine, so its name does not make it a dog.
        table, people, living = _CREATURE_WORDS[kind], {}, {}
    elif group == "creature" or kind == "person":
        table = _LIVING_WORDS
    else:
        table = _ANY_WORDS
    # In "sword of the goblin king" and "elf with a bow" the first part says what it is.
    name = re.split(r" (?:of|with|in|on) ", str(about.get("name", "")).lower())[0]
    last_first = words_of(name)[::-1]
    # Adjectives like "scaled" cannot be told from nouns, so a description is the weaker hint.
    described = main_words(str(about.get("desc", "")))
    # "Silent Spearman: a dark elf" is an elf first and a soldier second.
    for words, candidates in (
        (last_first, table),
        (described, living),
        (last_first, people),
        (described, table),
        (described, people),
    ):
        for word in words:
            folder = _lookup(candidates, word)
            if folder:
                return folder
    if kind in _TYPE_FOLDERS:
        return _TYPE_FOLDERS[kind]
    if kind:
        return re.sub(r"[^a-z]+", "-", kind.lower()).strip("-") + "s"
    return "other"


def item_kind(about: dict[str, Any], *, by_name: bool = False) -> str:
    """Return what sort of thing an item is, like ``slings``, or an empty string if unknown.

    With ``by_name`` only the name counts, because a description may mention other things.
    """
    if by_name:
        about = {**about, "desc": ""}
    folder = folder_for({**about, "group": "item"})
    named = folder_for({**about, "group": "item", "type": _NO_TYPE})
    if named != f"{_NO_TYPE}s":
        return folder
    # "Weapon" or "ammunition" alone does not say what the thing looks like.
    return "" if by_name or about.get("type") in _BROAD_TYPES else folder


def _base_name(about: dict[str, Any], colors: list[str]) -> str:
    name = str(about.get("name", "")).lower().replace("'", "")
    taken = set(words_of(name))
    traits = [
        w
        for w in dict.fromkeys(words_of(str(about.get("desc", ""))))
        if w not in taken and w not in _FILLER
    ]
    slug = re.sub(r"[^a-z0-9]+", "_", latin(name))[:_NAME_CHARS].strip("_") or "picture"
    color = [c for c in colors[:1] if c not in taken]
    return "-".join([slug, *color, *traits[:_TRAITS]])


def free_path(folder: Path, base: str) -> Path:
    """Return a path with the lowest number that the name in ``base`` does not use yet."""
    slug = base.split("-", 1)[0]
    pattern = re.compile(rf"{re.escape(slug)}(?:-[a-z0-9-]*)?_(\d+)\.webp")
    names = [p.name for p in folder.glob(f"{slug}*.webp")]
    used = {int(m[1]) for m in map(pattern.fullmatch, names) if m}
    number = next(n for n in itertools.count() if n not in used)
    return folder / f"{base}_{number}.webp"


def renumbered(path: Path) -> Path:
    """Return a free path for a picture whose own path is taken."""
    return free_path(path.parent, re.sub(r"_\d+$", "", path.stem))


def write_picture(
    root: Path, thumb: dict[str, Any], about: dict[str, Any]
) -> tuple[Path, dict[str, Any]] | None:
    """Save a picture under a new name. Returns ``None`` if that failed."""
    colors = dominant_colors(thumb)
    about = {**about, "colors": colors, "id": art_id(thumb)}
    folder = root / folder_for(about)
    tmp = folder / f".{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        data = art_to_file(thumb, about)
        folder.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        with NAMES_LOCK:
            path = free_path(folder, _base_name(about, colors))
            os.replace(tmp, path)
    except (ImportError, OSError, ValueError):
        tmp.unlink(missing_ok=True)
        return None
    return path, about


def read_picture(path: Path) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Return a picture and its description, or ``None`` if the file is not usable.

    A file that somebody added by hand is described by its name.
    """
    try:
        found = art_from_file(path.read_bytes())
    except (ImportError, OSError, ValueError):
        return None
    thumb, about = found
    if not isinstance(about.get("name"), str):
        name = re.sub(r"_\d+$", "", path.stem).split("-", 1)[0]
        about = {"name": name.replace("_", " "), "colors": dominant_colors(thumb)}
    about.setdefault("key", subject_key(about["name"]))
    about["id"] = art_id(thumb)
    return thumb, about
