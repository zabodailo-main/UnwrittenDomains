"""Footsteps on stairs and through a gate.

Each step is a heel, a toe and the boards under them. Some boards creak: wood that sticks and
slips gives clicks in quick succession, and the plank rings with them. A low-pass filter moves
along with the hero. It closes on the way down into the dark and opens on the way up.

The hero takes longer with one leg than with the other. Each staircase has steps of its own.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from udom.sound.synth import NO_ECHO, RATE, Echo, finish, lowpassed

_TWO_PI = 2 * math.pi
STEPS = 3  # So many are heard at once,
PLANKS = 6  # of so many that a way has.
# What rings in a plank: the pitch, how long, and how loud.
_PLANK = ((480, 0.985, 1.0), (1150, 0.98, 0.8), (2100, 0.97, 0.5))


@dataclass(frozen=True, slots=True)
class Walk:
    """How the hero walks. The cutoff and the loudness go from the first to the last value."""

    pace_s: float  # From one step to the next, with the quick leg.
    roll_s: float  # From heel to toe.
    cutoff: tuple[float, float]
    gain: tuple[float, float]
    limp: tuple[float, float] = (1.0, 1.0)  # So many times longer are the steps of one leg.
    creaks: bool = False


WALKS: dict[str, Walk] = {
    "stairs_down": Walk(0.8, 0.14, (3800, 420), (1.0, 0.6), (1.3, 1.5), True),
    "stairs_up": Walk(0.9, 0.14, (450, 4200), (0.6, 1.0), (1.3, 1.5), True),
    "gate": Walk(0.55, 0.1, (1500, 2600), (0.8, 0.9)),
}


def mix(buf: list[float], at: int, part: Sequence[float], gain: float) -> None:
    """Add a part to a sound, which grows if it has to."""
    buf.extend([0.0] * (at + len(part) - len(buf)))
    for i, x in enumerate(part, at):
        buf[i] += x * gain


def _foot(hz: float, hiss: float, rnd: random.Random, long: float = 1.0) -> list[float]:
    """Return one blow of a sole: a dull thud that sinks in pitch, and a short scuff."""
    n = int(RATE * rnd.uniform(0.1, 0.14) * long)
    phase = low = 0.0
    out = []
    for i in range(n):
        t = i / RATE
        phase += _TWO_PI * hz * (1 + 0.7 * math.exp(-t / 0.012)) / RATE
        low += (rnd.random() * 2 - 1 - low) * 0.35
        thud = math.sin(phase) * math.exp(-t / 0.028)
        thud += 0.35 * math.sin(phase * 2.7) * math.exp(-t / 0.014)
        scuff = low * hiss * math.exp(-t / 0.018)
        out.append((thud + scuff) * min(1.0, i / 30) * (1 - i / n))
    return out


def _creak(rnd: random.Random, long: float = 1.0) -> list[float]:
    """Return a board that gives way under the weight."""
    n = int(RATE * rnd.uniform(0.3, 0.45) * long)
    start = rnd.uniform(70, 130)
    bend = rnd.choice((rnd.uniform(1.3, 1.9), rnd.uniform(0.6, 0.8)))
    size = rnd.uniform(0.8, 1.25)
    out = [0.0] * n
    clicks = [0.0] * n
    at = 0.0
    while at < n:
        clicks[int(at)] = rnd.uniform(0.5, 1)
        at += RATE / (start * bend ** (at / n)) * rnd.uniform(0.85, 1.15)
    for hz, keep, gain in _PLANK:
        a1, a2 = 2 * keep * math.cos(_TWO_PI * hz * size / RATE), -keep * keep
        y1 = y2 = 0.0
        for i, click in enumerate(clicks):
            y1, y2 = click + a1 * y1 + a2 * y2, y1
            out[i] += y1 * gain
    out = [x * math.sin(math.pi * (i / n) ** 0.7) ** 1.5 for i, x in enumerate(out)]
    top = max(map(abs, out)) or 1.0
    return [x / top for x in out]


def _plank(k: int, seed: int, walk: Walk) -> tuple[list[float], float]:
    """Return step ``k`` of a way and the time until the next one. It is always the same."""
    way, rnd = random.Random(seed), random.Random(f"{seed}:{k}")
    body, scuff = way.uniform(68, 105), way.uniform(0.5, 1.6)
    pace, limp = way.uniform(0.94, 1.1), way.uniform(*walk.limp)
    # Of three steps in a row, one creaks for sure.
    creaks = walk.creaks and (k % STEPS == way.randrange(STEPS) or rnd.random() < 0.25)
    long = limp if k % 2 else 1.0
    buf: list[float] = []
    hz = body * (1.06 if k % 2 else 1.0) * rnd.uniform(0.96, 1.04)
    weight = rnd.uniform(0.85, 1)
    mix(buf, 0, _foot(hz, scuff, rnd, long), weight)
    toe = int(RATE * walk.roll_s * long * rnd.uniform(0.85, 1.15))
    mix(buf, toe, _foot(hz * 1.5, scuff * 1.4, rnd, long), weight * rnd.uniform(0.3, 0.45))
    if creaks:
        mix(buf, int(RATE * 0.06), _creak(rnd, long), rnd.uniform(0.3, 0.5))
    return buf, walk.pace_s * pace * long * rnd.uniform(0.96, 1.04)


def render_walk(
    name: str, *, echo: Echo = NO_ECHO, seed: int = 1, first: int = 0
) -> list[float]:
    """Return the samples of three steps on a way from ``WALKS``.

    Each ``seed`` is a way of its own, with ``PLANKS`` steps. ``first`` is the one to start with.
    """
    walk = WALKS[name]
    buf: list[float] = []
    at = 0.0
    for k in range(first, first + STEPS):
        step, wait = _plank(k, seed, walk)
        mix(buf, int(at * RATE), step, 1.0)
        at += wait
    start, end = walk.gain
    n = len(buf)
    buf = [x * (start + (end - start) * i / n) for i, x in enumerate(buf)]
    return finish(lowpassed(buf, (walk.cutoff[0], 1.3), walk.cutoff[1]), 1.6, echo)
