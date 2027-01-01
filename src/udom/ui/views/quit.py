"""The question before the game ends without a save."""

from __future__ import annotations

from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key

_LINES = (
    ("Quit without saving? [y/N]", "white"),
    ("", "white"),
    ("All progress since your last save will be lost.", "red"),
    ("S on the map saves and quits.", "grey"),
)


def _render(screen: Screen, tick: int) -> None:
    box = render_fairy_frame(
        screen,
        "Quit",
        tick=tick,
        motif="portal",
        accent="red",
        footer="[y] quit without saving  [any other key] play on",
    )
    box = box.centered(max(len(text) for text, _ in _LINES), len(_LINES))
    for y, (text, color) in enumerate(_LINES, box.top):
        screen.put(box.left, y, text[: box.width], color, bold=color == "white")
    screen.refresh()


def confirm_quit(screen: Screen) -> bool:
    """Ask whether to quit without saving. Only ``y`` means yes."""
    tick = 0
    while True:
        try:
            key, tick = wait_animated_key(screen, lambda t: _render(screen, t), start_tick=tick)
        except EOFError:
            return True  # Nobody is left to answer.
        if key not in ("SCROLL_UP", "SCROLL_DOWN"):
            return key in ("y", "Y")
