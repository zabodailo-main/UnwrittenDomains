"""The era and technology a picture belongs to, so that no miner's hard hat becomes a fur helm.

A picture's own words count first, then the world it was drawn for. Animals, food and landscapes
look the same everywhere unless their words say otherwise.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from udom.gm.picture_files import words_of

FANTASY, CLOCKWORK, MODERN, NUCLEAR, SCIFI = "fantasy", "clockwork", "modern", "nuclear", "scifi"
ANY = "any"  # It fits everywhere.
SETTINGS = (FANTASY, CLOCKWORK, MODERN, NUCLEAR, SCIFI)

# One of these words is enough to place a picture.
_CLEAR = {
    FANTASY: (
        "goblin hobgoblin orc elf elves dwarf dwarven halfling hobbit kobold ogre troll dragon "
        "wyvern wyrm knight paladin wizard sorcerer sorceress warlock witch druid necromancer "
        "lich chainmail mithril longsword broadsword greatsword claymore longbow trebuchet "
        "castle enchanted sorcery rune runic squire minstrel tavern dwemer telvanni daedra "
        "daedric dremora dunmer ordinator netch guar kwama kagouti ashlander atronach tribunal "
        "nord colovian"
    ),
    CLOCKWORK: (
        "clockwork mainspring escapement pendulum cog cogs steampunk zeppelin boiler furnace "
        "stoker winding automaton orrery chimney piston flue cuckoo"
    ),
    MODERN: (
        "hardhat welder hoodie jeans sneaker sneakers sunglasses smartphone laptop computer "
        "television telephone cellphone skateboard motorcycle helicopter kevlar polymer subway "
        "skyscraper taxi suv policeman detective baseball zipper nylon plastic neon diner "
        "jukebox toaster janitor dockyard forklift tire tires headlamp microphone camera"
    ),
    NUCLEAR: (
        "nuclear atomic radiation irradiated radioactive reactor wasteland fallout geiger "
        "dosimeter hazmat isotope radium uranium plutonium stimpak nuka vault-tec bottlecap "
        "bottlecaps radroach postapocalyptic scavver chelation"
    ),
    SCIFI: (
        "laser plasma starship spaceship spacesuit android cyborg cybernetic hologram "
        "holographic replicant nanotech exosuit jetpack orbital interstellar astronaut "
        "hyperspace drone servobot robot cryo railgun phaser synth"
    ),
}
# These lean one way, but a fantasy world has brass too. They only count for a whole world.
_HINTS = {
    FANTASY: (
        "cantor bishop prelate chanter coral "
        "sword helm robe cloak magic spell spells altar shrine wraith wight spirit priest oath "
        "tower crypt sanctuary cathedral hymn reliquary moons sacred leviathan medieval bow "
        "quiver"
    ),
    CLOCKWORK: (
        "brass gear gears spring springs clock clocks chime coil steam rivet riveted coal soot "
        "valve porcelain"
    ),
    MODERN: (
        "rubber concrete rifle pistol shotgun cartridge denim canvas duct"
    ),
    NUCLEAR: (
        "mutant glowing scrap rebar bunker shelter mutated ghoul ghouls toxic hazard gasmask "
        "salvaged vault rads"
    ),
    SCIFI: (
        "alloy chrome energy battery optics servo console circuit relay fusion pulse"
    ),
}
_ERAS = {
    "medieval": FANTASY,
    "blackpowder": CLOCKWORK,
    "modern": MODERN,
    "scifi": SCIFI,
}
_WORDS = {w: (s, 3) for s, words in _CLEAR.items() for w in words.split()} | {
    w: (s, 1) for s, words in _HINTS.items() for w in words.split()
}
_ERA_WEIGHT = 12
# One "brass" or "vault" proves nothing.
_PICTURE_PROOF, _WORLD_PROOF = 2, 6
# Retro-atomic worlds have both hazmat suits and plain jeans, or robots.
_NEAR = ({MODERN, NUCLEAR}, {NUCLEAR, SCIFI})
_TIMELESS_FOLDERS = frozenset(
    "rats dogs wolves cats bears horses monkeys goats boars birds bats snakes lizards frogs fish "
    "slimes beetles spiders wasps scorpions ants beasts mushrooms flowers food gems caves forests "
    "mountains".split()
)
_TIMELESS = frozenset("crate barrel chest door stairs campfire lava water".split())
_PHRASES = (
    (re.compile(r"\b(?:hard hat|safety helmet|gas mask)\b", re.IGNORECASE), MODERN),
    (re.compile(r"\bdiving[- ]helm", re.IGNORECASE), CLOCKWORK),
)


def _votes(text: str, *, clear_only: bool = False) -> Counter[str]:
    votes: Counter[str] = Counter()
    for word in set(words_of(text)):
        setting, weight = _WORDS.get(word) or _WORDS.get(word.removesuffix("s")) or ("", 0)
        if weight > 1 or (weight and not clear_only):
            votes[setting] += weight
    for phrase, setting in _PHRASES:
        if phrase.search(text):
            votes[setting] += 3
    return votes


def _winner(votes: Counter[str]) -> str:
    """Return the setting with the most votes, or nothing if two have the same number."""
    ranked = votes.most_common(2)
    if not ranked or (len(ranked) == 2 and ranked[0][1] == ranked[1][1]):
        return ""
    return ranked[0][0]


def text_of(about: Mapping[str, Any]) -> str:
    return f"{about.get('name') or ''} {about.get('desc') or ''}"


def setting_of_world(texts: Iterable[str], era: str = "") -> str:
    """Return the setting that most of a world's texts speak of, or an empty string."""
    votes: Counter[str] = Counter()
    for text in texts:
        votes.update(_votes(text))
    known = _ERAS.get(era.strip().lower())
    if known:
        votes[known] += _ERA_WEIGHT
        if known == MODERN and votes[NUCLEAR] >= _ERA_WEIGHT / 2:
            return NUCLEAR  # The list of eras has none for the time after the bombs.
    return _winner(votes) if votes.total() >= _WORLD_PROOF else ""


def setting_of_picture(about: Mapping[str, Any], folder: str, world_setting: str) -> str:
    """Return one of ``SETTINGS``, ``ANY``, or an empty string if nothing is known."""
    own = _winner(_votes(text_of(about), clear_only=True))
    if own:
        return own
    if folder in _TIMELESS_FOLDERS or not _TIMELESS.isdisjoint(words_of(str(about["name"]))):
        return ANY
    if world_setting:
        return world_setting
    # Plain swords and helms are in many worlds, so they are no proof of a fantasy one.
    votes = _votes(text_of(about))
    plain = votes.pop(FANTASY, 0)
    guess, count = next(iter(votes.most_common(1)), ("", 0))
    return guess if count >= max(plain, _PICTURE_PROOF) else ""


def closeness(picture: str, world: str) -> int:
    """Return 2 for a sure fit, 1 if they may go together, and 0 if they clash."""
    if not world:
        return 1
    if picture in (world, ANY):
        return 2
    if not picture or {picture, world} in _NEAR:
        return 1
    return 0
