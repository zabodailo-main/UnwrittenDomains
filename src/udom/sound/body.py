"""The sounds of the hero's own body: yawns, a growling stomach, a dry throat.

Each take is a new one. The pitch, the vowel, the depth of the FM and a resonant low-pass filter
are drawn anew, but the pitch stays near that of the hero, who is known by the voice.
"""

from __future__ import annotations

import math
import random
import zlib
from collections.abc import Mapping
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from udom.engine.needs import LOW, levels, tier
from udom.sound.library import builtin
from udom.sound.synth import NO_ECHO, RATE, Echo, finish, lowpassed
from udom.sound.vocal import utter

if TYPE_CHECKING:
    from udom.engine.entities import Entity

# Turns between two sounds of a need: when it has just become low, and when it is empty.
_WAIT_TURNS = (45.0, 9.0)
_TWO_PI = 2 * math.pi


@lru_cache(maxsize=1)
def body_sounds() -> dict[str, dict[str, Any]]:
    """Return the recipes. ``from`` and ``until`` are the tiers of the need they belong to."""
    return builtin("body")


def hero_pitch(hero: Entity) -> float:
    """Return the pitch of the hero's voice in Hz, always the same for the same name."""
    return 120.0 + zlib.crc32(hero.name.encode()) % 80


def urges(hero: Entity) -> dict[str, float]:
    """Return the needs that can be heard, each from 0 (just low) to 1 (nothing left)."""
    return {need: 1 - left / LOW for need, left in levels(hero).items() if left <= LOW}


def body_choices(need: str, urge: float) -> list[str]:
    """Return the sounds that fit a need of this urgency."""
    worst = tier(LOW * (1 - urge))
    return [
        name
        for name, r in body_sounds().items()
        if r["need"] == need and r.get("from", 1) <= worst <= r.get("until", 3)
    ]


def wait_turns(urge: float) -> int:
    """Return after how many turns the body complains again: the more urgent, the sooner."""
    rare, often = _WAIT_TURNS
    return max(3, round(rare * (often / rare) ** urge * random.uniform(0.6, 1.4)))


def _bubbles(p: Mapping[str, Any], urge: float, rnd: random.Random) -> list[float]:
    """Return gas that wanders through a belly: a deep FM tone in pulses that never repeat."""
    n = int(RATE * rnd.uniform(*p["len"]) * (1 + 0.7 * urge))
    low, high = p["pitch"]
    hz = target = rnd.uniform(low, high)
    ratio, depth = rnd.uniform(0.4, 1.7), rnd.uniform(*p["index"])
    peak, grit = rnd.uniform(0.25, 0.7), rnd.uniform(*p["grit"])
    carrier = modulator = rough = 0.0
    out: list[float] = []
    while len(out) < n:
        m = int(RATE * rnd.uniform(*p["pulse"]))
        loud = rnd.uniform(0.25, 1)
        target = min(high, max(low, target * rnd.uniform(0.75, 1.35)))
        lift = rnd.uniform(0.85, 1.25)  # A bubble that bursts rises in pitch.
        for i in range(m):
            hz += (target * lift ** (i / m) - hz) * 0.004
            carrier += _TWO_PI * hz / RATE
            modulator += _TWO_PI * hz * ratio / RATE
            pulse = 0.06 + 0.94 * math.sin(math.pi * i / m) ** 2
            rough += (rnd.random() * 2 - 1 - rough) * 0.06
            tone = math.sin(carrier + depth * math.sin(modulator) + rough * grit * 12)
            out.append((tone + rough * grit * 4) * pulse * loud)
    for i in range(len(out)):
        u = i / len(out)
        out[i] *= math.sin(math.pi / 2 * (u / peak if u < peak else (1 - u) / (1 - peak))) ** 1.2
    # Each pulse has its own loudness, and the seams between them must not click.
    soft = 0.0
    for i, x in enumerate(out):
        soft += (x - soft) * 0.25
        out[i] = soft
    return out


def render_body(
    name: str, *, urge: float = 0.5, hz: float = 150.0, echo: Echo = NO_ECHO, seed: int = 1
) -> list[float]:
    """Return the samples of a sound of the body. The more urgent, the longer it gets."""
    p = body_sounds()[name]
    rnd = random.Random(seed)
    if p.get("bubbles"):
        buf = _bubbles(p, urge, rnd)
    else:
        buf = utter(p["phases"], hz, rnd, urge)
    low, high = p["lowpass"]
    cutoff = low * (high / low) ** rnd.random()
    buf = lowpassed(buf, (cutoff, rnd.uniform(0.7, 2.5)))
    return finish(buf, p["level"] * rnd.uniform(0.85, 1.1), echo)
