"""Let the AI think up tricks of luck for a world, a few at a time, while the hero plays on.

Tricks are needed rarely, so a slow model is fine: what it makes is stored in the world and used
later. Until then, and without an AI, there are the built-in ones.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from udom.engine.luck import (
    EFFECTS,
    MAX_TRICK_NAME,
    MAX_TRICK_TEXT,
    MAX_TRICKS,
    ROLLS,
    TRICKS_KEY,
    clean_tricks,
    made_tricks,
)

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.sound.ai import SoundAI

KIND = "luck_tricks"
FIRST_TURNS = 15
PAUSE_TURNS = 150  # Between two requests. It doubles each time that nothing comes back.
_AT_ONCE = 5
_SHOWN = 20  # So many known tricks are shown to the model.


class TrickMaker:
    """Asks for new tricks from time to time, until the world has enough of them."""

    def __init__(self, ai: SoundAI) -> None:
        self.ai = ai
        self._due: dict[str, int] = {}  # When to ask, by run.
        self._tries: dict[str, int] = {}  # Requests since the last answer, by run.

    def ensure_started(self, state: GameState) -> bool:
        """Ask for tricks if it is time."""
        due = self._due.setdefault(state.run_id, state.turn + FIRST_TURNS)
        if state.turn < due or not self.ai.ready(state):
            return False
        known = made_tricks(state.world_concept)
        if len(known) >= MAX_TRICKS:
            return False
        concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
        sent = self.ai.ask(
            state,
            KIND,
            world=f"{concept.get('name') or 'a dark fantasy'}. "
            f"{concept.get('premise') or ''}",
            count=str(_AT_ONCE),
            rolls="\n".join(f"- `{k}`: {v}" for k, v in ROLLS.items()),
            effects="\n".join(f"- `{k}`: {v}" for k, v in EFFECTS.items()),
            known=", ".join(t["name"] for t in known[-_SHOWN:]) or "none",
            name_limit=str(MAX_TRICK_NAME),
            text_limit=str(MAX_TRICK_TEXT - 20),
        )
        if sent:
            tries = self._tries.get(state.run_id, 0)
            self._tries[state.run_id] = tries + 1
            self._due[state.run_id] = state.turn + PAUSE_TURNS * 2 ** min(tries, 5)
        return sent

    def collect(self, state: GameState) -> int:
        """Store a finished answer in the world and return the number of its tricks."""
        answer = self.ai.take(state, KIND) or {}
        known = made_tricks(state.world_concept)
        fresh = clean_tricks(answer.get("tricks"), [t["name"] for t in known])
        fresh = fresh[: MAX_TRICKS - len(known)]
        if not fresh:
            return 0
        self._tries[state.run_id] = 0
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        state.world_concept[TRICKS_KEY] = [*known, *fresh]
        count = len(fresh)
        what = "a new trick" if count == 1 else f"{count} new tricks"
        names = ", ".join(t["name"] for t in fresh)
        state.add_message(f"Luck has learned {what}, stored as: {names}.", "content")
        return count
