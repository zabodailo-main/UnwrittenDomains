"""The panel below the map while the log stands in the chat (D-106)."""

from __future__ import annotations

from tests.gm.test_illustrations import RULES, _state

from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import render_gm_chat
from udom.ui.views.surroundings import render_surroundings


def _panel(state, rows: int, width: int = 80) -> str:
    scr = BufferScreen(width, rows)
    render_surroundings(scr, state, RULES.define(), top=0, left=0, width=width, rows=rows)
    return scr.render_text()


def test_panel_lists_what_is_in_sight_with_the_way_there() -> None:
    state = _state()
    lid, x, y = state.player().pos
    level = state.current_level()
    level.visible.add((x + 2, y))
    rat = state.entities.create(
        kind="actor", name="Cave Rat", glyph="r", color="red", pos=(lid, x + 2, y)
    )
    rat.stats.update(hp=5, hp_max=10)
    row = next(line for line in _panel(state, 20).splitlines() if "Cave Rat" in line)
    assert "2 E" in row[:39]

    level.visible.discard((x + 2, y))
    assert "Cave Rat" not in _panel(state, 20)


def test_gear_comes_only_with_enough_rows() -> None:
    state = _state()
    assert "Gear" in _panel(state, 20)
    small = _panel(state, 5)
    assert "In sight" in small and "Quest" in small and "Gear" not in small


def test_unpinned_chat_has_no_panel_and_keeps_the_log_on_the_map() -> None:
    from udom.engine.game import GameEngine

    for pinned in (True, False):
        state = _state()
        state.add_message("Rain falls.")
        scr = BufferScreen(130, 50)
        GameEngine(state, RULES, scr, settings={"gm_chat_pinned": pinned}).render()
        text = scr.render_text()
        assert "Rain falls." in text
        assert ("In sight" in text) is pinned
        assert ("[M] history" in text) is not pinned


def test_docked_view_shows_no_panel_without_room() -> None:
    state = _state()
    scr = BufferScreen(130, 14)
    render_gm_chat(scr, state, RULES, focused=False, pinned=True)
    assert "In sight" not in scr.render_text()
