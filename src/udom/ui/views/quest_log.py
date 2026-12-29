"""The quest screen: what to bring to whom, and which way that is."""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from udom.gm import quests
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.engine.game import GameState

_WIDTH = 76


def render_quest_log(screen: Screen, state: GameState, *, tick: int = 0) -> None:
    """Show the open quests. The current one, which the map points to, is marked."""
    mine = quests.open_quests(state)
    current = quests.current_quest(state)
    hints = ("[UP/DOWN] or [1-3] show on the map",) if len(mine) > 1 else ()
    box = render_fairy_frame(
        screen,
        "Quests",
        tick=tick,
        motif="tome",
        accent="yellow",
        show_crest=(screen.height >= 30),
        footer=format_hint_bar((*hints, "[ESC/J] close"), screen.width),
    )
    width = min(_WIDTH, box.width)
    lines: list[tuple[str, str, bool]] = []

    def _add(text: str, color: str, indent: str = "    ", bold: bool = False) -> None:
        rest = " " * 4
        lines.extend(
            (line, color, bold)
            for line in textwrap.wrap(text, width, initial_indent=indent, subsequent_indent=rest)
        )

    for number, quest in enumerate(mine, 1):
        chosen = quest is current
        text = quests.goal(quest)
        if lines:
            lines.append(("", "white", False))
        _add(
            f"{text[0].upper()}{text[1:]}.",
            "yellow" if chosen else "white",
            f"{'>' if chosen else ' '}{number}. ",
            chosen,
        )
        _add(f"For {quest['from']}.", "grey")
        _add(quests.next_step(state, quest), "cyan" if chosen else "white")
    if not mine:
        _add("No open quests. Ask people for work: stand next to them and press T.", "white", "")
    done = sum(q["status"] == "done" for q in state.quests)
    if done:
        lines += [("", "white", False), (f"{done} done so far.", "grey", False)]
    box = box.centered(max(len(line) for line, _, _ in lines), len(lines))
    for row, (line, color, bold) in enumerate(lines[: box.height]):
        screen.put(box.left, box.top + row, line[: box.width], color, bold=bold)
    screen.refresh()
