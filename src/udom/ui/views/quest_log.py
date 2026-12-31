"""The quest screen: all open quests in one list, and which way they lead."""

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


def render_quest_log(
    screen: Screen, state: GameState, *, tick: int = 0, dropping: bool = False
) -> None:
    """Show the open quests. The current one, which the map points to, is marked.

    With ``dropping``, ask whether to give that one up.
    """
    mine = quests.open_quests(state)
    current = quests.current_quest(state)
    hints = (f"[UP/DOWN] or [1-{len(mine)}] show on the map",) if len(mine) > 1 else ()
    walk = ("[g/G] walk there", "[d] give up") if mine else ()
    keys = (*hints, *walk, "[ESC/J] close")
    if dropping:
        keys = ("Give up the marked quest?", "[d] yes", "any other key: no")
    box = render_fairy_frame(
        screen,
        "Quests",
        tick=tick,
        motif="tome",
        accent="yellow",
        show_crest=(screen.height >= 30),
        footer=format_hint_bar(keys, screen.width),
    )
    width = min(_WIDTH, box.width)
    lines: list[tuple[str, str, bool]] = []

    def _add(text: str, color: str, indent: str = "    ", bold: bool = False) -> None:
        rest = " " * 4
        lines.extend(
            (line, color, bold)
            for line in textwrap.wrap(text, width, initial_indent=indent, subsequent_indent=rest)
        )

    seen, until = 0, 0
    for number, quest in enumerate(mine, 1):
        chosen = quest is current
        rumor = quests.quest_kind(quest) == "rumor"
        text = quests.goal(quest)
        if lines:
            lines.append(("", "white", False))
        start = len(lines)
        _add(
            f"{text[0].upper()}{text[1:]}.",
            "yellow" if chosen else "white",
            f"{'>' if chosen else ' '}{number}. ",
            chosen,
        )
        if rumor:
            _add(f"{quest['from']}: \"{quest['story']}\"", "grey")
            _add(f"{quest['label']}.", "magenta")
        else:
            _add(quests.source(quest), "grey")
        _add(quests.next_step(state, quest), "cyan" if chosen else "white")
        if chosen:
            seen, until = start, len(lines)
    if not mine:
        text = "No open quests. Press j next to people: they have work, rumors, and know the way."
        _add(text, "white", "")
    done = sum(q["status"] == "done" for q in state.quests)
    if done:
        lines += [("", "white", False), (f"{done} done so far.", "grey", False)]
    box = box.centered(max(len(line) for line, _, _ in lines), len(lines))
    # If not everything fits, the current quest is in view.
    first = min(seen, max(0, until - box.height)) if until > box.height else 0
    for row, (line, color, bold) in enumerate(lines[first : first + box.height]):
        screen.put(box.left, box.top + row, line[: box.width], color, bold=bold)
    screen.refresh()
