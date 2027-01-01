"""Menus of the start screens, with the rows and controls of the inventory."""

from __future__ import annotations

from collections.abc import Sequence

from udom.ui.keymap import menu_key
from udom.ui.screen import Screen
from udom.ui.views.frame import FrameBox, render_fairy_frame, wait_animated_key
from udom.ui.views.quit import QUIT_HINT, ask_to_leave
from udom.ui.views.status import format_hint_bar

INDENT = 2


def put_choice(
    screen: Screen, box: FrameBox, y: int, text: str, color: str, here: bool, tick: int
) -> None:
    """Draw a menu row like the inventory does, with a moving mark on the chosen one."""
    screen.put(box.left + INDENT, y, text[: box.width - INDENT], color, bold=here)
    if here:
        screen.put(box.left + INDENT - 1, y, ">*"[tick % 2], "yellow", bold=True)


def move_cursor(key: str, cursor: int, count: int) -> int | None:
    """Return the new cursor for a key that moves it, or ``None`` for any other key."""
    if key in ("DOWN", "SCROLL_DOWN"):
        return min(count - 1, cursor + 1)
    if key in ("UP", "SCROLL_UP"):
        return max(0, cursor - 1)
    return None


def pick_option(
    screen: Screen,
    title: str,
    options: Sequence[str],
    *,
    shortcuts: str,
    heading: str,
    cursor: int = 0,
    escape: int | None = None,
    escape_label: str = "",
    can_quit: bool = False,
    loss: str = "",
    tick: int = 0,
) -> tuple[int, int]:
    """Let the player choose an option. Returns ``(index, tick)``.

    ``shortcuts`` has the key of each option. ESC takes option ``escape``, if there is one;
    ``escape_label`` tells what it does if that isn't one of the options. With ``can_quit``,
    Q leaves the game, and the question before that warns about the ``loss``.
    """
    keys = shortcuts[: len(options)]
    hints = ["[ENTER] select", "[UP/DOWN] move", f"[{keys[0]}-{keys.strip()[-1]}] pick"]
    if can_quit:
        hints.append(QUIT_HINT)
    if escape is not None:
        hints.append(f"[ESC] {escape_label or options[escape]}")
    lines = [f"{key}) {text}" for key, text in zip(keys, options, strict=True)]

    def _draw(t: int) -> None:
        box = render_fairy_frame(
            screen,
            title,
            tick=t,
            motif="portal",
            accent="yellow",
            show_crest=(screen.height >= 25),
            footer=format_hint_bar(tuple(hints), screen.width),
        )
        box = box.centered(max(len(heading), *(len(line) + INDENT for line in lines)),
                           len(lines) + 1)
        room = box.height
        head = int(room > len(lines))
        if head:
            screen.put(box.left, box.top, heading, "yellow", bold=True)
        shown = room - head
        first = max(0, cursor - shown + 1)
        for idx in range(first, min(len(lines), first + shown)):
            y = box.top + head + idx - first
            put_choice(screen, box, y, lines[idx], "white", idx == cursor, t)
        screen.refresh()

    while True:
        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        key = menu_key(key, digits=not keys[0].isdigit())
        moved = move_cursor(key, cursor, len(options))
        if moved is not None:
            cursor = moved
        elif key in ("ENTER", " "):
            return cursor, tick
        elif key == "Q" and can_quit:
            ask_to_leave(screen, loss)
        elif key == "ESC" and escape is not None:
            return escape, tick
        elif len(key) == 1 and key in keys:
            return keys.index(key), tick
