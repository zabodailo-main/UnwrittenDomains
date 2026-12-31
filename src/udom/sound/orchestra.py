"""Play written music with FM instruments, in stereo and with the echo of a hall."""

from __future__ import annotations

import array
import math
import random
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from typing import Any

from udom.sound.music import Tune, compose, instruments
from udom.sound.synth import RATE, SINE, lowpassed

Stereo = tuple[array.array[float], array.array[float]]

_TAIL_S = 2.6  # A part fades into the next one for so long.
_BLOCK = 64  # So many samples share one value of the slow curves.
_LOUDEST = 0.8
# Four echoes with lengths that have no common beat, in seconds, two for each side.
_HALL = ((0.0797, 0.1137), (0.0893, 0.1031))
_BACK = 0.74


@lru_cache(maxsize=256)
def _note(name: str, tone: int, tenths: int) -> array.array[float]:
    """Return a note at full loudness. Tunes repeat many of them, so they are kept."""
    return array.array("f", render_note(instruments()[name], tone, tenths / 10))


def render_note(how: Mapping[str, Any], tone: int, seconds: float) -> list[float]:
    """Return a note of an instrument, with the time it takes to fade."""
    rnd = random.Random(tone).random
    release, decay = how["release"], how.get("decay", 0.0)
    if decay:  # A plucked string ends by itself.
        seconds = min(seconds, decay * 4)
    n = int(RATE * (seconds + release))
    hz = 440 * 2 ** ((tone - 69) / 12)
    index, dull = how["index"], how.get("dull", 0.0)
    # High notes with many overtones would fold back into ugly ones.
    index *= min(1.0, 900 / hz) ** 0.5
    attack, swell, drop = how["attack"], how.get("swell", 0), how.get("drop", 0.0)
    breath, pluck = how.get("breath", 0.0), how.get("pluck", 0.0)
    vib_hz, vib = how.get("vibrato", (0.0, 0.0))
    wide = how.get("wide", 0) / 1200  # Two players who are never quite in tune.
    lines = ((2**wide, 0.0), (2**-wide, 300.0)) if wide else ((1.0, 0.0),)
    # A distorted guitar plays several strings, which only then become one sound.
    lines = tuple((d * 2 ** (up / 12), at) for up in how.get("stack", (0,)) for d, at in lines)
    out = [0.0] * n
    sine = SINE
    for detune, phase in lines:
        carrier = modulator = phase
        before = 0.0
        for start in range(0, n, _BLOCK):
            t = start / RATE
            env = _loudness_at(t + _BLOCK / RATE, seconds, attack, decay, release)
            swing = index * 163 * (math.exp(-t / dull) if dull else 1.0)
            if swell:
                swing *= 0.35 + 0.65 * env
            late = min(1.0, max(0.0, t - 0.25) * 3)
            bend = 2 ** (vib * late * math.sin(2 * math.pi * vib_hz * t) / 12) if vib else 1.0
            if drop:
                bend *= 1 + drop * math.exp(-t / 0.03)
            step = hz * detune * bend * 1024 / RATE
            turn = step * how["ratio"]
            rise = (env - before) / _BLOCK
            level = before
            for i in range(start, min(n, start + _BLOCK)):
                carrier += step
                modulator += turn
                level += rise
                out[i] += level * sine[int(carrier + sine[int(modulator) & 1023] * swing) & 1023]
            before = env
    share = 1 / len(lines)
    if share < 1:
        out = [x * share for x in out]
    if drive := how.get("drive"):
        clean = lowpassed([math.tanh(drive * x) for x in out], (how["cabinet"], 0.9))
        out = [x * 0.7 for x in clean]
    if breath:
        soft = 0.0
        for i in range(n):
            soft += 0.5 * (rnd() * 2 - 1 - soft)
            env = _loudness_at(i / RATE, seconds, attack, decay, release)
            out[i] = out[i] * (1 - breath) + soft * env * breath * 1.7
    if pluck:
        for i in range(min(n, int(RATE * 0.03))):
            out[i] += (rnd() * 2 - 1) * pluck * math.exp(-i / (RATE * 0.006))
    return out


def _loudness_at(t: float, held: float, attack: float, decay: float, release: float) -> float:
    env = t / attack if t < attack else math.exp(-(t - attack) / decay) if decay else 1.0
    if t > held:
        env *= max(0.0, 1 - (t - held) / release) ** 2
    return env


def play_part(tune: Tune, part: int, rest: Callable[[], object] = lambda: None) -> Stereo:
    """Return the samples of a part of a tune. ``rest`` is called between two notes."""
    beat = 60 / tune.bpm
    size = int(RATE * (tune.part_s + _TAIL_S))
    left, right = [0.0] * size, [0.0] * size
    rnd = random.Random(f"{tune.seed}/{part}/hands")
    for note in compose(tune, part):
        how = instruments()[note.instrument]
        samples = _note(note.instrument, note.tone, max(1, round(note.beats * beat * 10)))
        # Nobody plays exactly on the beat.
        start = max(0, int(RATE * (note.at * beat + rnd.uniform(-0.006, 0.01))))
        angle = (how["pan"] + 1) * math.pi / 4
        loud = how["loud"] * note.loud
        _add(left, samples, start, loud * math.cos(angle))
        _add(right, samples, start, loud * math.sin(angle))
        rest()
    space = tune.space
    halls = [_hall(left, right, _HALL[0], space, rest), _hall(right, left, _HALL[1], space, rest)]
    top = max(max(map(abs, side)) for side in halls) or 1.0
    k = min(1.0, _LOUDEST / top)
    fade = int(RATE * 0.8)
    for side in halls:
        for i in range(1, fade):
            side[-i] *= i / fade
    return array.array("f", [x * k for x in halls[0]]), array.array("f", [x * k for x in halls[1]])


def _add(bus: list[float], samples: Sequence[float], start: int, loud: float) -> None:
    end = min(len(bus), start + len(samples))
    bus[start:end] = [a + b * loud for a, b in zip(bus[start:end], samples, strict=False)]


def _hall(
    near: Sequence[float],
    far: Sequence[float],
    gaps: Sequence[float],
    space: float,
    rest: Callable[[], object],
) -> list[float]:
    """Return one side with its echoes, which also bring a little of the other side."""
    wet = [0.0] * len(near)
    for gap in gaps:
        d = int(RATE * gap)
        line = [0.35 * a + 0.2 * b for a, b in zip(near, far, strict=True)]
        dull = 0.0
        for i in range(d, len(line)):
            dull += 0.4 * (line[i - d] - dull)
            line[i] += dull * _BACK
            wet[i] += dull
        rest()
    return [a + b * space for a, b in zip(near, wet, strict=True)]
