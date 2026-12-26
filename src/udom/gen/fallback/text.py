"""Template fallback flavor text, level feelings, and death epitaphs."""

from __future__ import annotations

from typing import Any

from udom.engine.rng import Rng

_DUNGEON_FEELINGS = (
    "Cold air drifts upward, carrying the scent of old iron.",
    "The stones here remember footsteps older than your name.",
    "A faint tremor runs through the floor beneath you.",
    "Damp silence presses close against your lantern light.",
    "You feel watched from somewhere beyond the dark.",
)

_TOWN_FEELINGS = (
    "Woodsmoke and murmured prayers drift along narrow eaves.",
    "Lanterns sway gently above worn cobbles.",
    "For a brief moment, the wild feels far away.",
)

_OVERWORLD_FEELINGS = (
    "An unwritten horizon stretches beyond the ridge.",
    "Pale wind moves over ash and sparse grass.",
    "No cartographer has ever drawn the roads ahead.",
)


def level_feeling(kind: str, rng: Rng, rules_def: dict[str, Any]) -> str:
    places = rules_def.get("places", {})
    if kind == "town":
        return rng.choice(places.get("town_feelings") or _TOWN_FEELINGS)
    if kind == "overworld_chunk":
        return rng.choice(places.get("wild_feelings") or _OVERWORLD_FEELINGS)
    return rng.choice(places.get("dungeon_feelings") or _DUNGEON_FEELINGS)
