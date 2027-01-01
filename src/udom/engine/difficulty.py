"""How hard the fights are. It is applied to each hit, so it can change at any time."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from udom.engine.game import GameState


@dataclass(frozen=True)
class Difficulty:
    """``taken`` scales the hits of others on the hero, ``dealt`` those of the hero."""

    id: str
    taken: float
    dealt: float
    summary: str

    @property
    def name(self) -> str:
        return self.id.title()


DIFFICULTIES: tuple[Difficulty, ...] = (
    Difficulty("whimsical", 1.0, 1.0, "normal fights"),
    Difficulty("heroic", 1.5, 0.75, "enemies hit 50% harder, you hit 25% weaker"),
    Difficulty("grim", 2.0, 0.6, "enemies hit twice as hard, you hit 40% weaker"),
)
_BY_ID = {d.id: d for d in DIFFICULTIES}

# Above this level the world gets deadlier with every level, and fights no longer get easier.
LAST_CALM_LEVEL = 30
_TAKEN_PER_LEVEL = 1.3
_DEALT_PER_LEVEL = 1.1
# A hit costs at least this share of the full health, times the growth of the hits.
_LEAST_SHARE = 0.015
_WORTHY_PART = 3  # Creatures need this part of the hero's level as danger to give experience.

_LEVEL = r"(whims\w*|whyms\w*|heroic|grim)"
_CHANGE = re.compile(r"\b(chang|set|switch|mak|put|turn|rais|lower|increas|decreas|start)\w*\b")
_ASKS = re.compile(r"^\W*(what|how|why|which|when|is|are|does|did|should)\b")


def current(state: GameState) -> Difficulty:
    """Return the difficulty of this game. Games from before it existed keep their balance."""
    return _BY_ID.get(str(state.world_concept.get("difficulty", "")), DIFFICULTIES[0])


def find(word: str) -> Difficulty | None:
    """Return the difficulty that ``word`` names, also if "whimsical" is misspelled."""
    low = word.strip().lower()
    return DIFFICULTIES[0] if low.startswith(("whims", "whyms")) else _BY_ID.get(low)


def concept_with(concept: Mapping[str, Any], level: str) -> dict[str, Any]:
    """Return a copy of ``concept`` whose fights and stories have that difficulty."""
    return {**concept, "tone": level, "difficulty": level}


def change(state: GameState, word: str) -> str:
    """Set the difficulty, and tell what it does. An empty or unknown ``word`` only tells."""
    now = current(state)
    wanted = find(word)
    if wanted is None:
        lines = [f"  {d.id}: {d.summary}" for d in DIFFICULTIES]
        return "\n".join(
            [f"Difficulty: {now.name}. Change it with /difficulty <name>:", *lines]
        )
    if wanted is now and state.world_concept.get("tone") == wanted.id:
        return f"Difficulty is already {now.name}: {now.summary}."
    state.world_concept = concept_with(state.world_concept, wanted.id)
    text = f"Difficulty is now {wanted.name}: {wanted.summary}."
    state.add_message(text, "important")
    return f"{text} It counts from the next hit, and the stories follow the new tone."


def asked_for(text: str) -> str:
    """Return the difficulty that a plain sentence orders, or ``""``."""
    low = text.lower()
    if "difficult" not in low or not _CHANGE.search(low) or _ASKS.search(low):
        return ""
    named = re.findall(rf"\bto (?:the )?{_LEVEL}\b", low) or re.findall(rf"\b{_LEVEL}\b", low)
    levels = {d.id for d in map(find, named) if d is not None}
    return levels.pop() if len(levels) == 1 else ""


def doom(level: int) -> tuple[float, float]:
    """Return by how much enemies hit harder, and the hero weaker, at ``level``."""
    steps = max(0, level - LAST_CALM_LEVEL)
    return _TAKEN_PER_LEVEL**steps, _DEALT_PER_LEVEL**-steps


def least_hit(level: int) -> float:
    """Return the share of the hero's full health that every hit costs at least."""
    return _LEAST_SHARE * doom(level)[0] if level > LAST_CALM_LEVEL else 0.0


def teaches(level: int, danger: float) -> bool:
    """Whether a hero of ``level`` gets experience for a creature of that danger."""
    return level <= LAST_CALM_LEVEL or danger * _WORTHY_PART >= level


def doom_words(level: int) -> str:
    """Tell a hero who just reached ``level`` how deadly the world is now, or ``""``."""
    if level <= LAST_CALM_LEVEL:
        return ""
    taken, dealt = doom(level)
    weakest = -(-level // _WORTHY_PART)
    return (
        f"The world turns against you: enemies hit {taken:.1f} times as hard and take at least "
        f"{least_hit(level):.0%} of your full health, and you hit {1 - dealt:.0%} weaker. "
        f"Creatures below danger {weakest} teach you nothing any more."
    )


def scale_hit(state: GameState, op: dict[str, Any]) -> dict[str, Any]:
    """Return the ``damage`` op with the difficulty and the hero's level applied.

    Only hits between the hero and others change. Hunger, traps and burns have no source, and a
    ``deadly`` hit takes all the life there is.
    """
    level = current(state)
    source, target, amount = op.get("source"), op.get("target"), op.get("amount")
    if op.get("deadly") or source is None or source == target:
        return op
    if state.player_id not in (source, target):
        return op
    hurt = target == state.player_id
    stats = state.player().stats
    hero_level = int(stats.get("level", 1))
    grown = doom(hero_level)[0 if hurt else 1]
    factor = (level.taken if hurt else level.dealt) * grown
    if factor == 1.0 or isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return op
    if not 0 < amount < float("inf"):
        return op
    least = float(stats.get("hp_max", 0)) * least_hit(hero_level) if hurt else 0.0
    scaled = max(1.0, float(int(max(amount * factor, least) + 0.5)))
    out = {**op, "amount": scaled}
    if op.get("math"):
        why = level.name if grown == 1.0 else f"{level.name}, level {hero_level}"
        floor = " (minimum)" if least > amount * factor else ""
        note = f" | x{factor:.3g} {why} ={scaled:g}{floor}"
        out["math"] = f"{str(op['math'])[: 200 - len(note)]}{note}"
    return out
