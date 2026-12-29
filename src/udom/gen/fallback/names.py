"""Deterministic procedural name generator for regions, towns, dungeons, and NPCs."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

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


def _chunk_index(cx: int, cy: int) -> int:
    """Number overworld chunks ring by ring outward from ``(0, 0)``, which is 0."""
    r = max(abs(cx), abs(cy))
    if r == 0:
        return 0
    ring = [
        (x, y)
        for y in range(-r, r + 1)
        for x in range(-r, r + 1)
        if max(abs(x), abs(y)) == r
    ]
    return (2 * r - 1) ** 2 + ring.index((cx, cy))


def themed_place(
    rules_def: dict[str, Any], kind: str, cx: int, cy: int, taken: Collection[str] = ()
) -> str | None:
    """Name the ``kind`` ("towns", "dungeons" or "regions") of a chunk, if the world is themed.

    Nearby chunks never share a name, and names in ``taken`` are skipped.
    A number is added once all names are used.
    """
    names = rules_def.get("places", {}).get(kind)
    if not names:
        return None
    index = _chunk_index(cx, cy)
    if taken:
        index %= len(names)  # The first free name, before any with a number.
    while True:
        lap, idx = divmod(index, len(names))
        name = f"{names[idx]} {lap + 1}" if lap else str(names[idx])
        if name not in taken:
            return name
        index += 1


def npc_name(rng: Rng, role: str | None = None, first_names: list[str] | None = None) -> str:
    first = rng.choice(first_names or _NPC_FIRST)
    if role:
        return f"{first} the {role}"
    return f"{first} {rng.choice(_NPC_TITLE)}"
