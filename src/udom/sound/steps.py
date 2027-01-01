"""Footsteps on stairs and through a gate.

Each step is a heel, a toe and the boards under them. Some boards creak: wood that sticks and
slips gives clicks in quick succession, and the plank rings with them. A low-pass filter moves
along with the hero. It closes on the way down into the dark and opens on the way up.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from udom.sound.synth import NO_ECHO, RATE, Echo, finish, lowpassed

_TWO_PI = 2 * math.pi
# What rings in a plank: the pitch, how long, and how loud.
_PLANK = ((480, 0.985, 1.0), (1150, 0.98, 0.8), (2100, 0.97, 0.5))


@dataclass(frozen=True, slots=True)
class Walk:
    """How the hero walks. The cutoff and the loudness go from the first to the last value."""

    steps: tuple[int, int]
    pace_s: float
    cutoff: tuple[float, float]
    gain: tuple[float, float]
    creaks: tuple[int, int] = (0, 0)


WALKS: dict[str, Walk] = {
    "stairs_down": Walk((4, 6), 0.52, (3800, 420), (1.0, 0.6), (1, 3)),
    "stairs_up": Walk((4, 6), 0.6, (450, 4200), (0.6, 1.0), (1, 3)),
    "gate": Walk((3, 5), 0.55, (1500, 2600), (0.8, 0.9)),
}


def _add(buf: list[float], at: int, part: Sequence[float], gain: float) -> None:
    buf.extend([0.0] * (at + len(part) - len(buf)))
    for i, x in enumerate(part, at):
        buf[i] += x * gain


def _foot(hz: float, hiss: float, rnd: random.Random) -> list[float]:
    """Return one blow of a sole: a dull thud that sinks in pitch, and a short scuff."""
    n = int(RATE * rnd.uniform(0.1, 0.14))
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


def _creak(rnd: random.Random) -> list[float]:
    """Return a board that gives way under the weight."""
    n = int(RATE * rnd.uniform(0.22, 0.38))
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


def render_walk(name: str, *, echo: Echo = NO_ECHO, seed: int = 1) -> list[float]:
    """Return the samples of a walk from ``WALKS``. Another seed gives another one."""
    walk = WALKS[name]
    rnd = random.Random(seed)
    steps = rnd.randint(*walk.steps)
    creaking = set(rnd.sample(range(steps), rnd.randint(*walk.creaks)))
    body, scuff = rnd.uniform(68, 105), rnd.uniform(0.5, 1.6)
    pace = walk.pace_s * rnd.uniform(0.94, 1.12)
    buf: list[float] = []
    at = 0.0
    for k in range(steps):
        here = int(at * RATE)
        foot = body * (1.06 if k % 2 else 1.0) * rnd.uniform(0.96, 1.04)
        weight = rnd.uniform(0.85, 1)
        _add(buf, here, _foot(foot, scuff, rnd), weight)
        toe = here + int(RATE * rnd.uniform(0.08, 0.12))
        _add(buf, toe, _foot(foot * 1.5, scuff * 1.4, rnd), weight * rnd.uniform(0.3, 0.45))
        if k in creaking:
            _add(buf, here + int(RATE * 0.06), _creak(rnd), rnd.uniform(0.3, 0.5))
        at += pace * rnd.uniform(0.93, 1.07)
    first, last = walk.gain
    n = len(buf)
    buf = [x * (first + (last - first) * i / n) for i, x in enumerate(buf)]
    return finish(lowpassed(buf, (walk.cutoff[0], 1.3), walk.cutoff[1]), 1.6, echo)
