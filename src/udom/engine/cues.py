"""Moments of the game that somebody may want to hear about.

The rules of play report them here and know nothing about sound. Without a listener, as in tests
and simulations, nothing happens.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

Listener = Callable[["GameState", str, "Entity | None"], None]

_listener: Listener | None = None
_reader: Callable[[GameState, str], None] | None = None


def listen(listener: Listener | None) -> None:
    """Report every cue to ``listener`` from now on, or to nobody."""
    global _listener
    _listener = listener


def cue(state: GameState, name: str, who: Entity | None = None) -> None:
    """Report that ``name`` has happened, to or because of ``who``."""
    if _listener is not None:
        _listener(state, name, who)


def listen_to_gm(reader: Callable[[GameState, str], None] | None) -> None:
    """Give ``reader`` what the GM says aloud from now on, or nobody."""
    global _reader
    _reader = reader


def gm_says(state: GameState, text: str) -> None:
    """Report words of the GM that are worth hearing. May come from any thread."""
    if _reader is not None and text:
        _reader(state, text)
