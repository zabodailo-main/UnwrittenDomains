"""Let the AI write the music of a world: its style, and a piece for every mood."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from udom.sound import shelf
from udom.sound.ai import SoundAI
from udom.sound.library import SCORE_KEY, Scene, pieces_of
from udom.sound.music import clean_piece, instruments, modes, moods, styles

if TYPE_CHECKING:
    from udom.engine.game import GameState

KIND = "world_music"
MOST = 70  # Pieces of one world, which are ten for each mood.
FIRST_TURNS = 5


class Composer:
    """Asks once for the music of a world, and again when the player wants more of it."""

    def __init__(self, ai: SoundAI) -> None:
        self.ai = ai
        self._due: dict[str, int] = {}  # When to ask by itself, by run.
        self._asked: set[str] = set()

    @property
    def pending(self) -> bool:
        """Whether the model is composing."""
        return self.ai.pending and self.ai.kind == KIND

    def label(self, state: GameState) -> str:
        """Say how much music the AI has written for this world."""
        if self.pending:
            return "the AI is composing"
        count = len(pieces_of(state))
        return f"{count} piece{'s' * (count != 1)} by the AI" if count else "built in"

    def ensure_started(self, state: GameState, scene: Scene) -> None:
        """Ask for music if the world has none, at most once per session."""
        due = self._due.setdefault(state.run_id, state.turn + FIRST_TURNS)
        if state.turn >= due and state.run_id not in self._asked and not pieces_of(state):
            self._ask(state, scene, scene.style if _has_style(state) else "")

    def request(self, state: GameState, scene: Scene | None, style: str) -> str:
        """Ask for more music because the player wants it, in ``style`` if there is one."""
        if self.ai.pending:
            return "The AI is still at work."
        if scene is None or not self.ai.ready(state):
            return "The AI is not available now."
        if len(pieces_of(state)) >= MOST:
            return "This world has all the music it can keep."
        self._ask(state, scene, style or (scene.style if _has_style(state) else ""))
        return "The AI composes while you play. It takes about a minute."

    def _ask(self, state: GameState, scene: Scene, style: str) -> None:
        concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
        named = [n for n, how in instruments().items() if "tone" not in how]
        known = [f"{p.get('name')} ({p.get('mood')})" for p in pieces_of(state)]
        sent = self.ai.ask(
            state,
            KIND,
            world=f"{scene.world}. {concept.get('premise') or ''}",
            tech_era=scene.era,
            tone=scene.tone,
            style=f"Use the style `{style}`." if style else "Choose the one that suits the world.",
            styles="\n".join(f"- `{n}`: {how['like']}" for n, how in styles().items()),
            moods="\n".join(f"- `{n}`: {how['about']}" for n, how in moods().items()),
            modes=", ".join(modes()),
            instruments=", ".join(named),
            known=", ".join(known[-30:]) or "nothing",
        )
        if sent:
            self._asked.add(state.run_id)

    def collect(self, state: GameState) -> int:
        """Store a finished answer in the world and return the number of its pieces."""
        answer = self.ai.take(state, KIND) or {}
        style, found = answer.get("style"), answer.get("pieces")
        if style not in styles() or not isinstance(found, list):
            return 0
        made = [clean_piece({**p, "style": style}) for p in found if isinstance(p, dict)]
        fresh = [p for p in made if p is not None]
        if not fresh:
            return 0
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        # The first answer decides about the style. More music in another one doesn't change it.
        kept = state.world_concept[SCORE_KEY]["style"] if _has_style(state) else style
        pieces = [*pieces_of(state), *fresh][-MOST:]
        state.world_concept[SCORE_KEY] = {"style": kept, "pieces": pieces}
        shelf.add(state.run_id, {"music": {str(i): p for i, p in enumerate(fresh)}})
        return len(fresh)


def _has_style(state: GameState) -> bool:
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    score = concept.get(SCORE_KEY)
    return isinstance(score, Mapping) and score.get("style") in styles()
