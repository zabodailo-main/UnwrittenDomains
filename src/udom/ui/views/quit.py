"""The question before the game ends without a save, or before it has begun."""

from __future__ import annotations

from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key

Lines = tuple[tuple[str, str], ...]

_LINES: Lines = (
    ("Quit without saving? [y/N]", "white"),
    ("", "white"),
    ("All progress since your last save will be lost.", "red"),
    ("S on the map saves and quits.", "grey"),
)
QUIT_HINT = "[Q] quit"
_NOTHING_LOST = "No game has begun yet, so nothing is lost."


class LeaveGame(Exception):
    """The player quits while a game is still being created."""


def _render(screen: Screen, tick: int, lines: Lines, yes: str) -> None:
    box = render_fairy_frame(
        screen,
        "Quit",
        tick=tick,
        motif="portal",
        accent="red",
        footer=f"[y] {yes}  [any other key] go on",
    )
    box = box.centered(max(len(text) for text, _ in lines), len(lines))
    for y, (text, color) in enumerate(lines, box.top):
        screen.put(box.left, y, text[: box.width], color, bold=color == "white")
    screen.refresh()


def confirm_quit(
    screen: Screen, lines: Lines = _LINES, yes: str = "quit without saving"
) -> bool:
    """Ask whether to quit without saving. Only ``y`` means yes."""
    tick = 0
    while True:
        try:
            key, tick = wait_animated_key(
                screen, lambda t: _render(screen, t, lines, yes), start_tick=tick
            )
        except EOFError:
            return True  # Nobody is left to answer.
        if key not in ("SCROLL_UP", "SCROLL_DOWN"):
            return key in ("y", "Y")


def ask_to_leave(screen: Screen, loss: str = "") -> None:
    """Ask whether to quit before the game has begun, and raise ``LeaveGame`` on a yes."""
    lines = (
        ("Quit the game? [y/N]", "white"),
        ("", "white"),
        (loss or _NOTHING_LOST, "red" if loss else "grey"),
    )
    if confirm_quit(screen, lines, "quit"):
        raise LeaveGame
