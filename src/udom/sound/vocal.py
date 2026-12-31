"""Throats and mouths: the voice of the hero, of cattle, and of people who talk far away."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from typing import Any

from udom.sound.synth import RATE

_TWO_PI = 2 * math.pi
_HISS = {
    "len": (0.04, 0.1),
    "breath": 1,
    "pitch": (1,),
    "f1": (2600, 3000),
    "f2": (4200, 5200),
    "attack": 0.3,
    "gain": 0.5,
}
# The first two formants of the vowels in a murmur.
_VOWELS = ((700, 1150), (520, 1750), (360, 2100), (500, 900), (380, 800), (560, 1400))


def glide(points: Sequence[float], u: float) -> float:
    """Return where a smooth curve through ``points`` is after the share ``u`` of the time."""
    x = u * (len(points) - 1)
    i = min(int(x), max(0, len(points) - 2))
    if len(points) == 1:
        return points[0]
    return points[i] + (points[i + 1] - points[i]) * (0.5 - 0.5 * math.cos(math.pi * (x - i)))


def breath(
    p: Mapping[str, Any], hz: float, vowel: float, rnd: random.Random, urge: float = 0.0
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
            turn = _TWO_PI * glide(pitch, u) * sway * rnd.uniform(0.985, 1.015) / RATE
            for k in (0, 1, 2):
                a1[k] = 2 * keep[k] * math.cos(_TWO_PI * glide(mouth[k], u) / RATE)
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


def utter(
    phases: Sequence[Mapping[str, Any]], hz: float, rnd: random.Random, urge: float = 0.0
) -> list[float]:
    """Return breaths one after another from the same throat."""
    buf: list[float] = []
    tune, vowel = hz * rnd.uniform(0.92, 1.1), rnd.uniform(0.92, 1.1)
    for part in phases:
        times = rnd.randint(*part.get("repeat", (1, 1))) + round(part.get("more", 0) * urge)
        for k in range(times):
            fade = 1 - 0.35 * k / times
            buf += [x * fade for x in breath(part, tune, vowel, rnd, urge)]
            buf += [0.0] * int(RATE * rnd.uniform(*part.get("gap", (0, 0))))
    return buf


def murmur(p: Mapping[str, Any], rnd: random.Random) -> list[float]:
    """Return people who talk at the same time. There are syllables, but no words."""
    whole = int(RATE * rnd.uniform(*p["len"]))
    buf = [0.0] * whole
    for _ in range(rnd.randint(*p["people"])):
        hz = rnd.choice((rnd.uniform(95, 135), rnd.uniform(170, 230)))
        size = 0.95 if hz < 150 else 1.12  # A smaller mouth goes with a higher voice.
        near, pace = rnd.uniform(0.35, 1), rnd.uniform(0.85, 1.2)
        at = int(RATE * rnd.uniform(0, 0.7))
        while at < whole:
            count = rnd.randint(3, 9)
            for k in range(count):  # The pitch falls towards the end of a phrase.
                f1, f2 = rnd.choice(_VOWELS)
                g1, g2 = rnd.choice(_VOWELS)
                lift = (1.18 - 0.3 * k / count) * rnd.uniform(0.93, 1.1)
                syllable = {
                    "len": (0.15 * pace, 0.3 * pace),
                    "voice": 1,
                    "breath": 0.1,
                    "pitch": (lift, lift * 0.95),
                    "f1": (f1 * 0.92, f1, (f1 * 2 + g1) / 3),
                    "f2": (f2, f2, (f2 * 2 + g2) / 3),
                    "attack": 0.3,
                    "decay": 0.6,
                    "index": (7, 14),
                    "gain": near * rnd.uniform(0.5, 1),
                }
                said = breath(syllable, hz, size, rnd)
                for i, x in enumerate(said[: max(0, whole - at)], at):
                    buf[i] += x
                at += int(len(said) * rnd.uniform(0.65, 0.9))
                if rnd.random() < 0.35:  # An s, t or f. Without them, talk sounds like bubbles.
                    hiss = breath(_HISS, hz, size, rnd)
                    for i, x in enumerate(hiss[: max(0, whole - at)], at):
                        buf[i] += x * near
                    at += int(len(hiss) * 0.7)
            at += int(RATE * rnd.uniform(0.25, 1.1))
    edge = max(1, int(whole * 0.2))
    for i in range(edge):  # Talk is carried over by the wind, and lost again.
        buf[i] *= i / edge
        buf[-1 - i] *= i / edge
    return buf
