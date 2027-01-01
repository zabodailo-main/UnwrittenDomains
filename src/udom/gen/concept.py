"""What an AI prompt gets to read of a world's concept."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from udom.engine.luck import TRICKS_KEY
from udom.engine.pinnacles import PINNACLE_KEY
from udom.sound.library import MADE_KEY, SCORE_KEY, VOICES_KEY

# Played worlds also keep these here. They say nothing about the world, give away what the
# player hasn't met yet, and can take more than 100,000 characters.
_STORED_KEYS = frozenset(
    {
        VOICES_KEY,
        MADE_KEY,
        SCORE_KEY,
        PINNACLE_KEY,
        TRICKS_KEY,
        "extra_monsters",
        "extra_items",
        "weapon_hands",
        "grown_levels",
        "cursor_glitter",
    }
)


def concept_for_prompt(concept: Mapping[str, Any]) -> dict[str, Any]:
    """Return only the part of ``concept`` that describes the world."""
    return {k: v for k, v in concept.items() if k not in _STORED_KEYS}
