"""Numbers stand out in the log and in its history."""

from __future__ import annotations

import pytest

from udom.engine.game import new_game
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.console import alert_style, number_color, put_log_text, render_console
from udom.ui.views.log import render_message_history


def _marked(screen: BufferScreen, y: int, color: str) -> list[str]:
    row = "".join(c.ch if c.color == color else "\n" for c in screen._cells[y])
    return row.split()


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("Shell (body: +16 Arm) | Def: 45.3->55.1.", ["+16", "45.3->55.1"]),
        ("You drink (2/3 left). Water 87->100.", ["2/3", "87->100"]),
        ("Bolt (Dmg 2-4, Rng 8), Bless 10t, -25 Solen", ["2-4", "8", "10t", "-25"]),
        ("2d20(8,1->1 Solen)+33.2=42.2 | +7..13 x1.5+1", ["2d20", "8,1->1", "+33.2=42.2",
                                                          "+7..13", "x1.5+1"]),
        ("d100 40>32% tier-13, floor D5, Mk2", ["d100", "40>32%"]),
    ],
)
def test_whole_values_are_marked_but_not_digits_in_words(text: str, numbers: list[str]) -> None:
    screen = BufferScreen(80, 1)
    put_log_text(screen, 0, 0, text, "green")
    assert screen.row_text(0).rstrip() == text
    assert _marked(screen, 0, number_color("green")) == numbers


def test_numbers_never_share_the_color_of_their_line() -> None:
    tags = ("damage", "poison", "radiation", "bleed", "fire", "cold", "shock", "arcane",
            "stun", "need", "buff")
    texts = {"green", "cyan", "white", "yellow"}
    for tag in tags:
        texts |= {alert_style(tag).text_fresh, alert_style(tag).text_dim}
    for text in texts:
        assert text not in (number_color(text), number_color(text, dim=True))
    for tag in tags:
        muted = alert_style(tag).text_dim
        assert number_color(muted) == number_color(muted, dim=True), "old lines stay calm"


def test_log_and_history_mark_numbers_in_fresh_and_old_lines() -> None:
    state = new_game(InProcessRules(), seed=15)
    state.messages.clear()
    state.unread_messages = []
    state.add_message("You find 27 scrip.")
    state.unread_messages = []
    state.add_message("You find 342 scrip.")

    log = BufferScreen(80, 25)
    render_console(log, state, top=0, log_rows=2, gm_rows=0)
    assert _marked(log, 1, number_color("green", dim=True)) == ["27"]
    assert _marked(log, 2, number_color("green")) == ["342"]

    history = BufferScreen(80, 25)
    render_message_history(history, state)
    marked = [n for y in range(25) for n in _marked(history, y, number_color("white"))]
    assert marked == ["342", "27"], "the turn number stays plain"
