"""The sound of reading: pages of a book that are turned, or a scroll that is unrolled.

Each turn is a finger at the corner, the sheet that sweeps through the air, and its landing. A
filter opens while the sheet rises and closes while it sinks. Each title has sheets of its own.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from udom.sound.steps import mix
from udom.sound.synth import NO_ECHO, RATE, Echo, finish

TURNS = 3  # So many are heard at once,
SHEETS = 6  # of so many that a title has.
_TWO_PI = 2 * math.pi


@dataclass(frozen=True, slots=True)
class Paper:
    """How a sheet sounds. Every second turn takes ``linger`` times longer."""

    pace_s: float  # From one turn to the next.
    sweep_s: tuple[float, float]
    cutoff: tuple[float, float, float]  # At the start, at the top and at the end.
    grain_s: tuple[float, float]  # How fast it crackles.
    crackle: float  # From 0, smooth, to 1, brittle.
    landing: float
    linger: tuple[float, float] = (1.3, 1.5)


PAPERS: dict[str, Paper] = {
    "book": Paper(0.95, (0.36, 0.5), (1300, 5200, 900), (0.004, 0.016), 0.6, 0.5),
    "scroll": Paper(1.05, (0.55, 0.75), (900, 3000, 1100), (0.006, 0.03), 0.9, 0.2),
}


def _pull(hz: float) -> float:
    return 1 - math.exp(-_TWO_PI * hz / RATE)


def _sweep(paper: Paper, size: float, long: float, rnd: random.Random) -> list[float]:
    """Return a sheet that moves through the air and crackles."""
    n = int(RATE * rnd.uniform(*paper.sweep_s) * long)
    start, top, end = (hz * size for hz in paper.cutoff)
    peak = rnd.uniform(0.45, 0.65)
    high = low = 0.0
    grain = target = 1.0
    left = 0
    thin = _pull(450 * size)
    out = []
    for i in range(n):
        u = i / n
        if u < peak:
            rise, hz = u / peak, start * (top / start) ** (u / peak)
        else:
            rise = (1 - u) / (1 - peak)
            hz = end * (top / end) ** rise
        if not left:
            left = int(RATE * rnd.uniform(*paper.grain_s))
            target = 1 - paper.crackle * rnd.random()
        left -= 1
        grain += (target - grain) * 0.02
        high += (rnd.random() * 2 - 1 - high) * _pull(hz)
        low += (high - low) * thin
        out.append((high - low) * grain * math.sin(math.pi / 2 * rise) ** 1.5)
    return out


def _touch(hz: float, len_s: float, rnd: random.Random) -> list[float]:
    """Return a soft, dull tap of paper."""
    n, pull, low = int(RATE * len_s), _pull(hz), 0.0
    out = []
    for i in range(n):
        low += (rnd.random() * 2 - 1 - low) * pull
        out.append(low * min(1.0, i / 40) * math.exp(-5 * i / n) * (1 - i / n))
    return out


def _turn(k: int, seed: int, paper: Paper) -> tuple[list[float], float]:
    """Return turn ``k`` of a title and the time until the next one. It is always the same."""
    title, rnd = random.Random(seed), random.Random(f"{seed}:{k}")
    size, pace = title.uniform(0.75, 1.3), title.uniform(0.94, 1.1)
    long = title.uniform(*paper.linger) if k % 2 else 1.0
    buf: list[float] = []
    mix(buf, 0, _touch(2600 * size, 0.05, rnd), rnd.uniform(0.25, 0.5))
    begin = int(RATE * rnd.uniform(0.07, 0.13) * long)
    sweep = _sweep(paper, size * rnd.uniform(0.92, 1.08), long, rnd)
    mix(buf, begin, sweep, rnd.uniform(0.8, 1))
    down = begin + int(len(sweep) * 0.9)
    mix(buf, down, _touch(700 * size, 0.12, rnd), paper.landing * rnd.uniform(1.2, 2))
    return buf, paper.pace_s * pace * long * rnd.uniform(0.96, 1.04)


def render_reading(
    kind: str, *, echo: Echo = NO_ECHO, seed: int = 1, first: int = 0
) -> list[float]:
    """Return the samples of three turns of a ``kind`` from ``PAPERS``, beginning with ``first``.

    Each ``seed`` is a title of its own.
    """
    buf: list[float] = []
    at = 0.0
    for k in range(first, first + TURNS):
        sheet, wait = _turn(k, seed, PAPERS[kind])
        mix(buf, int(at * RATE), sheet, 1.0)
        at += wait
    return finish(buf, 1.1, echo)
