"""Take orders about the music from the player and the GM."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from udom.config import clean_words
from udom.sound.tape import MOST_WISHES

if TYPE_CHECKING:
    from udom.sound.board import SoundBoard

USAGE = (
    "Music: /music play <words> plays the best find on YouTube, /music mix <words> plays up to "
    f"{MOST_WISHES} of them. /music peace <words> and /music battle <words> set what is always "
    "heard outside of fights and in them; without words, it is the usual music again. "
    "/music next | default | on | off. Without anything, it tells what is playing."
)
_SAME = {
    "default": ("album", "back", "reset", "usual"),
    "next": ("skip", "n"),
    "off": ("stop", "pause"),
    "on": ("resume", "start"),
}


class MusicDesk:
    """Carries out the few orders there are.

    ``switch`` turns the music on or off and says so. ``choose`` remembers the words for
    ``"peace"`` or ``"battle"`` and says so.
    """

    def __init__(
        self,
        board: SoundBoard,
        switch: Callable[[bool], str],
        choose: Callable[[str, str], str],
    ) -> None:
        self._board = board
        self._switch = switch
        self._choose = choose

    def now(self) -> str:
        """Say what is playing, and what the player has set."""
        name = self._board.tune_name()
        playing = f"Now playing: {name}." if name else "No music is playing."
        return f"{playing} {self._board.choices}".strip()

    def command(self, text: str) -> str:
        """Carry out what was typed after ``/music``."""
        what, _, words = text.strip().partition(" ")
        if not what:
            return f"{self.now()}\n{USAGE}"
        return self.obey({"do": what.lower(), "query": words})

    def obey(self, raw: Any) -> str:
        """Carry out an order, which may come from a model, and say what comes of it."""
        order = raw if isinstance(raw, Mapping) else {}
        what = str(order.get("do", ""))
        what = next((name for name, same in _SAME.items() if what in same), what)
        words = clean_words(order.get("query"))
        board = self._board
        if what in ("on", "off"):
            return self._switch(what == "on")
        if what in ("peace", "battle"):
            return self._choose(what, "" if words.lower() in ("default", "usual") else words)
        if what in ("play", "mix"):
            if not words:
                return USAGE
            if not board.tape.available:
                return "That needs the programs mpv and yt-dlp, which were not found here."
            if not board.loudness("music"):
                return "The music is off. Turn on the sound and the music first (v)."
            board.tape.wish(words, MOST_WISHES if what == "mix" else 1)
            return f'Looking for "{words}". It starts in a few seconds.'
        if what == "next":
            board.next_tune()
            return "Another tune follows."
        if what == "default":
            board.tape.forget_wishes()
            return "The game chooses the music again."
        return USAGE
