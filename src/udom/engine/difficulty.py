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


def scale_hit(state: GameState, op: dict[str, Any]) -> dict[str, Any]:
    """Return the ``damage`` op with the difficulty applied.

    Only hits between the hero and others change. Hunger, traps and burns have no source.
    """
    level = current(state)
    source, target, amount = op.get("source"), op.get("target"), op.get("amount")
    if source is None or source == target or state.player_id not in (source, target):
        return op
    factor = level.taken if target == state.player_id else level.dealt
    if factor == 1.0 or isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return op
    if not 0 < amount < float("inf"):
        return op
    scaled = max(1.0, float(int(amount * factor + 0.5)))
    out = {**op, "amount": scaled}
    if op.get("math"):
        note = f" | x{factor:g} {level.name} ={scaled:g}"
        out["math"] = f"{str(op['math'])[: 200 - len(note)]}{note}"
    return out
