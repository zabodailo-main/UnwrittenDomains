"""Let the AI write the music of a world: its style, and a piece for every mood.

While the hero plays on, it writes more for the mood that runs out of new pieces.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from udom.ai.provider import works_online
from udom.sound import news, shelf
from udom.sound.ai import ROLE, SoundAI
from udom.sound.library import SCORE_KEY, Scene, pieces_of
from udom.sound.music import clean_piece, instruments, modes, moods, styles

if TYPE_CHECKING:
    from udom.engine.game import GameState

KIND = "world_music"
MOST = 140  # Pieces of one world, which are twenty for each mood.
FIRST_TURNS = 5
PAUSE_TURNS = 30  # Between two requests. It doubles each time that nothing comes back.
_LOCAL_PAUSE = 5  # So many times longer if this machine does the work, which slows the GM down.
_AT_ONCE = 3  # Pieces for one mood. The costs hardly depend on their number.
_SHOWN = 12  # So many known pieces of a mood are shown to the model.
_EACH = "Write one piece for each of these seven moods:"
_TOGETHER = (
    "All pieces belong together: let a short motif of 3-5 notes come back in each of them, "
    "slower, faster, turned around or in another mode."
)
_APART = (
    "The player has heard these and wants something new. Yours must differ from them and from "
    "each other in contour, rhythm, chords, mode and tempo:"
)


class Composer:
    """Asks once for the music of a world, and again when the player wants more of it."""

    def __init__(self, ai: SoundAI) -> None:
        self.ai = ai
        self._due: dict[str, int] = {}  # When to ask by itself, by run.
        self._tries: dict[str, int] = {}  # Requests since the last answer, by run.
        self._style = ""  # The style of the last request, if it was fixed.
        self.on_new: Callable[[Sequence[dict[str, Any]]], None] | None = None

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

    def ensure_started(
        self,
        state: GameState,
        scene: Scene,
        style: str = "",
        lacking: Callable[[], str] = str,
    ) -> None:
        """Ask for music if the world has none, or more of it for the mood that is ``lacking``.

        ``style`` is what the player has chosen, if anything.
        """
        due = self._due.setdefault(state.run_id, state.turn + FIRST_TURNS)
        if state.turn < due or not self.ai.ready(state):
            return
        count = len(pieces_of(state))
        if not count:
            self._ask(state, scene, scene.style if _has_style(state) else "")
        elif count < MOST and (mood := lacking()):
            self._ask(state, scene, style or scene.style, mood)

    def request(self, state: GameState, scene: Scene | None, style: str) -> str:
        """Ask for more music because the player wants it, in ``style`` if there is one."""
        if self.ai.pending:
            return "The AI is still at work."
        if stopped := self.ai.stopped():
            return stopped
        if scene is None or not self.ai.ready(state):
            return "The AI is not available now."
        if len(pieces_of(state)) >= MOST:
            return "This world has all the music it can keep."
        self._ask(state, scene, style or (scene.style if _has_style(state) else ""))
        return "The AI composes while you play. It takes about a minute."

    def _ask(self, state: GameState, scene: Scene, style: str, mood: str = "") -> None:
        concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
        named = [n for n, how in instruments().items() if "tone" not in how]
        known = [f"{p.get('name')} ({p.get('mood')})" for p in pieces_of(state)]
        wanted = {mood: moods()[mood]} if mood else moods()
        bond = "\n".join([_APART, *_outlines(state, style, mood)]) if mood else _TOGETHER
        sent = self.ai.ask(
            state,
            KIND,
            world=f"{scene.world}. {concept.get('premise') or ''}",
            tech_era=scene.era,
            tone=scene.tone,
            style=f"Use the style `{style}`." if style else "Choose the one that suits the world.",
            styles="\n".join(f"- `{n}`: {how['like']}" for n, how in styles().items()),
            moods="\n".join(f"- `{n}`: {how['about']}" for n, how in wanted.items()),
            task=f"Write {_AT_ONCE} pieces for this mood:" if mood else _EACH,
            bond=bond,
            modes=", ".join(modes()),
            instruments=", ".join(named),
            known=", ".join(known[-30:]) or "nothing",
        )
        if sent:
            self._style = style
            tries = self._tries.get(state.run_id, 0)
            self._tries[state.run_id] = tries + 1
            pause = PAUSE_TURNS * (1 if works_online(self.ai.provider, ROLE) else _LOCAL_PAUSE)
            self._due[state.run_id] = state.turn + pause * 2 ** min(tries, 6)

    def collect(self, state: GameState) -> int:
        """Store a finished answer in the world and return the number of its pieces."""
        answer = self.ai.take(state, KIND) or {}
        style, found = self._style or answer.get("style"), answer.get("pieces")
        if style not in styles() or not isinstance(found, list):
            return 0
        made = [clean_piece({**p, "style": style}) for p in found if isinstance(p, dict)]
        fresh = _named_apart([p for p in made if p is not None], pieces_of(state))
        if not fresh:
            return 0
        self._tries[state.run_id] = 0
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        # The first answer decides about the style. More music in another one doesn't change it.
        kept = state.world_concept[SCORE_KEY]["style"] if _has_style(state) else style
        pieces = [*pieces_of(state), *fresh][-MOST:]
        state.world_concept[SCORE_KEY] = {"style": kept, "pieces": pieces}
        shelf.add(state.run_id, {"music": {str(i): p for i, p in enumerate(fresh)}})
        news.tell_music(state, fresh)
        if self.on_new is not None:
            self.on_new(fresh)
        return len(fresh)


def delete_piece(state: GameState, piece: Mapping[str, Any]) -> int:
    """Count that the player has deleted a piece. The third time, the world loses it too.

    Returns how often it was deleted.
    """
    times = shelf.strike(state.run_id, piece)
    if times >= shelf.MOST_STRIKES and isinstance(state.world_concept, dict):
        kept = [p for p in pieces_of(state) if clean_piece(p) != piece]
        if len(kept) < len(pieces_of(state)):
            state.world_concept[SCORE_KEY] = {**state.world_concept[SCORE_KEY], "pieces": kept}
    return times


def _outlines(state: GameState, style: str, mood: str) -> list[str]:
    """Return what the model must not write again."""
    pieces = [p for p in pieces_of(state) if p.get("mood") == mood]
    pieces += [p for p in shelf.pieces(style, mood) if p not in pieces]
    return [
        f"- {p['name']}: {p['mode']}, {p['bpm']:g} bpm, chords {p['chords']}, "
        f"melody {' | '.join(p['melody'])}"
        for p in map(clean_piece, pieces[-_SHOWN:])
        if p is not None
    ]


def _named_apart(
    fresh: Sequence[dict[str, Any]], old: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Give every new piece a name of its own. The library keeps one piece for each name."""
    taken = {(p.get("mood"), p.get("name")) for p in old}
    out = []
    for piece in fresh:
        mood, name, number = piece["mood"], piece["name"], 2
        taken |= {(mood, p["name"]) for p in shelf.pieces(piece["style"], mood)}
        while (mood, name) in taken:
            name, number = f"{piece['name'][:36]} {number}", number + 1
        taken.add((mood, name))
        out.append({**piece, "name": name})
    return out


def _has_style(state: GameState) -> bool:
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    score = concept.get(SCORE_KEY)
    return isinstance(score, Mapping) and score.get("style") in styles()
