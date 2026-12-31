"""People and their cattle, as heard in the towns of old worlds."""

from __future__ import annotations

import json
import random
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

from udom.sound.synth import NO_ECHO, Echo, LowPass, finish, lowpassed
from udom.sound.vocal import murmur, utter

ERAS = ("ancient", "medieval")


@cache
def folk_sounds(place: str) -> dict[str, dict[str, Any]]:
    """Return the recipes for a kind of place. ``in`` says how often each is heard there."""
    raw = (Path(__file__).parent / "folk.json").read_text(encoding="utf-8")
    return {name: r for name, r in json.loads(raw).items() if place in r["in"]}


def render_folk(
    recipe: Mapping[str, Any],
    echo: Echo = NO_ECHO,
    seed: int = 1,
    lowpass: LowPass | None = None,
) -> list[float]:
    """Return the samples of an animal or of people talking, never the same twice."""
    rnd = random.Random(seed)
    if "people" in recipe:
        buf = murmur(recipe, rnd)
    else:
        buf = utter(recipe["phases"], rnd.uniform(*recipe["hz"]), rnd)
    if lowpass is not None:
        # A dull filter takes the vowels: an animal turns into a hum, and talk into bubbles.
        least = 3000.0 if "people" in recipe else 1100.0
        buf = lowpassed(buf, (max(least, lowpass[0]), min(2.0, lowpass[1])))
    return finish(buf, recipe["level"] * rnd.uniform(0.85, 1.1), echo)
