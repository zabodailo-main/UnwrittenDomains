"""Tell in the log what the AI has added to the sounds and the music."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from udom.engine.game import GameState

_MOST_NAMES = 10


def tell_sounds(state: GameState, place: str, names: Iterable[str]) -> None:
    """Announce new sounds of a kind of place."""
    _tell(state, "Added {} new sound{}", f"for the place {place}", list(names))


def tell_voices(state: GameState, names: Iterable[str]) -> None:
    """Announce the voices of creatures."""
    _tell(state, "Added {} new creature voice{}", "", list(names))


def tell_music(state: GameState, pieces: Sequence[dict[str, Any]]) -> None:
    """Announce pieces of music, with their moods."""
    what = "Composed {} new music theme{}"
    moods = {p["mood"] for p in pieces}
    if len(moods) == 1:
        _tell(state, what, f"for the mood {moods.pop()}", [p["name"] for p in pieces])
    else:
        _tell(state, what, "", [f"{p['name']} ({p['mood']})" for p in pieces])


def _tell(state: GameState, what: str, where: str, names: list[str]) -> None:
    if not names:
        return
    count = len(names)
    made = what.format("a" if count == 1 else count, "s" * (count != 1))
    shown = ", ".join(names[:_MOST_NAMES])
    more = f" and {count - _MOST_NAMES} more" if count > _MOST_NAMES else ""
    text = " ".join(p for p in (made, where) if p)
    state.add_message(f"{text}, stored as: {shown}{more}.", "content")
