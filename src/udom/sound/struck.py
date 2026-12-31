"""The sound of a thing that is picked up: it is dragged, it knocks, it rustles.

A recipe holds ranges instead of numbers, and each sound draws its own values from them. The
partials of ``modes`` tell the material: those of a bar for blades and wood, those of a plate for
armor. How long they ring tells metal from wood.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from typing import Any

from udom.sound.synth import NO_ECHO, RATE, Echo, finish, number, numbers

# The lowest and the highest useful value of each range.
_RANGES: dict[str, tuple[float, float]] = {
    "hz": (40, 5000),  # Of a big and of a small thing.
    "ring": (0.01, 0.8),  # Seconds until the lowest partial has faded.
    "knocks": (0, 6),
    "gap": (0.02, 0.4),
    "drag_len": (0.03, 0.8),
    "drag_hz": (100, 8000),
    "rustles": (0, 24),
    "rustle_len": (0.005, 0.6),
    "rustle_hz": (100, 8000),
    "blobs": (0, 6),
}
_SHARES = ("click", "drag", "drag_chance", "rustle", "bend", "blob", "shimmer")
_LONGEST_S = 0.9


def close_echo(place: Echo) -> Echo:
    """Return what the place adds to a sound in the hero's own hands: a trace of its walls."""
    gap, back, wet = place
    return (min(0.03, 0.01 + gap * 0.05), min(0.2, back), min(0.12, wet)) if gap else NO_ECHO


def clean_struck(raw: Any) -> dict[str, Any] | None:
    """Return a recipe with every number in its limits, or ``None`` if nothing could be heard."""
    if not isinstance(raw, Mapping):
        return None
    out: dict[str, Any] = {}
    for key, (low, high) in _RANGES.items():
        found = numbers(raw.get(key), low, high, 2)
        if len(found) == 2:
            out[key] = sorted(found)
    for key in _SHARES:
        value = number(raw.get(key))
        if value is not None:
            out[key] = min(1.0, max(0.0, value))
    if modes := numbers(raw.get("modes"), 0.5, 20, 7):
        out["modes"] = modes
    for key, low, high in (("click_hz", 100.0, 8000.0), ("level", 0.2, 1.5)):
        value = number(raw.get(key))
        if value is not None:
            out[key] = min(high, max(low, value))
    knocks = "modes" in out and "hz" in out and "ring" in out and "knocks" in out
    return out if knocks or ("rustles" in out and "rustle_hz" in out) else None


def _noise(n: int, hz: Sequence[float], keep: float, rnd: random.Random) -> list[float]:
    """Return noise around a pitch that glides from ``hz[0]`` to ``hz[1]``, at an even loudness."""
    out: list[float] = []
    y1 = y2 = a1 = low1 = low2 = pull = 0.0
    a2 = -keep * keep
    draw = rnd.random
    for i in range(n):
        if not i & 31:
            center = hz[0] * (hz[1] / hz[0]) ** (i / n)
            a1 = 2 * keep * math.cos(2 * math.pi * center / RATE)
            pull = 1 - math.exp(-2 * math.pi * 1.5 * center / RATE)
        y1, y2 = draw() - 0.5 + a1 * y1 + a2 * y2, y1
        # Without the hiss above its pitch, only paper crackles like paper.
        low1 += (y1 - low1) * pull
        low2 += (low1 - low2) * pull
        out.append(low2)
    even = 0.3 / (math.sqrt(sum(x * x for x in out) / max(1, n)) or 1.0)
    return [x * even for x in out]


def _add(buf: list[float], at: int, part: Sequence[float], gain: float) -> None:
    if len(buf) < at + len(part):
        buf.extend([0.0] * (at + len(part) - len(buf)))
    for i, x in enumerate(part, at):
        buf[i] += x * gain


def _knock(
    p: Mapping[str, Any], hz: float, ring: float, dull: float, rnd: random.Random
) -> list[float]:
    """Return one blow: a click and the partials, each with a pitch curve and fading of its own."""
    out = [0.0] * int(RATE * min(_LONGEST_S, ring))
    bend = p.get("bend", 0.0) * rnd.uniform(-0.3, 1)
    settle = rnd.uniform(0.008, 0.03) * RATE
    shape = rnd.uniform(0.75, 1.25)
    rise = max(1.0, rnd.uniform(0.0003, 0.002) * RATE)
    for k, mode in enumerate(p["modes"]):
        base = hz * mode * rnd.uniform(0.985, 1.015)
        if base > RATE * 0.42:
            break
        fade = ring / (1 + 0.45 * k) * rnd.uniform(0.7, 1.2)
        n = min(len(out), int(RATE * fade))
        gain = rnd.uniform(0.45, 1) / (1 + 0.35 * k * (1 + dull))
        # Two close pitches beat against each other, which makes metal shimmer.
        twin = (1 + rnd.uniform(0.001, 0.005) * p["shimmer"],) if p.get("shimmer") else ()
        for tune in (1.0, *twin):
            phase, turn, env = rnd.random() * 6.28, 0.0, 0.0
            for i in range(n):
                if not i & 15:
                    turn = base * tune * (1 + bend * math.exp(-i / settle)) * 2 * math.pi / RATE
                    env = gain * math.exp(-6.0 * (i / n) ** shape) * (1 - (i / n) ** 4)
                phase += turn
                out[i] += math.sin(phase) * env * min(1.0, i / rise)
    if click := p.get("click", 0.0):
        n = int(RATE * rnd.uniform(0.004, 0.012))
        around = p.get("click_hz", 2000.0) * rnd.uniform(0.8, 1.25) * (1 - 0.5 * dull)
        burst = _noise(n, (around, around * 0.7), 0.75, rnd)
        _add(out, 0, [x * (1 - i / n) ** 2 for i, x in enumerate(burst)], click * 4)
    return out


def _drag(p: Mapping[str, Any], hz: float, dull: float, rnd: random.Random) -> list[float]:
    """Return the scratch of an edge on the floor. It catches and slips, and the thing hums."""
    n = int(RATE * rnd.uniform(*p["drag_len"]))
    low, high = p["drag_hz"]
    glide = [rnd.uniform(low, high) * (1 - 0.6 * dull) for _ in range(2)]
    grit = _noise(n, glide, 0.8, rnd)
    hum = _noise(n, (hz * p.get("modes", [1])[-1] * 0.5,) * 2, 0.985, rnd)
    rough, peak = rnd.uniform(25, 90), rnd.uniform(0.25, 0.8)
    out, catch, target = [], 1.0, 1.0
    for i, (a, b) in enumerate(zip(grit, hum, strict=True)):
        if rnd.random() < rough / RATE * 2:
            target = rnd.uniform(0.15, 1)
        catch += (target - catch) * 0.02
        u = i / n
        swell = u / peak if u < peak else (1 - u) / (1 - peak)
        out.append((a + b * 0.5 * (1 - dull)) * catch * swell**0.7)
    return out


def _rustles(p: Mapping[str, Any], rnd: random.Random) -> list[float]:
    """Return folds of cloth, crackling paper or crumbs, by the length and pitch of the grains."""
    buf: list[float] = []
    at = 0
    for _ in range(round(rnd.uniform(*p["rustles"]))):
        n = max(40, int(RATE * rnd.uniform(*p.get("rustle_len", (0.05, 0.1)))))
        glide = [rnd.uniform(*p["rustle_hz"]) for _ in range(2)]
        peak = rnd.uniform(0.15, 0.6)
        grain = [
            x * (min(1.0, i / n / peak) * min(1.0, (1 - i / n) / (1 - peak))) ** 1.3
            for i, x in enumerate(_noise(n, glide, 0.6, rnd))
        ]
        _add(buf, at, grain, rnd.uniform(0.35, 1))
        at += int(n * rnd.uniform(0.3, 1.1))
    return buf


def _blobs(count: int, rnd: random.Random) -> list[float]:
    """Return a liquid that slops around in its vessel."""
    buf: list[float] = []
    at = 0
    for _ in range(count):
        n, start = int(RATE * rnd.uniform(0.03, 0.08)), rnd.uniform(260, 620)
        rise, phase, drop = rnd.uniform(1.3, 2.4), 0.0, []
        for i in range(n):
            phase += 2 * math.pi * start * rise ** (i / n) / RATE
            drop.append(math.sin(phase) * math.sin(math.pi * i / n) ** 2)
        _add(buf, at, drop, rnd.uniform(0.4, 1))
        at += int(n * rnd.uniform(0.7, 2))
    return buf


def render_struck(
    recipe: Mapping[str, Any],
    *,
    size: float = 0.5,
    hard: bool = True,
    echo: Echo = NO_ECHO,
    seed: int = 1,
) -> list[float]:
    """Return the samples of a thing of a ``size`` from 0 to 1 that leaves the ground.

    On soft ground there is less to scratch and to knock against.
    """
    p = clean_struck(recipe)
    if p is None:
        return [0.0]
    rnd = random.Random(seed)
    dull = 0.0 if hard else 0.7
    buf: list[float] = []
    at = 0
    hz = 1000.0
    if "hz" in p:
        low, high = p["hz"]
        hz = high * (low / high) ** min(1.0, max(0.0, size)) * rnd.uniform(0.88, 1.14)
    chance = p.get("drag_chance", 0.0) * (1 - 0.4 * dull)
    if "drag_len" in p and "drag_hz" in p and rnd.random() < chance:
        scratch = _drag(p, hz, dull, rnd)
        _add(buf, 0, scratch, p.get("drag", 0.5) * (1 - 0.7 * dull) * rnd.uniform(0.7, 1.2))
        at = int(len(scratch) * rnd.uniform(0.75, 1))
    if "rustles" in p and "rustle_hz" in p:
        _add(buf, int(at * 0.5), _rustles(p, rnd), p.get("rustle", 0.5))
    if "knocks" in p and "modes" in p and "ring" in p:
        gain = 1.0
        for _ in range(round(rnd.uniform(*p["knocks"]))):
            ring = rnd.uniform(*p["ring"]) * (0.75 + 0.5 * size)
            blow = _knock(p, hz * rnd.uniform(0.96, 1.05), ring, dull, rnd)
            _add(buf, at, blow, gain * (1 - 0.35 * dull))
            at += int(RATE * rnd.uniform(*p.get("gap", (0.06, 0.12))))
            gain *= rnd.uniform(0.35, 0.8)
    if "blobs" in p:
        _add(buf, int(at * 0.4), _blobs(round(rnd.uniform(*p["blobs"])), rnd), p.get("blob", 0.3))
    if not buf:
        return [0.0]
    if len(buf) > (most := int(RATE * _LONGEST_S)):
        del buf[most:]
        for i in range(1, 500):
            buf[-i] *= i / 500
    return finish(buf, 0.85 * p.get("level", 1.0) * rnd.uniform(0.85, 1.1), echo)
