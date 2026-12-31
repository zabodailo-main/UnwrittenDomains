"""The panel below the map while the log stands in the chat (D-106)."""

from __future__ import annotations

from tests.gm.test_illustrations import RULES, _state

from udom.engine.game import GameEngine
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


def test_unpinned_chat_has_the_panel_only_beside_the_map() -> None:
    from udom.engine.game import GameEngine

    for width, pinned, shown in ((130, True, True), (131, False, True), (120, False, False)):
        state = _state()
        state.add_message("Rain falls.")
        scr = BufferScreen(width, 50)
        GameEngine(state, RULES, scr, settings={"gm_chat_pinned": pinned}).render()
        text = scr.render_text()
        assert "Rain falls." in text
        assert ("In sight" in text) is shown
        assert "[M] history" not in text


def test_docked_view_shows_no_panel_without_room() -> None:
    state = _state()
    scr = BufferScreen(130, 14)
    render_gm_chat(scr, state, RULES, focused=False)
    assert "In sight" not in scr.render_text()


def test_a_line_parts_the_panel_from_the_stats() -> None:
    state = _state()
    scr = BufferScreen(149, 50)
    render_gm_chat(scr, state, RULES, focused=False)
    lines = scr.render_text().splitlines()
    stats = next(y for y, line in enumerate(lines) if line.startswith("HP:"))
    rule = lines[stats - 1][:40]
    assert len(set(rule)) == 1 and rule.strip()
    assert "Gear" in "".join(lines[: stats - 1])


def test_column_right_of_the_map_keeps_its_parts_apart() -> None:
    from udom.ui.views.surroundings import render_surroundings_column

    for width, rows in ((26, 12), (26, 17), (40, 30), (69, 14)):
        state = _state()
        scr = BufferScreen(width + 5, rows + 2)
        render_surroundings_column(
            scr, state, RULES.define(), top=1, left=5, width=width, rows=rows
        )
        lines = [scr.row_text(y).ljust(width + 5) for y in range(rows + 2)]
        assert not lines[0].strip() and not lines[-1].strip()
        assert not any(line[:5].strip() for line in lines)
        heads = [
            next(y for y, line in enumerate(lines) if label in line)
            for label in ("Quest", "In sight")
        ]
        assert heads[0] == 1 and heads[1] - heads[0] >= 2


def test_look_walks_through_what_is_in_sight(monkeypatch) -> None:
    state = _state()
    lid, x, y = state.player().pos
    level = state.current_level()
    level.visible = {(x, y), (x + 1, y), (x + 2, y), (x + 3, y)}
    for name, dx in (("Rat", 1), ("Bat", 2), ("Cat", 3)):
        state.entities.create(
            kind="actor", name=name, glyph="r", color="red", pos=(lid, x + dx, y)
        )
    screen = BufferScreen(106, 30)
    engine = GameEngine(state, RULES, screen)
    seen: list[int] = []
    monkeypatch.setattr(engine, "_render_cursor", lambda pos, *_: seen.append(pos[0] - x))

    # Forward and around, back and around, then a free step off the list and back to its start.
    screen.push_keys("x", "x", "x", "X", "X", "RIGHT", "RIGHT", "x", "c", "ESC")
    assert engine._run_look() == 0
    assert seen == [1, 2, 3, 1, 3, 2, 3, 4, 1, 0]

    level.visible = {(x, y)}
    seen.clear()
    screen.push_keys("x", "LEFT", "ESC")
    engine._run_look()
    assert seen == [0, 0, -1]
