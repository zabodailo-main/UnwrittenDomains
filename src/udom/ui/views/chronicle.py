"""Chronicle event log view inside an animated fairy frame."""

from __future__ import annotations

from typing import TYPE_CHECKING

from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState


def render_chronicle(
    screen: Screen,
    state: GameState,
    offset: int = 0,
    *,
    tick: int = 0,
) -> None:
    """Render the player's chronicle entries inside an animated fairy frame."""
    footer = format_hint_bar(("[j/k/UP/DN] scroll", "[ESC/ENTER/q/C] close"), screen.width)
    box = render_fairy_frame(
        screen,
        "Chronicle",
        tick=tick,
        motif="tome",
        accent="yellow",
        show_crest=(screen.height >= 30),
        footer=footer,
    )
    events = list(reversed(state.chronicle))
    if not events:
        text = "(Nothing has been written yet.)"
        box = box.centered(len(text))
        screen.put(box.left, box.top, text, "grey")
    else:
        lines = [
            f"T{ev.get('turn', 0):>5} [{ev.get('type', '?'):>10}] {ev.get('summary', '')}"
            for ev in events
        ]
        box = box.centered(max(map(len, lines)))
        for idx, line in enumerate(lines[offset : offset + box.height]):
            screen.put(box.left, box.top + idx, line[: box.width], "white")
    screen.refresh()
