"""Which sound belongs to an event, a creature or a place."""

from __future__ import annotations

import json
import zlib
from collections.abc import Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.rules.api import chebyshev
from udom.sound.synth import Echo, clean_voice

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

VOICES_KEY = "voices"  # Where a world keeps the voices that the AI made for it.
_AROUND = 7  # How far the hero hears the land.
_LAND = {
    "forest": "forest",
    "swamp": "swamp",
    "hills": "mountains",
    "mountain": "mountains",
    "sand": "desert",
    "water": "shore",
    "grass": "field",
}
# A few of these tiles are heard as much as a lot of grass.
_WEIGHT = {"water": 3.0, "mountain": 2.0, "swamp": 2.0, "forest": 1.5}
_CITY_WORDS = ("city", "capital", "metropolis", "citadel", "burg", "grad", "polis")
_GREAT = ("dragon", "wyrm", "behemoth", "titan", "leviathan", "colossus", "drake", "kraken")


@cache
def _data(name: str) -> dict[str, Any]:
    return json.loads((Path(__file__).parent / f"{name}.json").read_text(encoding="utf-8"))


def event_sounds() -> dict[str, dict[str, Any]]:
    """Return the sound of every event."""
    return _data("events")


def place_names() -> list[str]:
    """Return the kinds of places."""
    return list(_data("places"))


def place_sounds(place: str) -> dict[str, dict[str, Any]]:
    """Return the ten sounds of a kind of place."""
    return _data("places")[place]["sounds"]


def place_echo(place: str) -> Echo:
    """Return the echo of a kind of place. Open land has none."""
    gap, back, wet = _data("places")[place]["delay"]
    return gap, back, wet


def place_of(state: GameState) -> str:
    """Return the kind of place the hero stands in."""
    level, hero = state.current_level(), state.player()
    if hero.pos is None:
        return "field"
    near = _tiles_around(level, hero.pos[1], hero.pos[2])
    if any(tid == "altar" and dist <= 3 for tid, dist in near):
        return "shrine"
    if level.kind == "town":
        name = level.name.lower()
        big = any(w in name for w in _CITY_WORDS) or _pick(level.id + name, 3) == 0
        return "city" if big else "town"
    if level.kind != "overworld_chunk":
        caves = sum(tid.startswith("cave_") for tid, _ in near)
        return "cave" if caves * 2 > len(near) else "dungeon"
    score: dict[str, float] = {}
    for tid, dist in near:
        if land := _LAND.get(tid):
            nearness = 1 - dist / (2 * _AROUND)
            score[land] = score.get(land, 0.0) + _WEIGHT.get(tid, 1.0) * nearness
    best = max(score, key=lambda k: score[k], default="field")
    # Grassland is a field in one region and steppe in the next.
    return "steppe" if best == "field" and _pick(level.id, 2) else best


def _tiles_around(level: Level, x: int, y: int) -> list[tuple[str, int]]:
    return [
        (level.tile_at(tx, ty), chebyshev((x, y), (tx, ty)))
        for ty in range(max(0, y - _AROUND), min(level.height, y + _AROUND + 1))
        for tx in range(max(0, x - _AROUND), min(level.width, x + _AROUND + 1))
    ]


def _pick(text: str, count: int) -> int:
    """Return a number below ``count`` that is always the same for a text."""
    return zlib.crc32(text.encode()) % count


def builtin_voice(template_id: str, name: str, tags: Sequence[str]) -> dict[str, Any]:
    """Return a voice of the family that a creature belongs to, always the same one."""
    families = _data("creatures")
    great = any(w in name.lower() for w in _GREAT)
    kind = "great" if great else next((t for t in tags if t in families), "other")
    family = list(families[kind].values())
    base = family[_pick(template_id, len(family))]
    # Relatives sound alike, but not the same.
    bend = 0.85 + _pick(template_id + "/pitch", 31) / 100
    return {**base, "pitch": [hz * bend for hz in base["pitch"]]}


def voice_of(
    state: GameState,
    template_id: str,
    name: str,
    tags: Sequence[str] = (),
) -> dict[str, Any]:
    """Return the voice of a creature: one the AI made for this world, or a built-in one."""
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    made = concept.get(VOICES_KEY)
    own = clean_voice(made.get(template_id)) if isinstance(made, Mapping) else None
    return own or builtin_voice(template_id, name, tags)
