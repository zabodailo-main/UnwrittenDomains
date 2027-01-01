"""Which sound belongs to an event, a creature or a place."""

from __future__ import annotations

import json
import re
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.rules.api import chebyshev
from udom.rules.content import infer_tech_era
from udom.sound import shelf
from udom.sound.folk import ERAS, folk_sounds
from udom.sound.music import style_of, styles
from udom.sound.synth import NO_ECHO, Echo, clean_sound, clean_voice

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

VOICES_KEY = "voices"  # Where a world keeps the voices that the AI made for it.
# What a sound makes players think of, as judged by models that listened to it.
FLAVORS = ("technological", "epic", "heroic", "awkward", "eerie", "peaceful")
MADE_KEY = "sounds"  # Where a world keeps the sounds of places that the AI made for it.
SCORE_KEY = "music"  # Where a world keeps its style and the pieces that the AI wrote for it.
_TECH_ERAS = ("modern", "scifi", "mixed")
# What suits the mood of a world, and is heard more often in it.
_LIKED = {
    "whimsical": ("awkward", "peaceful"),
    "heroic": ("heroic", "epic"),
    "grim": ("eerie",),
}
_AROUND = 7  # How far the hero hears the land.
_LAND = {
    "forest": "forest",
    "swamp": "swamp",
    "hills": "mountains",
    "mountain": "mountains",
    "sand": "desert",
    "water": "shore",
    "grass": "field",
}
_FAR = 20  # Walls beyond this give no echo.
_FAINT = 0.08  # Land with a smaller share isn't heard.
# A few of these tiles are heard as much as a lot of grass.
_WEIGHT = {"water": 3.0, "mountain": 2.0, "swamp": 2.0, "forest": 1.5}
_CITY_WORDS = ("city", "capital", "metropolis", "citadel", "burg", "grad", "polis")
_GREAT = ("dragon", "wyrm", "behemoth", "titan", "leviathan", "colossus", "drake", "kraken")

# Creatures that aren't quite of this world have a long echo, whatever kind they are.
_EERIE = re.compile(
    r"\b(ghost|ghoul|phantom|spect(er|re)|spectral|wraith|shade|shadow|spirit|apparition"
    r"|banshee|poltergeist|revenant|haunt|haunted|lich|wisp)s?\b",
    re.IGNORECASE,
)
_EERIE_ECHO = {"delay": (0.46, 0.68, 0.55), "thin_hz": 350.0}


@cache
def builtin(name: str) -> dict[str, Any]:
    """Return a file of the sounds that come with the game."""
    return json.loads((Path(__file__).parent / f"{name}.json").read_text(encoding="utf-8"))


def event_sounds() -> dict[str, dict[str, Any]]:
    """Return the sound of every event."""
    return builtin("events")


def event_takes(name: str) -> list[dict[str, Any]]:
    """Return the different sounds of an event. Each changes some values of the first one."""
    first = event_sounds()[name]
    return [first, *({**first, **take} for take in first.get("takes", ()))]


def place_names() -> list[str]:
    """Return the kinds of places."""
    return list(builtin("places"))


def place_sounds(place: str) -> dict[str, dict[str, Any]]:
    """Return the ten sounds of a kind of place."""
    return builtin("places")[place]["sounds"]


def place_echo(place: str) -> Echo:
    """Return the echo of a kind of place. Open land has none."""
    gap, back, wet = builtin("places")[place]["delay"]
    return gap, back, wet


@dataclass(frozen=True, slots=True)
class Scene:
    """What can be heard where the hero stands."""

    place: str
    lands: Mapping[str, float]  # How much of what is heard comes from each kind of land.
    echo: Echo = NO_ECHO
    walls: str = "none near"
    era: str = "medieval"
    liked: tuple[str, ...] = ()
    made: Mapping[str, Any] = field(default_factory=dict)  # By the AI, not cleaned yet.
    folk: bool = False  # Whether people of an old world live here, with their cattle.
    world: str = ""
    tone: str = "heroic"
    style: str = "folk"  # Of the music.
    pieces: tuple[Mapping[str, Any], ...] = ()  # Of music by the AI, not cleaned yet.


def scene_of(state: GameState, rules_def: Mapping[str, Any]) -> Scene:
    """Return what the hero can hear: the land around, the echo of the walls, the world's mood."""
    lands = lands_of(state)
    place = max(lands, key=lambda k: lands[k])
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    share, dist = _walls(state, rules_def)
    made = concept.get(MADE_KEY)
    era = infer_tech_era(dict(concept))
    level = state.current_level()
    lived_in = level.kind == "town" and any(
        who.faction == "peaceful" for who in state.entities.actors_on(level.id)
    )
    return Scene(
        place,
        lands,
        _echo_between(place_echo(place), share, dist),
        f"on {share:.0%} of the sides, {dist:.0f} steps away" if share else "none near",
        era,
        _LIKED.get(str(concept.get("tone") or "").lower(), ()),
        made if isinstance(made, Mapping) else {},
        lived_in and era in ERAS,
        world_name(state),
        str(concept.get("tone") or "heroic").lower(),
        world_style(state, era),
        tuple(pieces_of(state)),
    )


def world_name(state: GameState) -> str:
    """Return the name that decides about key and motif of the music."""
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    return str(concept.get("name") or state.world_name)


def _score(state: GameState) -> Mapping[str, Any]:
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    found = concept.get(SCORE_KEY)
    return found if isinstance(found, Mapping) else {}


def world_style(state: GameState, era: str) -> str:
    """Return the style of music that suits the world: the AI's choice, or else a guess."""
    chosen = _score(state).get("style")
    if isinstance(chosen, str) and chosen in styles():
        return chosen
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    return style_of(world_name(state), str(concept.get("premise") or ""), era)


def pieces_of(state: GameState) -> list[dict[str, Any]]:
    """Return the pieces of music that the AI wrote for this world."""
    found = _score(state).get("pieces")
    return [p for p in found if isinstance(p, dict)] if isinstance(found, list) else []


def _walls(state: GameState, rules_def: Mapping[str, Any]) -> tuple[float, float]:
    """Return on how many sides something stops the sound, and how far away on average."""
    level, hero = state.current_level(), state.player()
    if hero.pos is None:
        return 0.0, 0.0
    solid = {t["id"] for t in rules_def.get("terrain", ()) if not t.get("transparent", True)}
    hits = []
    for dx, dy in ((x, y) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y):
        for dist in range(1, _FAR + 1):
            x, y = hero.pos[1] + dx * dist, hero.pos[2] + dy * dist
            if not level.in_bounds(x, y):
                break
            if level.tile_at(x, y) in solid:
                hits.append(dist)
                break
    return len(hits) / 8, sum(hits) / len(hits) if hits else 0.0


def _echo_between(usual: Echo, share: float, dist: float) -> Echo:
    """Fit the echo of a kind of place to the walls: far ones answer late, few ones softly."""
    gap, back, wet = usual
    if not gap:
        return NO_ECHO
    late = 0.6 + min(1.0, dist / 12) if share else 1.0
    strong = 0.35 + 0.65 * share
    return gap * late, max(0.1, back * strong), wet * strong


def sound_choices(scene: Scene, place: str) -> dict[str, float]:
    """Return the names of the sounds that suit the scene, and how often each should come."""
    pool = {**shelf.sounds(place), **place_sounds(place), **_made(scene.made, place)}
    modern = scene.era in _TECH_ERAS
    out: dict[str, float] = {}
    for name, recipe in pool.items():
        flavors = recipe.get("flavors") or ()
        if "technological" not in flavors:
            out[name] = 2.0 if any(f in scene.liked for f in flavors) else 1.0
        elif modern:
            out[name] = 2.0
    if scene.folk:
        out |= {name: float(r["in"][place]) for name, r in folk_sounds(place).items()}
    return out


def sound_in(scene: Scene, place: str, name: str) -> dict[str, Any]:
    """Return the recipe of one of the ``sound_choices``."""
    if scene.folk and name in folk_sounds(place):
        return folk_sounds(place)[name]
    made = clean_sound(_made(scene.made, place).get(name))
    own = made or place_sounds(place).get(name) or shelf.sounds(place).get(name)
    return own or next(iter(place_sounds(place).values()))


def _made(made: Mapping[str, Any], place: str) -> dict[str, Any]:
    found = made.get(place)
    if not isinstance(found, Mapping):
        return {}
    return {str(k): v for k, v in found.items() if isinstance(v, Mapping)}


def made_sounds(state: GameState, place: str) -> dict[str, Any]:
    """Return the sounds that the AI made for a kind of place in this world."""
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    made = concept.get(MADE_KEY)
    return _made(made, place) if isinstance(made, Mapping) else {}


def lands_of(state: GameState) -> dict[str, float]:
    """Return the kinds of places the hero hears, with the share of each."""
    level, hero = state.current_level(), state.player()
    if hero.pos is None:
        return {"field": 1.0}
    near = _tiles_around(level, hero.pos[1], hero.pos[2])
    if any(tid == "altar" and dist <= 3 for tid, dist in near):
        return {"shrine": 1.0}
    if level.kind == "town":
        name = level.name.lower()
        big = any(w in name for w in _CITY_WORDS) or _pick(level.id + name, 3) == 0
        return {"city" if big else "town": 1.0}
    if level.kind != "overworld_chunk":
        caves = sum(tid.startswith("cave_") for tid, _ in near)
        return {"cave" if caves * 2 > len(near) else "dungeon": 1.0}
    score: dict[str, float] = {}
    for tid, dist in near:
        if land := _LAND.get(tid):
            nearness = 1 - dist / (2 * _AROUND)
            score[land] = score.get(land, 0.0) + _WEIGHT.get(tid, 1.0) * nearness
    # Grassland is a field in one region and steppe in the next.
    if "field" in score and _pick(level.id, 2):
        score["steppe"] = score.pop("field")
    whole = sum(score.values())
    heard = {land: s for land, s in score.items() if s >= whole * _FAINT}
    whole = sum(heard.values())
    return {land: s / whole for land, s in heard.items()} or {"field": 1.0}


def _tiles_around(level: Level, x: int, y: int) -> list[tuple[str, int]]:
    return [
        (level.tile_at(tx, ty), chebyshev((x, y), (tx, ty)))
        for ty in range(max(0, y - _AROUND), min(level.height, y + _AROUND + 1))
        for tx in range(max(0, x - _AROUND), min(level.width, x + _AROUND + 1))
    ]


def _pick(text: str, count: int) -> int:
    """Return a number below ``count`` that is always the same for a text."""
    return zlib.crc32(text.encode()) % count


def builtin_voice(template_id: str, name: str, tags: Sequence[str]) -> dict[str, Any]:
    """Return a voice of the family that a creature belongs to, always the same one."""
    families = builtin("creatures")
    great = any(w in name.lower() for w in _GREAT)
    kind = "great" if great else next((t for t in tags if t in families), "other")
    family = list(families[kind].values())
    base = family[_pick(template_id, len(family))]
    # Relatives sound alike, but not the same.
    bend = 0.85 + _pick(template_id + "/pitch", 31) / 100
    return {**base, "pitch": [hz * bend for hz in base["pitch"]]}


def voice_of(
    state: GameState,
    template_id: str,
    name: str,
    tags: Sequence[str] = (),
) -> dict[str, Any]:
    """Return the voice of a creature: one the AI made for this world, or a built-in one."""
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    made = concept.get(VOICES_KEY)
    own = clean_voice(made.get(template_id)) if isinstance(made, Mapping) else None
    voice = own or builtin_voice(template_id, name, tags)
    eerie = "spirit" in tags or _EERIE.search(name)
    return {**voice, **_EERIE_ECHO} if eerie else voice
