"""Headless UI snapshot and interaction tests using BufferScreen."""

from __future__ import annotations

from udom.engine.game import GameEngine, new_game
from udom.rules.client import InProcessRules
from udom.ui.keymap import Keymap
from udom.ui.screen import BufferScreen
from udom.ui.views.status import format_status_lines


def test_render_at_80x25_and_120x35() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=101, race_id="dwarf", class_id="fighter", player_name="Torin")

    for w, h in ((80, 25), (120, 35)):
        scr = BufferScreen(w, h, keys=["Q"])
        eng = GameEngine(state, rules, scr)
        eng.render()
        text = scr.render_text()
        assert "@" in text
        stat_line, meta_line = format_status_lines(state, rules.define())
        assert "HP:" in stat_line
        assert "St:" in stat_line
        assert "The Old Law" in meta_line
        assert stat_line[:40] in text


def test_status_line_is_dynamic_from_ruleset_stats() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=7)
    state.player().stats["resonance"] = 42.0
    custom_def = {
        "stats": [
            {"id": "resonance", "abbr": "Rs", "display": "value"},
            {"id": "hp", "abbr": "Vit", "display": "current_max", "max_stat": "hp_max"},
        ]
    }
    stat_line, _ = format_status_lines(state, custom_def)
    assert "Rs:42" in stat_line
    assert "Vit:" in stat_line


def test_more_paging_and_modal_flows() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=55)
    state.unread_messages = [
        "A distant bell tolls across the ash fields.",
        "Something shifts inside the shadow of the old tower.",
        "You feel a sudden chill along the iron hilt of your blade.",
    ]
    scr = BufferScreen(80, 25, keys=[" ", "i", " ", ";", "ESC", "C", "ESC", "?", " ", "l", "Q"])
    eng = GameEngine(state, rules, scr, keymap=Keymap())
    eng.run()
    assert scr.refresh_count >= 5
    assert state.turn >= 1


def test_scripted_movement_and_town_entry() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=202)
    # Starting player sits at (32, 16); town gate is at (24, 16) -> 8 steps west + '>'
    keys = ["h"] * 8 + [">", "<", "Q"]
    scr = BufferScreen(80, 25, keys=keys)
    eng = GameEngine(state, rules, scr)
    eng.run()
    assert state.turn == 10
    assert state.current_level_id == "ow:0,0"


def test_status_shows_xp_against_next_level_threshold() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=9)
    rdef = rules.define()
    player = state.player()
    lvl = int(player.stats["level"])
    player.stats["xp"] = 7.0
    stat_line, _ = format_status_lines(state, rdef)
    assert f"XP:7/{rdef['xp_table'][lvl]}" in stat_line
    player.stats["level"] = float(len(rdef["xp_table"]))
    stat_line, _ = format_status_lines(state, rdef)
    assert "XP:7 " in stat_line + " "


def test_map_fov_distinguishes_lit_and_remembered_tiles() -> None:
    from udom.ui.views.map import render_map

    rules = InProcessRules()
    state = new_game(rules, seed=11)
    lvl = state.current_level()
    player = state.player()
    px, py = player.pos[1], player.pos[2]
    # Place a visible wall & floor, and a remembered (non-visible) wall & floor.
    lvl.terrain[lvl.index(px + 1, py)] = "wall"
    lvl.terrain[lvl.index(px + 2, py)] = "floor"
    lvl.terrain[lvl.index(px + 3, py)] = "wall"
    lvl.terrain[lvl.index(px + 4, py)] = "floor"
    lvl.visible = {(px, py), (px + 1, py), (px + 2, py)}
    lvl.memory = {lvl.index(px + x, py) for x in range(5)}

    scr = BufferScreen(80, 25)
    cam_x, cam_y = render_map(scr, state, rules.define(), top=0, view_height=25, view_width=80)
    lit_wall = scr._cells[py - cam_y][px + 1 - cam_x]
    lit_floor = scr._cells[py - cam_y][px + 2 - cam_x]
    mem_wall = scr._cells[py - cam_y][px + 3 - cam_x]
    mem_floor = scr._cells[py - cam_y][px + 4 - cam_x]

    assert lit_wall.dim is False and lit_wall.bold is True
    assert lit_floor.dim is False
    assert mem_wall.dim is True and mem_wall.bold is False
    assert mem_floor.dim is True and mem_floor.bold is False


def test_curses_attr_distinguishes_visible_and_dim_grey_white(monkeypatch) -> None:
    import curses

    from udom.ui import curses_screen as cs

    for num_colors in (256, 8):
        pairs: dict[int, tuple[int, int]] = {}
        monkeypatch.setattr(cs.curses, "COLORS", num_colors, raising=False)
        monkeypatch.setattr(cs.curses, "COLOR_PAIRS", 256, raising=False)
        monkeypatch.setattr(cs.curses, "has_colors", lambda: False)
        def _record_pair(
            p: int, fg: int, bg: int, _pairs: dict[int, tuple[int, int]] = pairs
        ) -> None:
            _pairs[p] = (fg, bg)

        monkeypatch.setattr(cs.curses, "init_pair", _record_pair)
        monkeypatch.setattr(cs.curses, "color_pair", lambda p: p << 8)
        monkeypatch.setattr(cs.curses, "set_escdelay", lambda _ms: None)
        monkeypatch.setattr(cs.curses, "curs_set", lambda _v: 0)

        class _DummyStdscr:
            def keypad(self, _flag: bool) -> None:
                pass

        scr = cs.CursesScreen(_DummyStdscr())
        scr._add_pair("white", curses.COLOR_WHITE)
        scr._add_pair("grey", curses.COLOR_WHITE)

        assert scr._attr("grey", False, False) != scr._attr("grey", False, True)
        assert scr._attr("white", False, False) != scr._attr("white", False, True)
        assert (scr._attr("white", False, True) & curses.A_BOLD) == 0
        if num_colors == 256:
            assert (scr._attr("grey", False, True) & curses.A_DIM) == 0
            assert (scr._attr("white", False, True) & curses.A_DIM) == 0
