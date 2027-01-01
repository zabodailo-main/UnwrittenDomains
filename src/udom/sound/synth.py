"""Two small synths. Both mix an FM tone with noise and return samples between -1 and 1.

``render_voice`` makes creatures: growls and vibrato through a moving mouth. ``render_sound``
makes everything else, and can add the echo of a place.
"""

from __future__ import annotations

import array
import math
import random
import wave
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

RATE = 22050
Echo = tuple[float, float, float]  # Seconds between two echoes, how much comes back, loudness.
NO_ECHO: Echo = (0.0, 0.0, 0.0)
LowPass = tuple[float, float]  # Where it starts to dampen, in Hz, and its resonance (Q).
_CUTOFF_HZ = (350.0, 6000.0)
_RESONANCE = (0.7, 9.0)  # From none to a clear whistle at the cutoff.

SINE = [math.sin(2 * math.pi * i / 1024) for i in range(1024)]
_LONGEST_VOICE_S = 3.5
_LONGEST_TAIL_S = 6.0
# What a voice may say: the lowest, the highest and the usual number.
_LIMITS: dict[str, tuple[float, float, float]] = {
    "len": (0.05, 2.5, 0.4),
    "ratio": (0.1, 8, 1),
    "index": (0, 12, 0),
    "noise": (0, 1, 0),
    "growl_hz": (0, 80, 0),
    "growl": (0, 1, 0),
    "vibrato_hz": (0, 20, 0),
    "vibrato": (0, 6, 0),
    "attack": (0, 0.9, 0),
    "repeat": (1, 8, 1),
    "gap": (0, 0.5, 0),
    "echo": (0, 0.6, 0),
}


def number(value: Any) -> float | None:
    """Return a finite number, or ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def numbers(raw: Any, low: float, high: float, most: int) -> list[float]:
    """Return the numbers of a list, each within the limits."""
    found = [number(x) for x in raw] if isinstance(raw, (list, tuple)) else []
    return [min(high, max(low, x)) for x in found if x is not None][:most]


def clean_voice(raw: Any) -> dict[str, Any] | None:
    """Return a voice with every number in its limits, or ``None`` if it has no pitch."""
    if not isinstance(raw, Mapping):
        return None
    pitch = numbers(raw.get("pitch"), 25, 4000, 6)
    if not pitch:
        return None
    out: dict[str, Any] = {"pitch": pitch}
    if mouth := numbers(raw.get("mouth"), 150, 5000, 4):
        out["mouth"] = mouth
    for key, (low, high, usual) in _LIMITS.items():
        value = number(raw.get(key))
        if value is not None and value != usual:
            out[key] = min(high, max(low, value))
    return out


# The same for the sounds of places. Three of them have no usual number that could be left out.
_SOUND_LIMITS: dict[str, tuple[float, float, float | None]] = {
    "len": (0.03, 6, None),
    "noise": (0, 1, None),
    "width": (0.05, 1, None),
    "ratio": (0.1, 8, 1),
    "index": (0, 10, 0),
    "attack": (0, 0.95, 0),
    "repeat": (1, 12, 1),
    "gap": (0, 2, 0),
    "step": (-12, 12, 0),
    "loose": (0, 1, 0),
    "fade": (0, 1, 0),
    "level": (0.2, 1, 1),
}
_LONGEST_SOUND_S = 9.0


def clean_sound(raw: Any) -> dict[str, Any] | None:
    """Return a sound of a place with every number in its limits, or ``None`` if it is useless."""
    if not isinstance(raw, Mapping):
        return None
    pitch = numbers(raw.get("pitch"), 25, 5000, 6)
    if not pitch:
        return None
    out: dict[str, Any] = {"pitch": pitch}
    out["color"] = numbers(raw.get("color"), 100, 8000, 4) or [1000.0]
    for key, (low, high, usual) in _SOUND_LIMITS.items():
        value = number(raw.get(key))
        if value is None and usual is None:
            value = {"len": 0.5, "noise": 0.2, "width": 0.2}[key]
        if value is not None and value != usual:
            out[key] = min(high, max(low, value))
    for key, fastest, deepest in (("trem", 60, 1), ("vib", 20, 6)):
        found = numbers(raw.get(key), 0, 60, 2)
        if len(found) == 2 and all(found):
            out[key] = [min(fastest, found[0]), min(deepest, found[1])]
    once = out["len"] + out.get("gap", 0)
    out["repeat"] = max(1, min(int(out.get("repeat", 1)), int(_LONGEST_SOUND_S / once)))
    flavors = raw.get("flavors")
    out["flavors"] = [str(f) for f in flavors][:6] if isinstance(flavors, (list, tuple)) else []
    return out


def _at(points: Sequence[float], u: float) -> float:
    """Return where a glide through ``points`` is after the share ``u`` of the time."""
    if len(points) == 1:
        return points[0]
    x = u * (len(points) - 1)
    i = min(int(x), len(points) - 2)
    return points[i] * (points[i + 1] / points[i]) ** (x - i)


def _wave(hz: float, i: int) -> float:
    return SINE[int(hz * i / RATE * 1024) & 1023]


def render_voice(voice: Mapping[str, Any], seed: int = 1) -> list[float]:
    """Return the samples of a creature's voice."""
    p: dict[str, Any] = {key: usual for key, (_, _, usual) in _LIMITS.items()}
    p.update(clean_voice(voice) or {"pitch": [200.0]})
    pitch, mouth = p["pitch"], p.get("mouth")
    rnd = random.Random(seed).random
    n = int(RATE * p["len"])
    step = n + int(RATE * p["gap"])
    times = max(1, min(int(p["repeat"]), int(_LONGEST_VOICE_S * RATE / step)))
    buf = [0.0] * (times * step + int(RATE * (0.45 if p["echo"] else 0.02)))
    noise, index, ratio = p["noise"], p["index"] * 163, p["ratio"]
    attack = max(0.01, p["attack"])
    for start in range(0, times * step, step):
        detune = 1 + (rnd() - 0.5) * 0.08 * (times > 1)
        carrier = modulator = y1 = y2 = freq = env = a1 = a2 = gain = 0.0
        growl = 1.0
        for i in range(n):
            if not i & 31:
                u = i / n
                bend = 2 ** (p["vibrato"] / 12 * _wave(p["vibrato_hz"], i))
                freq = _at(pitch, u) * detune * bend * 1024 / RATE
                env = u / attack if u < attack else 1.0
                env *= min(1.0, (1 - u) / (1 - attack) * 1.6) ** 1.5
                growl = 1 - p["growl"] * (0.5 + 0.5 * _wave(p["growl_hz"], i))
                if mouth:
                    keep = 0.965
                    a1 = 2 * keep * math.cos(2 * math.pi * _at(mouth, u) / RATE)
                    a2 = -keep * keep
                    gain = (1 - keep) * 4
            carrier += freq
            modulator += freq * ratio
            s = SINE[int(carrier + SINE[int(modulator) & 1023] * index * env) & 1023]
            if noise:
                s = s * (1 - noise) + (rnd() * 2 - 1) * noise
            s *= growl * env
            if mouth:
                y1, y2 = gain * s + a1 * y1 + a2 * y2, y1
                s = y1 + s * 0.25
            buf[start + i] += s
    if p["echo"]:
        for d in (int(RATE * 0.13), int(RATE * 0.1)):
            for i in range(d, len(buf)):
                buf[i] += buf[i - d] * p["echo"] * 0.7
    buf = _level(buf, 0.14, 0.8)
    if "delay" in voice:
        return _with_echo(buf, voice["delay"], voice.get("thin_hz", 0.0))
    return buf


def _level(buf: list[float], loud: float, peak: float) -> list[float]:
    """Bring a sound to a loudness, but never above ``peak``."""
    top = max(map(abs, buf)) or 1.0
    k = min(loud / (_loudness(buf) or 1.0), peak / top)
    return [x * k for x in buf]


def _loudness(buf: list[float]) -> float:
    return math.sqrt(sum(x * x for x in buf) / len(buf))


def _call(p: Mapping[str, Any], n: int, bend: float, rnd: Callable[[], float]) -> list[float]:
    """Return one call, blow or gust, without its repeats."""
    share = p["noise"]
    attack = max(0.004 * RATE / n, min(0.95, p.get("attack", 0)))
    curve = 1.6 if attack > 0.1 else 3.5
    trem_hz, trem = p.get("trem", (0, 0))
    vib_hz, vib = p.get("vib", (0, 0))
    ratio, index = p.get("ratio", 1), p.get("index", 0) * 163
    keep = 1 - p.get("width", 0.2) * 0.5
    tone: list[float] = []
    hiss: list[float] = []
    carrier = modulator = y1 = y2 = freq = a1 = 0.0
    a2 = -keep * keep
    for i in range(n):
        if not i & 31:
            u = i / n
            freq = _at(p["pitch"], u) * bend * 2 ** (_wave(vib_hz, i) * vib / 12) * 1024 / RATE
            a1 = 2 * keep * math.cos(2 * math.pi * _at(p["color"], u) * bend / RATE)
        if share < 1:
            carrier += freq
            modulator += freq * ratio
            swing = SINE[int(modulator) & 1023] * index * (1 - i / n)
            tone.append(SINE[int(carrier + swing) & 1023])
        y1, y2 = rnd() - 0.5 + a1 * y1 + a2 * y2, y1
        hiss.append(y1)
    even = share / (math.sqrt(sum(x * x for x in hiss) / n) or 1.0)
    if tone:
        out = [a * (1 - share) * 1.41 + b * even for a, b in zip(tone, hiss, strict=True)]
    else:
        out = [b * even for b in hiss]
    for i in range(n):
        u = i / n
        if u < attack:
            env = 0.5 - 0.5 * math.cos(math.pi * u / attack)
        else:
            env = ((1 - u) / (1 - attack)) ** curve
        out[i] *= env * (1 - trem * (0.5 + 0.5 * _wave(trem_hz, i)))
    return out


def random_lowpass() -> LowPass:
    """Return a filter that nobody can foresee. Low and high ones are equally likely."""
    cutoff, resonance = (
        low * (high / low) ** random.random() for low, high in (_CUTOFF_HZ, _RESONANCE)
    )
    return cutoff, resonance


def lowpassed(buf: list[float], lowpass: LowPass, to_hz: float | None = None) -> list[float]:
    """Dampen what is above the cutoff by 12 dB per octave, and stress the cutoff itself.

    With ``to_hz``, the cutoff glides there until the sound ends.
    """
    cutoff, resonance = lowpass
    glide = (to_hz or cutoff) / cutoff
    b = a1 = a2 = 0.0
    out: list[float] = []
    x1 = x2 = y1 = y2 = 0.0
    for i, x in enumerate(buf):
        if i == 0 or (to_hz and not i & 63):
            w = 2 * math.pi * cutoff * glide ** (i / len(buf)) / RATE
            alpha, cos = math.sin(w) / (2 * resonance), math.cos(w)
            b = (1 - cos) / (2 * (1 + alpha))
            a1, a2 = 2 * cos / (1 + alpha), (alpha - 1) / (1 + alpha)
        y = b * (x + 2 * x1 + x2) + a1 * y1 + a2 * y2
        x1, x2, y1, y2 = x, x1, y, y1
        out.append(y)
    return out


def render_sound(
    p: Mapping[str, Any],
    echo: Echo = NO_ECHO,
    seed: int = 1,
    lowpass: LowPass | None = None,
) -> list[float]:
    """Return the samples of an event or of a place. Another seed gives a slightly other one."""
    chance = random.Random(seed).random
    whole = 1 + (chance() - 0.5) * 0.12
    count, loose = p.get("repeat", 1), p.get("loose", 0)
    parts: list[tuple[int, float, list[float]]] = []
    at = 0
    for k in range(count):
        tune = p["tune"][k % len(p["tune"])] if "tune" in p else p.get("step", 0) * k
        bend = whole * 2 ** (tune / 12) * (1 + (chance() - 0.5) * 0.12 * loose)
        n = int(RATE * p["len"] * (1 + (chance() - 0.5) * 0.4 * loose))
        gain = (1 - p.get("fade", 0) * k / count) * (1 - 0.5 * loose * chance())
        parts.append((at, gain, _call(p, n, bend, chance)))
        pause = p.get("gap", 0) * (1 + (chance() - 0.5) * 1.6 * loose)
        at += max(int(RATE * 0.02), n + int(RATE * pause))
    buf = [0.0] * max(start + len(part) for start, _, part in parts)
    for start, gain, part in parts:
        for i, x in enumerate(part, start):
            buf[i] += x * gain
    level = p.get("level", 1)
    peak = min(0.9, 0.32 * level)
    buf = _level(buf, 0.075 * level, peak)
    if lowpass is not None:
        buf = _level(lowpassed(buf, lowpass), _loudness(buf), peak)
    if "delay" in p:  # Its own echo, wherever it is heard.
        gap, back, wet = p["delay"]
        return _with_echo(buf, (gap, back, wet), p.get("thin_hz", 0.0))
    return _with_echo(buf, echo) if echo[0] else buf


def finish(buf: list[float], level: float, echo: Echo) -> list[float]:
    """Bring an event to its loudness and let it echo."""
    buf = _level(buf, 0.075 * level, min(0.9, 0.32 * level))
    return _with_echo(buf, echo) if echo[0] else buf


def _with_echo(buf: list[float], echo: Echo, thin_hz: float = 0.0) -> list[float]:
    """Repeat a sound until it has faded to a hundredth. Every echo is duller than the last.

    With ``thin_hz``, a high-pass filter in the feedback makes every echo thinner instead.
    """
    gap, back, wet = echo
    d = int(RATE * gap)
    tail = min(d * math.ceil(math.log(0.01) / math.log(back)), int(RATE * _LONGEST_TAIL_S))
    out = buf + [0.0] * tail
    line = list(out)
    low = 0.0
    pull = 1 - math.exp(-2 * math.pi * thin_hz / RATE) if thin_hz else 0.45
    for i in range(d, len(line)):
        low += pull * (line[i - d] - low)
        line[i] += (line[i - d] - low if thin_hz else low) * back
        out[i] += (line[i] - out[i]) * wet / back
    for i in range(1, min(800, tail)):
        out[-i] *= i / 800
    return out


def write_wav(path: Path, samples: Sequence[float], pan: float = 0.0, gain: float = 1.0) -> None:
    """Write a stereo file with the sound at ``pan``, from -1 (left) to 1 (right)."""
    turn = (pan + 1) * math.pi / 4
    write_stereo(path, (samples, samples), (math.cos(turn) * gain, math.sin(turn) * gain))


def write_stereo(
    path: Path, sides: tuple[Sequence[float], Sequence[float]], gains: tuple[float, float]
) -> None:
    """Write a file with a left and a right side."""
    out = array.array("h", bytes(4 * len(sides[0])))
    for side, (samples, gain) in enumerate(zip(sides, gains, strict=True)):
        k = gain * 32000
        out[side::2] = array.array("h", [int(max(-32767, min(32767, x * k))) for x in samples])
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(out.tobytes())
