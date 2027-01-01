"""Compose music in the manner of a style, for every mood of the game.

A tune is a melody over chords, in parts of four bars. Parts are short, so the music can follow
the game. The AI writes ``pieces`` for a world. Without them, the game makes its own tunes from a
key note and a short motif that belong to the world.
"""

from __future__ import annotations

import json
import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

from udom.sound.synth import number, numbers

BARS = 4
AUTO = "auto"  # The setting that lets the world decide about the style.
ROLES = ("pad", "chords", "tune", "bass")
DRUMS = ("low", "mid", "high")
_NEW_ERAS = ("modern", "scifi", "mixed")
_OLD_STYLES = ("folk", "castle", "saga")
_MIDDLE = {"pad": 57, "chords": 64, "tune": 74, "bass": 41}  # Where a role plays, in MIDI notes.
# A bar of the motif, as the lengths of its notes in beats.
_RHYTHMS: dict[int, tuple[tuple[float, ...], ...]] = {
    4: ((1.5, 0.5, 2), (1, 1, 2), (2, 1, 1), (1.5, 0.5, 1, 1), (1, 0.5, 0.5, 2), (3, 1)),
    3: ((1, 1, 1), (2, 1), (1.5, 0.5, 1), (1, 0.5, 0.5, 1), (1, 1, 0.5, 0.5)),
}
# Which note of the chord sounds on each eighth, or on each sixteenth if there are twice as many.
# -1 is a rest. A riff counts steps of the scale instead.
_FIGURES: dict[str, tuple[tuple[int, ...], ...]] = {
    "waves": ((0, 1, 2, 3, 2, 1, 2, 1), (0, 2, 1, 3, 2, 3, 1, 2), (0, 1, 2, 1, 3, -1, 2, 1)),
    "dance": ((0, -1, 2, 1, 2, 1), (0, 1, 2, -1, 3, 2), (0, -1, 2, -1, 3, -1)),
    "drops": ((3, -1, -1, -1, -1, 1, -1, -1), (-1, -1, 2, -1, -1, -1, 3, -1)),
    "charge": (
        (0, -1, 0, 0, 0, -1, 1, 0, 0, -1, 0, 0, 2, -1, 1, 0),
        (0, 0, 0, -1, 0, 0, 2, -1, 0, 0, 0, -1, 1, 0, 1, -1),
    ),
    "riff": ((0, 0, -1, 0, 3, -1, 1, 0), (0, -1, 0, 0, 1, 0, 4, 3), (0, 0, 2, 0, 0, 1, -1, 0)),
    "gallop": (
        (0, -1, 0, 0, 0, -1, 0, 0, 3, -1, 0, 0, 1, -1, 0, 0),
        (0, 0, 0, -1, 4, -1, 0, 0, 0, -1, 3, -1, 1, -1, 0, -1),
        (0, -1, 0, 0, 1, -1, 0, 0, 0, -1, 0, 0, 5, -1, 4, -1),
    ),
}
# When the brass strikes in a fight: one bar and its answer, in beats.
_STRIKES = (
    ((0, 1.5, 3), (0,)),
    ((0, 1.5), (0, 1.5, 3, 3.5)),
    ((0, 0.5, 1.5), (0, 2.5, 3)),
)
# How loud each kind of part begins and ends.
_ARCS = {"intro": (0.6, 0.8), "theme": (0.8, 0.95), "other": (0.9, 1.1), "end": (0.9, 0.55)}
_NOTE = re.compile(r"(-?\d{1,2})([b#]?)(?::(\d*\.?\d+))?")

Sung = tuple[int | None, int, float]  # Step of the scale from 0 (or a rest), semitones, beats.


@dataclass(frozen=True, slots=True)
class Note:
    """One note. Times are in beats, ``tone`` is a MIDI number and ``loud`` goes up to 1."""

    at: float
    beats: float
    tone: int
    instrument: str
    loud: float


@dataclass(frozen=True, slots=True)
class Tune:
    """What stays the same through one piece of music."""

    name: str
    style: str
    mood: str
    bpm: float
    meter: int
    key: int  # From 0 for C to 11.
    mode: tuple[int, ...]
    chords: tuple[tuple[int, ...], ...]  # For the theme and the other part.
    melodies: tuple[tuple[tuple[Sung, ...], ...], ...]  # Written ones, or none.
    motif: tuple[tuple[tuple[float, int], ...], ...]  # Two bars: beats, steps above the chord.
    band: Mapping[str, str]
    form: tuple[str, ...]
    drums: Mapping[str, tuple[str, ...]]
    figures: tuple[tuple[int, ...], ...]
    bass: str
    sing: float
    space: float
    seed: int
    voice: float = 1.0  # How loud the melody is.
    charge: bool = False  # Rhythm leads, and only long calls are left of the melody.
    piece: Mapping[str, Any] | None = None  # Where it comes from, if it was written.

    @property
    def part_s(self) -> float:
        """How long a part lasts, without its fading."""
        return BARS * self.meter * 60 / self.bpm


@cache
def _data() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "music.json").read_text(encoding="utf-8"))


def moods() -> dict[str, dict[str, Any]]:
    """Return what the music does in every mood, whatever the style."""
    return _data()["moods"]


def styles() -> dict[str, dict[str, Any]]:
    """Return all styles."""
    return _data()["styles"]


def instruments() -> dict[str, dict[str, Any]]:
    """Return the recipes of all instruments."""
    return _data()["instruments"]


def modes() -> dict[str, list[int]]:
    """Return the scales."""
    return _data()["modes"]


@cache
def manner(style: str, mood: str) -> dict[str, Any]:
    """Return how a style plays a mood."""
    how = styles()[style]
    own = how.get("moods", {}).get(mood, {})
    return {**moods()[mood], "band": how["band"], **how.get("all", {}), **own}


def mood_of(place: str) -> str:
    """Return the mood of a kind of place."""
    return next((m for m, how in moods().items() if place in how.get("places", ())), "travel")


def style_of(world: str, about: str, era: str) -> str:
    """Guess the style of a world from its name, then from what it is about, then from its era."""
    for text in (world.lower(), about.lower()):
        for style, how in styles().items():
            if any(re.search(rf"\b{re.escape(word)}", text) for word in how["words"]):
                return style
    if era in _NEW_ERAS:
        return "synth"
    return random.Random(f"{world}/style").choice(_OLD_STYLES)


def world_motif(world: str, meter: int) -> tuple[tuple[tuple[float, int], ...], ...]:
    """Return the melody that belongs to a world. In another meter it can still be recognized."""
    rhythm = random.Random(f"{world}/motif/{meter}").sample(_RHYTHMS[meter], 2)
    walk = random.Random(f"{world}/contour")
    contour = [walk.choice((0, 2, 4))]
    for _ in range(9):
        step = contour[-1]
        step += walk.choice((-2, -1, -1, 1, 1, 2, 3 if step < 2 else -3))
        contour.append(max(-2, min(7, step)))
    return tuple(tuple(zip(bar, contour[i * 5 :], strict=False)) for i, bar in enumerate(rhythm))


def clean_piece(raw: Any) -> dict[str, Any] | None:
    """Return a piece the AI wrote with everything in its limits, or ``None`` if it is useless.

    Chords and melodies count the steps of the scale from 1, as musicians do.
    """
    if not isinstance(raw, Mapping):
        return None
    mood, style, mode = raw.get("mood"), raw.get("style"), raw.get("mode")
    if mood not in moods() or style not in styles() or mode not in modes():
        return None
    meter = 3 if raw.get("meter") == 3 else 4
    name = " ".join(re.sub(r"[^\w' -]", " ", str(raw.get("name") or "")).split())[:40]
    low, high = (40, 110) if mood not in ("fight", "boss") else (90, 185)
    bpm = number(raw.get("bpm")) or 80.0
    out: dict[str, Any] = {
        "name": name or "Untitled",
        "mood": mood,
        "style": style,
        "mode": mode,
        "meter": meter,
        "bpm": round(min(high * 1.2, max(low, bpm)), 1),
    }
    for chords, melody in (("chords", "melody"), ("other_chords", "other_melody")):
        steps = [int(x) for x in numbers(raw.get(chords), 1, 7, BARS)]
        found = raw.get(melody)
        bars = [str(b)[:200] for b in found[:BARS]] if isinstance(found, (list, tuple)) else []
        if len(steps) < BARS or len(bars) < BARS:
            return None
        if not any(step is not None for bar in bars for step, _, _ in _read_bar(bar, meter)):
            return None
        out[chords], out[melody] = steps, bars
    band = raw.get("band")
    if isinstance(band, Mapping):
        out["band"] = {
            role: band[role]
            for role in ROLES
            if isinstance(band.get(role), str)
            and band[role] in instruments()
            and "tone" not in instruments()[band[role]]
        }
    drums = raw.get("drums")
    if isinstance(drums, Mapping):
        beats = {k: re.sub(r"[^x.]", "", str(drums.get(k) or "").lower())[:16] for k in DRUMS}
        out["drums"] = {k: v for k, v in beats.items() if "x" in v and len(v) >= meter * 2}
    figure = [int(x) for x in numbers(raw.get("figure"), -1, 7, meter * 4)]
    if len(figure) in (meter * 2, meter * 4) and max(figure) >= 0:
        out["figure"] = figure
    return out


def _read_bar(text: str, meter: int) -> tuple[Sung, ...]:
    """Read a bar like ``1:1.5 2:0.5 r:1 5b:1``. It always fills the bar exactly."""
    out: list[Sung] = []
    left = float(meter)
    for word in text.replace(",", " ").replace("|", " ").split():
        note = _NOTE.fullmatch(word)
        length = note[3] if note else word.partition(":")[2]
        try:
            beats = min(left, max(0.25, float(length or 1)))
        except ValueError:
            continue
        if left < 0.2:
            break
        if note:
            step = max(-7, min(15, int(note[1]) - 1))
            out.append((step, {"b": -1, "#": 1}.get(note[2], 0), beats))
        elif word[0].lower() == "r":
            out.append((None, 0, beats))
        else:
            continue
        left -= beats
    return (*out, (None, 0, left)) if left > 0.05 or not out else tuple(out)


def new_tune(
    world: str,
    mood: str,
    style: str,
    tone: str = "heroic",
    seed: int = 1,
    piece: Mapping[str, Any] | None = None,
) -> Tune:
    """Start a tune: a cleaned ``piece``, or one of the game's own with the motif of the world.

    A piece can be played in another style than its own. It then keeps only what is written.
    """
    how = manner(style, mood)
    of_world, rnd = random.Random(f"{world}/{mood}"), random.Random(seed)
    # A world has its usual instruments. The melody changes hands now and then.
    band = {role: of_world.choice(names) for role, names in how["band"].items()}
    band["tune"] = rnd.choice([band["tune"], *how["band"]["tune"]])
    drums = {name: tuple(rnd.sample(p, len(p))) for name, p in how.get("drums", {}).items()}
    figures = tuple(rnd.sample(_FIGURES[how["figure"]], 2))
    mode = of_world.choice(how["modes"].get(tone) or how["modes"]["heroic"])
    chords = tuple(tuple(c) for c in rnd.sample(how["chords"], 2))
    meter, bpm = how["meter"], rnd.uniform(*how["bpm"])
    melodies: tuple[tuple[tuple[Sung, ...], ...], ...] = ()
    if piece is not None:
        meter, mode = piece["meter"], piece["mode"]
        chords = tuple(tuple(c - 1 for c in piece[k]) for k in ("chords", "other_chords"))
        melodies = tuple(
            tuple(_read_bar(bar, meter) for bar in piece[k]) for k in ("melody", "other_melody")
        )
        if piece["style"] == style:
            bpm = piece["bpm"] * rnd.uniform(0.97, 1.03)
            riff = instruments()[band["chords"]].get("riff")
            if not how.get("charge"):  # Written fights came out too gentle.
                band |= piece.get("band", {})
                if written := piece.get("drums"):
                    drums = {k: (v,) for k, v in written.items()}
            if (figure := piece.get("figure")) and (riff or not how.get("charge")):
                figures = (tuple(figure), figures[1])
    if instruments()[band["tune"]].get("behind"):  # A bell can't carry a melody.
        band["tune"] = how["band"]["tune"][0]
    kit = how.get("kit") or styles()[style]["kit"]
    return Tune(
        piece["name"] if piece is not None else "",
        style,
        mood,
        bpm,
        meter,
        random.Random(f"{world}/key").randrange(12),
        tuple(modes()[mode]),
        chords,
        melodies,
        world_motif(world, meter),
        band,
        tuple(how["form"]),
        {kit[k]: v for k, v in drums.items()},
        figures,
        how["bass"],
        how["sing"],
        how["space"],
        seed,
        how.get("voice", 1.0),
        bool(how.get("charge")),
        piece,
    )


def compose(tune: Tune, part: int) -> list[Note]:
    """Write down the notes of one part of the tune."""
    part %= len(tune.form)
    kind, meter = tune.form[part], tune.meter
    again = tune.form[:part].count(kind)
    rnd = random.Random(f"{tune.seed}/{part}")
    chords = tune.chords[kind == "other"]
    if kind == "end":
        chords = (*chords[:3], 0)
    notes: list[Note] = []
    for bar, chord in enumerate(chords):
        start, last = bar * meter, kind == "end" and bar == BARS - 1
        tones = _chord(tune, chord)
        if name := tune.band.get("pad"):
            # A drone holds its lowest notes and leaves the harmony to others.
            held = tones[:1] if "middle" in instruments()[name] else tones
            notes += [Note(start, meter * 1.05, t, name, 0.8) for t in _near(held, name, "pad")]
        # The last bar and every second time bring the other figure.
        figure = tune.figures[(again + (kind == "other") + (bar == BARS - 1)) % 2]
        notes += _bass(tune, chord, start, last, figure)
        if last:
            notes += _last_chord(tune, tones, start)
            continue
        notes += _figure(tune, figure, chord, start, rnd)
        for i, (name, patterns) in enumerate(tune.drums.items()):
            if kind == "intro" and i and not tune.charge:
                continue
            # The last bar before the next part is a little different.
            marks = _filled(patterns[(bar == BARS - 1) % len(patterns)], meter)
            tone = instruments()[name]["tone"]
            if instruments()[name].get("tuned"):
                tone = _near([_tone(tune, chord)], name, "bass")[0]
            force, light = (1.3, 0.8) if tune.charge else (1.0, 0.65)
            for j, mark in enumerate(marks):
                if mark == "x":
                    loud = force * (1.0 if j == 0 else light) * rnd.uniform(0.85, 1.05)
                    notes.append(Note(start + j * meter / len(marks), 0.5, tone, name, loud))
    if tune.charge:
        notes += _calls(tune, chords) if kind == "other" else _strikes(tune, chords, kind)
    elif kind != "intro":
        if tune.melodies:
            sung = _written(tune, kind, rnd)
        else:
            sung = _melody(tune, kind, chords, rnd)
        sung = [replace(n, loud=n.loud * tune.voice) for n in sung]
        notes += sung
        if again:  # Another voice joins in, a third below.
            notes += [
                replace(n, tone=_below(tune, n.tone), loud=n.loud * 0.5)
                for n in sung
                if n.beats >= 0.45
            ]
    first, final = _ARCS[kind]
    whole = BARS * meter
    return [replace(n, loud=n.loud * (first + (final - first) * n.at / whole)) for n in notes]


def _below(tune: Tune, tone: int) -> int:
    """Return the tone two steps of the scale below another one."""
    scale = sorted((tune.key + step) % 12 for step in tune.mode)
    lower = [t for t in range(tone - 1, tone - 6, -1) if t % 12 in scale]
    return lower[1]


def _filled(pattern: str, meter: int) -> str:
    """Fit a pattern of eighths or sixteenths to the bar."""
    size = meter * 4 if len(pattern) >= meter * 4 else meter * 2
    return (pattern * 3)[:size]


def _tone(tune: Tune, step: int) -> int:
    """Return the MIDI note of a step of the scale, counted from the key note in octave 0."""
    octave, degree = divmod(step, 7)
    return tune.key + 12 * octave + tune.mode[degree]


def _chord(tune: Tune, degree: int) -> list[int]:
    """Return root, third and fifth. A diminished fifth sounds like a mistake, so it is left out."""
    root, third, fifth = (_tone(tune, degree + i) for i in (0, 2, 4))
    return [root, third, fifth] if fifth - root == 7 else [root, third]


def _near(tones: Sequence[int], name: str, role: str) -> list[int]:
    """Move every tone to the octave nearest to where the instrument plays in this role.

    Chords then change in small steps.
    """
    middle = instruments()[name].get("middle", _MIDDLE[role])
    return sorted(t + 12 * round((middle - t) / 12) for t in tones)


def _spread(tones: Sequence[int], name: str) -> list[int]:
    """Return four rising tones of a chord."""
    near = _near(tones, name, "chords")
    return [*near, *(t + 12 for t in near), *(t + 24 for t in near)][:4]


def _last_chord(tune: Tune, tones: Sequence[int], start: float) -> list[Note]:
    name = tune.band["chords"]
    if instruments()[name].get("riff"):
        tone = _near(tones[:1], name, "chords")[0]
        return [Note(start, tune.meter, tone, name, 0.8)]
    rolled = enumerate(_spread(tones, name))
    return [Note(start + i * 0.12, tune.meter, t, name, 0.8) for i, t in rolled]


def _bass(
    tune: Tune, chord: int, start: float, last: bool, figure: Sequence[int]
) -> list[Note]:
    name, meter = tune.band["bass"], tune.meter
    root = _near([_tone(tune, chord)], name, "bass")[0]
    if last or tune.bass == "long":
        return [Note(start, meter, root, name, 0.8)]
    if tune.bass == "riff":  # The same as the guitar.
        shift = root - _tone(tune, chord)
        size = meter / len(figure)
        return [
            Note(start + i * size, size, _tone(tune, chord + s) + shift, name, 0.75)
            for i, s in enumerate(figure)
            if s >= 0
        ]
    if tune.bass == "walk":
        fifth = root + 7 if len(_chord(tune, chord)) == 3 else root + 12
        return [Note(start, 1.5, root, name, 0.9), Note(start + 2, 1, fifth, name, 0.6)]
    return [
        Note(start + i / 2, 0.42, root + 12 * (i % 8 == 6), name, 0.95 if i % 4 == 0 else 0.6)
        for i in range(meter * 2)
    ]


def _figure(
    tune: Tune, figure: Sequence[int], chord: int, start: float, rnd: random.Random
) -> list[Note]:
    name = tune.band["chords"]
    riff = instruments()[name].get("riff")
    size = 0.25 if len(figure) >= tune.meter * 4 else 0.5
    figure = (*figure, *figure)[: int(tune.meter / size)]
    if sum(which >= 0 for which in figure) <= 2 and not riff:  # Lonely notes come as they like.
        drops = rnd.sample(range(len(figure)), rnd.randint(1, 3))
        figure = [rnd.randrange(4) if i in drops else -1 for i in range(len(figure))]
    ringing = 0.5 if tune.charge else 2.0
    if riff:
        root = _tone(tune, chord)
        shift = _near([root], name, "chords")[0] - root
        tones = [_tone(tune, chord + s) + shift for s in range(8)]
    else:
        tones = _spread(_chord(tune, chord), name)
    out = []
    for i, which in enumerate(figure):
        if which < 0:
            continue
        if riff:  # It rings until the next note.
            after = next((j for j in range(i + 1, len(figure)) if figure[j] >= 0), len(figure))
            ringing = (after - i) * size * 0.92
        strong = i * size % 4 in (0, 1.5, 3) if tune.charge else i == 0
        loud = (0.8 if strong else 0.55) * rnd.uniform(0.8, 1.1)
        out.append(Note(start + i * size, ringing, tones[which % len(tones)], name, loud))
    return out


def _strikes(tune: Tune, chords: Sequence[int], kind: str) -> list[Note]:
    """Let the brass strike bare chords in a rhythm that stays the same through the tune."""
    name = tune.band["tune"]
    if kind == "intro" or instruments()[tune.band["chords"]].get("riff"):
        return []  # A guitar riff is rhythm enough.
    pattern = _STRIKES[tune.seed % len(_STRIKES)]
    out = []
    for bar, chord in enumerate(chords):
        root = _near([_tone(tune, chord)], name, "bass")[0]
        for at in pattern[bar % 2]:
            if at < tune.meter:
                start, held = bar * tune.meter + at, 0.45 if at else 0.9
                out += [
                    Note(start, held, root + up, name, 0.9 if at else 1.0)
                    for up in _bare(tune, chord)
                ]
    return out


def _bare(tune: Tune, chord: int) -> tuple[int, ...]:
    """Return root, fifth and octave as semitones, without a fifth that isn't pure."""
    return (0, 7, 12) if len(_chord(tune, chord)) == 3 else (0, 12)


def _calls(tune: Tune, chords: Sequence[int]) -> list[Note]:
    """Hold one tone for each bar, in octaves: the first of the melody, moved into the chord."""
    name, out = tune.band["tune"], []
    before = instruments()[name].get("middle", _MIDDLE["tune"] - 7) + 5
    for bar, chord in enumerate(chords):
        tones = [t + 12 * o for t in _chord(tune, chord) for o in range(9)]
        wish = before
        if tune.melodies:
            sung = next((s for s, _, _ in tune.melodies[1][bar] if s is not None), 0)
            low = 7 * round((before - tune.key) / 12)
            wish = _tone(tune, low + sung)
            wish += 12 * round((before - wish) / 12)
        tone = min(tones, key=lambda t, wish=wish: abs(t - wish))
        for up, loud in ((0, 0.95), (-12, 0.7)):
            out.append(Note(bar * tune.meter, tune.meter * 0.95, tone + up, name, loud))
    return out


def _written(tune: Tune, kind: str, rnd: random.Random) -> list[Note]:
    """Play a written melody, with other small changes each time."""
    name, notes = tune.band["tune"], []
    # Melodies mostly rise from their key note, so that one lies a little lower.
    middle = instruments()[name].get("middle", _MIDDLE["tune"]) - 5
    base = 7 * round((middle - tune.key) / 12)
    bars = tune.melodies[kind == "other"]
    for bar, sung in enumerate(bars):
        start = float(bar * tune.meter)
        if kind == "end" and bar == BARS - 1:
            sung = ((0, 0, tune.meter * 0.8),)
        for step, shift, beats in sung:
            if step is not None:
                tone = _tone(tune, base + step) + shift
                loud = (0.95 if start.is_integer() else 0.75) * rnd.uniform(0.88, 1.05)
                notes += _sing(start, beats, tone, _tone(tune, base + step + 1), name, loud, rnd)
            start += beats
    return notes


def _sing(
    start: float, beats: float, tone: int, above: int, name: str, loud: float, rnd: random.Random
) -> list[Note]:
    """Return a note of a melody, sometimes with an ornament from the tone above."""
    if beats >= 1 and rnd.random() < 0.12:
        return [
            Note(start, 0.25, above, name, loud * 0.8),
            Note(start + 0.25, beats - 0.3, tone, name, loud),
        ]
    return [Note(start, beats * 0.95, tone, name, loud)]


def _melody(tune: Tune, kind: str, chords: Sequence[int], rnd: random.Random) -> list[Note]:
    """Play the motif over the chords. The other part turns it upside down and starts higher."""
    name, notes = tune.band["tune"], []
    base = 7 * round((instruments()[name].get("middle", _MIDDLE["tune"]) - tune.key) / 12)
    for bar, chord in enumerate(chords):
        start = float(bar * tune.meter)
        if bar == BARS - 1:  # A phrase rests on a tone of the chord.
            near = [(chord + s + 3) % 7 - 3 for s in (0, 2, 4)]
            step = base + min(near, key=abs)
            notes.append(Note(start, tune.meter * 0.8, _tone(tune, step), name, 0.8))
            break
        if bar and rnd.random() > tune.sing:
            continue
        root = (chord + 3) % 7 - 3
        for i, (beats, step) in enumerate(tune.motif[bar % 2]):
            if kind == "other":
                step = 5 - step
            if i == 0:
                step = min((-3, 0, 2, 4, 7), key=lambda s, step=step: abs(s - step))
            at = base + root + step
            loud = (0.95 if i == 0 else 0.75) * rnd.uniform(0.9, 1.05)
            notes += _sing(start, beats, _tone(tune, at), _tone(tune, at + 1), name, loud, rnd)
            start += beats
    return notes
