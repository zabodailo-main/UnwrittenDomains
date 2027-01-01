"""Full-screen story text, such as the hero's backstory, in an animated fairy frame."""

from __future__ import annotations

import textwrap

from udom.ui.keymap import menu_key
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.quit import QUIT_HINT, ask_to_leave


def show_story(screen: Screen, title: str, text: str, *, loss: str = "") -> None:
    """Show ``text`` wrapped inside an animated fairy frame, paging forward/back.

    Q leaves the game, and the question before that warns about the ``loss``.
    """
    show_crest = screen.height >= 25
    inner_w = max(20, min(96, screen.width - 6))
    per_page = max(1, screen.height - (8 if show_crest else 4))
    lines = [
        ln
        for para in text.splitlines()
        for ln in textwrap.wrap(para, inner_w, break_on_hyphens=False) or [""]
    ]
    pages = [lines[i : i + per_page] for i in range(0, len(lines), per_page)] or [[]]

    idx = 0
    tick = 0
    while 0 <= idx < len(pages):
        page = pages[idx]
        number = idx + 1
        last = number == len(pages)
        hint = (
            f"Press any key to begin.  {QUIT_HINT}"
            if last
            else f"[any key] next  [<-/h] prev  {QUIT_HINT}  ({number}/{len(pages)})"
        )

        def _draw(t: int, _page: list[str] = page, _hint: str = hint) -> None:
            box = render_fairy_frame(
                screen,
                title,
                tick=t,
                motif="tome",
                accent="yellow",
                show_crest=show_crest,
                footer=_hint,
            )
            box = box.centered(max(map(len, lines), default=0), len(_page))
            for row, line in enumerate(_page[: box.height]):
                screen.put(box.left, box.top + row, line[: box.width], "white")
            screen.refresh()

        key, tick = wait_animated_key(screen, _draw, start_tick=tick)
        if key == "Q":
            ask_to_leave(screen, loss)
        elif menu_key(key) in ("LEFT", "UP") and idx > 0:
            idx -= 1
        else:
            idx += 1
