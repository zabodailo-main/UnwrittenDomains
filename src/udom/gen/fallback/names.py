"""Deterministic procedural name generator for regions, towns, dungeons, and NPCs."""

from __future__ import annotations

from udom.engine.rng import Rng

_ADJ = (
    "Ashen",
    "Drowned",
    "Pale",
    "Shattered",
    "Hollow",
    "Sunken",
    "Iron",
    "Cinder",
    "Bleak",
    "Silent",
    "Rusted",
    "Forgotten",
    "Ochre",
    "Gloom",
    "Salt",
    "Thorn",
)

_DUNGEON_NOUN = (
    "Crypt",
    "Vault",
    "Warren",
    "Catacomb",
    "Sanctum",
    "Ossuary",
    "Maw",
    "Cistern",
    "Delve",
    "Spire",
    "Depths",
    "Pit",
)

_TOWN_PREFIX = (
    "Ash",
    "Cinder",
    "Mire",
    "Oakhaven",
    "Stone",
    "Salt",
    "Grey",
    "Bracken",
    "Fen",
    "Cairn",
    "Alder",
    "Crow",
)

_TOWN_SUFFIX = (
    "wick",
    "hold",
    "ford",
    "haven",
    "rest",
    "mere",
    "gate",
    "watch",
    "vale",
    "mill",
)

_REGION_NOUN = (
    "March",
    "Reach",
    "Barrens",
    "Wilds",
    "Hollows",
    "Wastes",
    "Steppe",
    "Mire",
    "Uplands",
    "Drift",
)

_NPC_FIRST = (
    "Mara",
    "Torin",
    "Vael",
    "Sera",
    "Alden",
    "Brin",
    "Orin",
    "Dara",
    "Kael",
    "Lina",
    "Hald",
    "Nera",
)

_NPC_TITLE = (
    "the Quiet",
    "of the Ash",
    "the Lame",
    "Lantern-Keeper",
    "Salt-Tongue",
    "the Elder",
    "Wound-Binder",
    "Coin-Counter",
)


def dungeon_name(rng: Rng) -> str:
    return f"The {rng.choice(_ADJ)} {rng.choice(_DUNGEON_NOUN)}"


def town_name(rng: Rng) -> str:
    pre = rng.choice(_TOWN_PREFIX)
    if pre == "Oakhaven":
        return pre
    return f"{pre}{rng.choice(_TOWN_SUFFIX)}"


def region_name(rng: Rng) -> str:
    return f"{rng.choice(_ADJ)} {rng.choice(_REGION_NOUN)}"


def npc_name(rng: Rng, role: str | None = None) -> str:
    first = rng.choice(_NPC_FIRST)
    if role:
        return f"{first} the {role}"
    return f"{first} {rng.choice(_NPC_TITLE)}"
