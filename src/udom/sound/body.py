"""The sounds of the hero's own body: yawns, a growling stomach, a dry throat.

Each take is a new one. The pitch, the vowel, the depth of the FM and a resonant low-pass filter
are drawn anew, but the pitch stays near that of the hero, who is known by the voice.
"""

from __future__ import annotations

import math
import random
import zlib
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from udom.engine.needs import LOW, levels, tier
from udom.sound.library import builtin
from udom.sound.synth import NO_ECHO, RATE, Echo, finish, lowpassed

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


def _glide(points: Sequence[float], u: float) -> float:
    """Return where a smooth curve through ``points`` is after the share ``u`` of the time."""
    x = u * (len(points) - 1)
    i = min(int(x), max(0, len(points) - 2))
    if len(points) == 1:
        return points[0]
    return points[i] + (points[i + 1] - points[i]) * (0.5 - 0.5 * math.cos(math.pi * (x - i)))


def _phase(
    p: Mapping[str, Any], hz: float, vowel: float, urge: float, rnd: random.Random
) -> list[float]:
    """Return one breath: an FM voice and noise that pass through the formants of a mouth."""
    n = int(RATE * rnd.uniform(*p["len"]) * (1 + p.get("longer", 0) * urge))
    pitch = [hz * x * rnd.uniform(0.94, 1.06) for x in p["pitch"]]
    mouth = [[f * vowel * rnd.uniform(0.94, 1.06) for f in p[key]] for key in ("f1", "f2")]
    mouth.append([rnd.uniform(2400, 2900) * vowel])  # The third one hardly moves in speech.
    voice, breath = p.get("voice", 0.0), p.get("breath", 0.0)
    depth = rnd.uniform(*p.get("index", (0, 0)))
    rough_hz = rnd.uniform(*p["rough"]) if "rough" in p else 0.0
    waver, waver_hz = p.get("waver", 0.0), rnd.uniform(3.5, 6)
    attack = min(0.9, max(0.003 * RATE / n, p["attack"] * rnd.uniform(0.8, 1.2)))
    keep, share = (0.985, 0.978, 0.965), (1.0, 0.7, 0.3)
    a1, y1, y2 = [0.0] * 3, [0.0] * 3, [0.0] * 3
    phase = turn = env = 0.0
    rasp = 1.0
    out: list[float] = []
    for i in range(n):
        if not i & 15:
            u = i / n
            sway = 2 ** (waver * math.sin(_TWO_PI * waver_hz * i / RATE) / 12)
            turn = _TWO_PI * _glide(pitch, u) * sway * rnd.uniform(0.985, 1.015) / RATE
            for k in (0, 1, 2):
                a1[k] = 2 * keep[k] * math.cos(_TWO_PI * _glide(mouth[k], u) / RATE)
            rise = u / attack if u < attack else (1 - u) / (1 - attack)
            env = rise * rise * (3 - 2 * rise)
            if u > attack:
                env **= p.get("decay", 1.0)
            if rough_hz:
                rasp = 0.45 + 0.55 * math.sin(_TWO_PI * rough_hz * i / RATE) * rnd.uniform(0.6, 1)
        phase += turn
        # FM with an imaginary depth: a pulse per period, like that of vocal cords. The deeper,
        # the sharper it is and the more overtones reach the mouth.
        tone = 0.0
        if voice:
            sharp = depth * (0.4 + 0.6 * env)
            tone = 3 * math.exp(sharp * (math.cos(phase) - 1)) * math.cos(phase)
        x = (tone * voice + (rnd.random() * 2 - 1) * breath) * rasp
        s = 0.0
        for k in (0, 1, 2):
            y = (1 - keep[k]) * 3 * x + a1[k] * y1[k] - keep[k] * keep[k] * y2[k]
            y2[k], y1[k] = y1[k], y
            s += y * share[k]
        out.append(s * env)
    # Voices and breaths differ a lot in strength, so ``gain`` counts from the same loudness.
    even = 1 / (math.sqrt(sum(x * x for x in out) / n) or 1.0)
    return [x * even * p.get("gain", 1.0) for x in out]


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
        buf = []
        tune, vowel = hz * rnd.uniform(0.92, 1.1), rnd.uniform(0.92, 1.1)
        for part in p["phases"]:
            times = rnd.randint(*part.get("repeat", (1, 1))) + round(part.get("more", 0) * urge)
            for k in range(times):
                fade = 1 - 0.35 * k / times
                buf += [x * fade for x in _phase(part, tune, vowel, urge, rnd)]
                buf += [0.0] * int(RATE * rnd.uniform(*part.get("gap", (0, 0))))
    low, high = p["lowpass"]
    cutoff = low * (high / low) ** rnd.random()
    buf = lowpassed(buf, (cutoff, rnd.uniform(0.7, 2.5)))
    return finish(buf, p["level"] * rnd.uniform(0.85, 1.1), echo)
