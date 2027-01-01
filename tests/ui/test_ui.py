"""Headless UI snapshot and interaction tests using BufferScreen."""

from __future__ import annotations

import pytest

from udom.engine.game import GameEngine, GameState, new_game, render_help
from udom.rules.client import InProcessRules
from udom.ui.keymap import Keymap
from udom.ui.screen import BufferScreen
from udom.ui.views.status import format_status_lines


def test_render_at_80x25_and_120x35() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=101, race_id="dwarf", class_id="fighter", player_name="Torin")

    for w, h in ((80, 25), (120, 35)):
        scr = BufferScreen(w, h, keys=["Q", "y"])
        eng = GameEngine(state, rules, scr)
        eng.render()
        text = scr.render_text()
        assert "@" in text
        stat_line, meta_line = format_status_lines(state, rules.define())
        assert "HP:" in stat_line
        assert "St:" in stat_line
        assert "The Old Law" in meta_line
        assert stat_line[:30] in " ".join(text.split())
        assert "Food:100 █" in text and "Water:100 █" in text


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
    keys = [" ", "b", " ", "X", "ESC", "C", "ESC", "?", " ", " ", "6", "Q", "y"]
    scr = BufferScreen(80, 25, keys=keys)
    eng = GameEngine(state, rules, scr, keymap=Keymap())
    eng.run()
    assert scr.refresh_count >= 5
    assert state.turn >= 1


def test_scripted_movement_and_town_entry() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=202)
    level = state.current_level()
    gate = next(e for e in level.exits if e["loc_kind"] == "town")["pos"]
    for x in range(gate[0] + 1, gate[0] + 9):
        level.set_tile(x, gate[1], "road")
    for other in state.entities.actors_on(level.id):
        if other.id != state.player_id:
            state.entities.remove(other.id)
    state.player().pos = (level.id, gate[0] + 8, gate[1])
    # 8 steps west, then j goes in and 5 comes out again.
    keys = ["4"] * 8 + ["j", "5", "Q", "y"]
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
    assert "XP:7 MAX" in stat_line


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


def test_adaptive_hint_bars_pack_complete_labels_by_width() -> None:
    from udom.ui.views.gm_chat import _format_focused_chat_footer, render_gm_chat
    from udom.ui.views.status import format_hint_bar, render_status

    items = ("[1-9] move", "[@] char", "[/] gm", "[i] inv", "[K] codex")
    narrow = format_hint_bar(items, 26)
    assert narrow == "[1-9] move  [@] char"
    assert "[/]" not in narrow or narrow.endswith("[/] gm")
    assert format_hint_bar(items, 5) == "[1-9]"

    rules = InProcessRules()
    state = new_game(rules, seed=21)
    rdef = rules.define()

    scr80 = BufferScreen(80, 25)
    render_status(scr80, state, rdef)
    bar80 = scr80.row_text(24).rstrip()
    assert "[1-9] move" in bar80 and "[j] act" in bar80
    assert "[C] chron" in bar80
    assert "[S] save" in bar80
    assert len(bar80) <= 80

    scr150 = BufferScreen(150, 25)
    render_status(scr150, state, rdef)
    bar150 = scr150.row_text(24).rstrip()
    for token in ("[j] act", "[e] equip", "[q] use", "[z] abil"):
        assert token in bar150

    scr_chat = BufferScreen(160, 35)
    render_gm_chat(scr_chat, state, rules, model="offline", focused=True)
    chat_footer = scr_chat.row_text(34)
    for token in ("[ENTER] send", "/draw", "/model", "/think", "/god", "Tab/ESC"):
        assert token in chat_footer

    compact59 = _format_focused_chat_footer(59)
    assert len(compact59) <= 59
    for token in ("/draw", "/model", "/think", "/god"):
        assert token in compact59

    wide100 = _format_focused_chat_footer(100)
    assert len(wide100) <= 100
    for token in ("/compact", "/clear", "/view", "/context", "/lore"):
        assert token in wide100

    wide115 = _format_focused_chat_footer(115)
    assert len(wide115) <= 115
    assert "/help" in wide115


def test_curses_screen_supports_fg_bg_pairs_and_lru_eviction(monkeypatch) -> None:
    import curses

    from udom.ui import curses_screen as cs

    recorded: dict[int, tuple[int, int]] = {}
    monkeypatch.setattr(cs.curses, "COLORS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "COLOR_PAIRS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "has_colors", lambda: False)
    monkeypatch.setattr(cs.curses, "init_pair", lambda p, fg, bg: recorded.__setitem__(p, (fg, bg)))
    monkeypatch.setattr(cs.curses, "color_pair", lambda p: p << 8)
    monkeypatch.setattr(cs.curses, "set_escdelay", lambda _ms: None)
    monkeypatch.setattr(cs.curses, "curs_set", lambda _v: 0)

    class _DummyStdscr:
        def keypad(self, _flag: bool) -> None:
            pass

    scr = cs.CursesScreen(_DummyStdscr())
    scr._add_pair("white", curses.COLOR_WHITE)
    scr._add_pair("yellow", curses.COLOR_YELLOW)
    white_pair = scr._pairs["white"]
    yellow_pair = scr._pairs["yellow"]

    seam = scr._pair_for("x196:x21")
    assert seam > 0 and recorded[seam] == (196, 21)
    assert scr._pair_for("x196:x21") == seam

    # Allocating > 256 art pairs must evict LRU art pairs without exceeding COLOR_PAIRS
    # or clobbering static UI pairs.
    for idx in range(300):
        pid = scr._pair_for(f"x{16 + (idx % 200)}:x{16 + (idx // 2) % 200}")
        assert 1 <= pid < 256
    assert scr._pairs["white"] == white_pair
    assert scr._pairs["yellow"] == yellow_pair
    assert recorded[white_pair][0] == curses.COLOR_WHITE
    assert recorded[yellow_pair][0] == curses.COLOR_YELLOW


def test_curses_screen_ui_text_never_clobbered_by_art_and_red_hp(monkeypatch) -> None:
    from udom.ui import curses_screen as cs

    recorded: dict[int, tuple[int, int]] = {}
    mutations: list[tuple[int, int, int]] = []
    tracking = {"on": False}

    def _record_pair(p: int, fg: int, bg: int) -> None:
        recorded[p] = (fg, bg)
        if tracking["on"]:
            mutations.append((p, fg, bg))

    monkeypatch.setattr(cs.curses, "COLORS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "COLOR_PAIRS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "has_colors", lambda: True)
    monkeypatch.setattr(cs.curses, "start_color", lambda: None)
    monkeypatch.setattr(cs.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(cs.curses, "init_pair", _record_pair)
    monkeypatch.setattr(cs.curses, "color_pair", lambda p: p << 8)
    monkeypatch.setattr(cs.curses, "set_escdelay", lambda _ms: None)
    monkeypatch.setattr(cs.curses, "curs_set", lambda _v: 0)

    class _DummyStdscr:
        def keypad(self, _flag: bool) -> None:
            pass

        def erase(self) -> None:
            pass

    scr = cs.CursesScreen(_DummyStdscr())
    tracking["on"] = True

    # Draw early UI text (grey, dim white, dim grey, ivory x230).
    ui_pair_ids = {
        scr._attr("grey", False, False) >> 8,
        scr._attr("white", False, True) >> 8,
        scr._attr("grey", False, True) >> 8,
        scr._attr("x230", False, False) >> 8,
    }
    assert 0 not in ui_pair_ids

    # Saturate art pairs past the remaining palette budget inside one frame.
    art_pids_this_frame: set[int] = set()
    for idx in range(260):
        pid = scr._pair_for(f"x{16 + (idx % 200)}:x{16 + (idx // 2) % 200}")
        assert 1 <= pid < 256
        art_pids_this_frame.add(pid)

    # Now draw red HP/damage colors at the end of the same frame.
    red_hp_ids = {
        scr._pair_for("x203"),
        scr._pair_for("x167"),
        scr._pair_for("x210"),
        scr._pair_for("x131"),
        scr._attr("red", False, True) >> 8,
    }
    assert 0 not in red_hp_ids

    overwritten_pids = {p for p, _, _ in mutations}
    assert not (ui_pair_ids & overwritten_pids)
    # None of the pairs already assigned in this frame should be overwritten mid-frame.
    seen_before_mutation: set[int] = set()
    for p, _, _ in mutations:
        assert p not in seen_before_mutation
        seen_before_mutation.add(p)
    assert art_pids_this_frame.isdisjoint(ui_pair_ids)

    # On the next frame, unused art pairs from the prior frame may be recycled
    # safely without touching any pinned UI pair.
    scr.clear()
    reused = scr._pair_for("x21:x196")
    assert 1 <= reused < 256
    assert reused not in ui_pair_ids
    assert reused not in red_hp_ids
    assert recorded[reused] == (21, 196)


def test_curses_screen_flash_screen_snapshots_tints_restores_and_keeps_key(monkeypatch) -> None:
    from udom.ui import curses_screen as cs

    events: list[tuple[object, ...]] = []

    class _SavedWin:
        def overwrite(self, target: object) -> None:
            events.append(("restore", target))

    saved_win = _SavedWin()

    class _DummyStdscr:
        def __init__(self) -> None:
            self.timeouts: list[int] = []

        def keypad(self, _flag: bool) -> None:
            pass

        def getmaxyx(self) -> tuple[int, int]:
            return (30, 120)

        def overwrite(self, target: object) -> None:
            events.append(("snapshot", target))

        def chgat(self, y: int, x: int, n: int, attr: int) -> None:
            events.append(("chgat", y, x, n, attr))

        def refresh(self) -> None:
            events.append(("refresh",))

        def timeout(self, ms: int) -> None:
            self.timeouts.append(ms)

        def get_wch(self) -> str:
            events.append(("get_wch",))
            return "j"

    stdscr = _DummyStdscr()
    monkeypatch.setattr(cs.curses, "COLORS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "COLOR_PAIRS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "has_colors", lambda: True)
    monkeypatch.setattr(cs.curses, "start_color", lambda: None)
    monkeypatch.setattr(cs.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(cs.curses, "init_pair", lambda _p, _fg, _bg: None)
    monkeypatch.setattr(cs.curses, "color_pair", lambda p: p << 8)
    monkeypatch.setattr(cs.curses, "set_escdelay", lambda _ms: None)
    monkeypatch.setattr(cs.curses, "curs_set", lambda _v: 0)
    monkeypatch.setattr(cs.curses, "newwin", lambda h, w, y, x: saved_win)

    scr = cs.CursesScreen(stdscr)
    red_attr = scr._attr("red", False, False)
    scr.flash_screen("red", duration_ms=140)

    assert events[0] == ("snapshot", saved_win)
    chgats = [e for e in events if e[0] == "chgat"]
    assert len(chgats) == 30
    assert all(e[2] == 0 and e[3] == -1 and e[4] == red_attr for e in chgats)
    assert events[-2:] == [("restore", stdscr), ("refresh",)]
    assert 140 in stdscr.timeouts
    assert scr.get_key() == "j"


def test_game_engine_flashes_red_on_hits_landing_in_red_hp_zone() -> None:
    from udom.engine.game import GameEngine

    rules = InProcessRules()
    state = new_game(rules, seed=42)
    player = state.player()
    player.stats["hp_max"] = 48.0
    player.stats["hp"] = 48.0
    scr = BufferScreen(120, 35)
    engine = GameEngine(state, rules, scr)

    # Hit landing in yellow (> 30%) does not flash.
    player.stats["hp"] = 26.0
    engine.render()
    engine._maybe_flash_red_hp()
    assert scr.flashes == []

    # Crossing into red (<= 30%) flashes once with the rendered buffer.
    player.stats["hp"] = 12.0
    engine.render()
    engine._maybe_flash_red_hp()
    assert len(scr.flashes) == 1
    assert scr.flashes[0][0] == "red"
    assert scr.flashes[0][1].strip() != ""

    # Unchanged HP or healing while still in red does not flash.
    engine._maybe_flash_red_hp()
    assert len(scr.flashes) == 1
    player.stats["hp"] = 14.0
    engine._maybe_flash_red_hp()
    assert len(scr.flashes) == 1

    # Subsequent hit landing inside red flashes again.
    player.stats["hp"] = 9.0
    engine.render()
    engine._maybe_flash_red_hp()
    assert len(scr.flashes) == 2
    assert scr.flashes[1][0] == "red"

    # Fresh engine loaded while already in red does not flash on initial render.
    scr2 = BufferScreen(120, 35)
    engine2 = GameEngine(state, rules, scr2)
    engine2.render()
    engine2._maybe_flash_red_hp()
    assert scr2.flashes == []


def test_curses_screen_fallout_themes_dim_shades_and_pinned_pairs(monkeypatch) -> None:
    import curses

    from udom.ui import curses_screen as cs
    from udom.ui.themes import theme_pinned_256

    recorded: dict[int, tuple[int, int]] = {}
    monkeypatch.setattr(cs.curses, "COLORS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "COLOR_PAIRS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "has_colors", lambda: True)
    monkeypatch.setattr(cs.curses, "start_color", lambda: None)
    monkeypatch.setattr(cs.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(cs.curses, "init_pair", lambda p, fg, bg: recorded.__setitem__(p, (fg, bg)))
    monkeypatch.setattr(cs.curses, "color_pair", lambda p: p << 8)
    monkeypatch.setattr(cs.curses, "set_escdelay", lambda _ms: None)
    monkeypatch.setattr(cs.curses, "curs_set", lambda _v: 0)

    class _DummyStdscr:
        def keypad(self, _flag: bool) -> None:
            pass

    for theme_id in ("pipboy_green", "vegas_amber"):
        scr = cs.CursesScreen(_DummyStdscr(), theme=theme_id)
        for spec in theme_pinned_256(theme_id):
            assert spec in scr._pairs
        vis_w = scr._attr("white", False, False)
        dim_w = scr._attr("white", False, True)
        vis_g = scr._attr("grey", False, False)
        dim_g = scr._attr("grey", False, True)
        assert vis_w != dim_w
        assert vis_g != dim_g
        assert (dim_w & curses.A_DIM) == 0
        assert (dim_g & curses.A_DIM) == 0
        # Half-block art pairs remain unmapped.
        assert scr._pair_for("x196:x21") > 0
        assert recorded[scr._pair_for("x196:x21")] == (196, 21)
        assert (196, 21) in scr._art_pairs


def test_look_mode_rebind_actions_remote_zap_and_live_picture(tmp_path) -> None:
    import base64

    from udom.ui.keymap import DEFAULT_KEYMAP
    from udom.ui.views.radial import RADIAL_CATEGORIES
    from udom.ui.views.status import _MAIN_SCREEN_HINTS

    # Keymap, HUD, and radial menu use X (and x) instead of ';'.
    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("X") == "look"
    assert km.resolve("x") == "look"
    assert km.resolve(";") is None
    assert "[x] look" in _MAIN_SCREEN_HINTS
    assert ("Look", "X") in dict(RADIAL_CATEGORIES)["Actions"]

    rules = InProcessRules()
    state = new_game(rules, seed=77, race_id="human", class_id="mage")
    lvl = state.current_level()
    player = state.player()
    assert player.pos is not None
    px, py = player.pos[1], player.pos[2]
    player.stats["pp"] = 30.0
    player.stats["pp_max"] = 30.0
    player.state["abilities"] = ["power_strike", "second_wind", "mend_wounds", "arcane_bolt"]

    # Put a visible Goblin on clear ground 2 tiles east.
    tx, ty = px + 2, py
    for x in (px + 1, tx):
        lvl.set_tile(x, ty, "grass")
        lvl.visible.add((x, ty))
    foe = state.entities.create(
        "actor",
        "Goblin Raider",
        "g",
        "green",
        pos=(lvl.id, tx, ty),
        template_id="goblin_scout",
        tags={"goblin", "humanoid"},
        faction="hostile",
        stats={"hp": 25.0, "hp_max": 25.0, "defense": 1.0, "armor": 0.0},
    )
    bow = state.entities.create(
        "item",
        "Short Bow",
        "}",
        "yellow",
        template_id="short_bow",
        tags={"weapon", "ranged", "ammo_type:arrow_ammo"},
        stats={"dmg_min": 2, "dmg_max": 4, "to_hit": 3, "range": 7, "value": 45},
    )
    arrows = state.entities.create(
        "item",
        "Iron Arrow",
        "/",
        "grey",
        template_id="iron_arrow",
        tags={"ammo", "missile", "ammo_type:arrow_ammo"},
        stats={"dmg_min": 1, "dmg_max": 3, "to_hit": 2, "value": 2, "bundle": 12},
        qty=12,
    )
    player.inventory.extend([bow.id, arrows.id])
    player.equipment = {"ranged": bow.id}

    # Seed a gallery portrait for Goblin so looking shows it in GM chat (no duplicate on re-render).
    rgb = base64.b64encode(bytes([90, 200, 90] * 16)).decode("ascii")
    thumb = {"w": 4, "h": 4, "pixel_aspect": 1, "rgb": rgb}

    shots: list[str] = []

    class _CaptureScreen(BufferScreen):
        def get_key(self) -> str:
            shots.append(self.render_text())
            return super().get_key()

    # 1. Pinned wide screen (130x35): the cursor starts on Goblin, picture renders live in GM chat,
    #    then 'z' lists ONLY remote abilities (no Power Strike / Second Wind / Mend Wounds)
    #    and zaps immediately without re-aiming.
    scr_z = _CaptureScreen(130, 35, keys=["z", "a"])
    eng_z = GameEngine(state, rules, scr_z, settings={"gm_chat_pinned": True})
    eng_z.illustrator._gallery_dir = tmp_path / "gal"
    eng_z.illustrator._gallery = {"goblin scout": thumb}
    eng_z.illustrator._load_gallery = lambda _st: eng_z.illustrator._gallery  # type: ignore[method-assign]
    cost_z = eng_z.handle_player_key("X")
    assert cost_z > 0
    assert foe.stats["hp"] < 25.0
    assert "[t] shoot" in shots[0] and "[z] zap" in shots[0] and "[ESC] done" in shots[0]
    assert "Goblin Raider" in shots[0]
    assert "d=2, LOS" in shots[0]
    assert "Illustration:" not in shots[0] and "Goblin Scout" in shots[0]
    ability_screen = shots[1]
    assert "Remote Abilities" in ability_screen
    assert "Arcane Bolt" in ability_screen
    assert "Power Strike" not in ability_screen
    assert "Second Wind" not in ability_screen
    assert "Mend Wounds" not in ability_screen
    art_entries = [m for m in state.gm_chat_history if m.get("kind") == "art"]
    assert len(art_entries) == 1

    # 2. Unpinned 80x25: 't' shoots it with the bow in hand.
    foe.stats["hp"] = 25.0
    shots.clear()
    scr_t = _CaptureScreen(80, 25, keys=["t"])
    eng_t = GameEngine(state, rules, scr_t, settings={"gm_chat_pinned": False})
    eng_t.illustrator._gallery_dir = tmp_path / "gal"
    eng_t.illustrator._gallery = {"goblin scout": thumb}
    eng_t.illustrator._load_gallery = lambda _st: eng_t.illustrator._gallery  # type: ignore[method-assign]
    cost_t = eng_t.handle_player_key("X")
    assert cost_t > 0
    assert "[t] shoot" in shots[0] and "[z] zap" in shots[0] and "[ESC] done" in shots[0]
    assert len(shots) == 1
    # Still only 1 art entry because Goblin was already the most recent art entry.
    assert len([m for m in state.gm_chat_history if m.get("kind") == "art"]) == 1


def test_curses_screen_map_and_quest_marker_bypass_fallout_theme(monkeypatch) -> None:
    from udom.ui import curses_screen as cs
    from udom.ui.quest_marker import QuestMarker
    from udom.ui.views.map import render_map

    recorded: dict[int, tuple[int, int]] = {}
    tables: dict[str, dict[int, tuple[int, int]]] = {}
    cur_table: dict[str, dict[int, tuple[int, int]]] = {"ref": recorded}
    calls: list[tuple[int, int, str, int]] = []

    monkeypatch.setattr(cs.curses, "COLORS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "COLOR_PAIRS", 256, raising=False)
    monkeypatch.setattr(cs.curses, "has_colors", lambda: True)
    monkeypatch.setattr(cs.curses, "start_color", lambda: None)
    monkeypatch.setattr(cs.curses, "use_default_colors", lambda: None)
    monkeypatch.setattr(
        cs.curses,
        "init_pair",
        lambda p, fg, bg: cur_table["ref"].__setitem__(p, (fg, bg)),
    )
    monkeypatch.setattr(cs.curses, "color_pair", lambda p: p << 8)
    monkeypatch.setattr(cs.curses, "set_escdelay", lambda _ms: None)
    monkeypatch.setattr(cs.curses, "curs_set", lambda _v: 0)

    class _DummyStdscr:
        def keypad(self, _flag: bool) -> None:
            pass

        def erase(self) -> None:
            pass

        def getmaxyx(self) -> tuple[int, int]:
            return (30, 120)

        def addstr(self, y: int, x: int, text: str, attr: int) -> None:
            calls.append((x, y, text, attr))

    def _fg_of(attr: int, table: dict[int, tuple[int, int]]) -> int:
        pid = (attr >> 8) & 0xFF
        return table[pid][0] if pid in table else -1

    def _make_screen(theme_name: str) -> tuple[cs.CursesScreen, dict[int, tuple[int, int]]]:
        tbl: dict[int, tuple[int, int]] = {}
        tables[theme_name] = tbl
        cur_table["ref"] = tbl
        return cs.CursesScreen(_DummyStdscr(), theme=theme_name), tbl

    rules = InProcessRules()
    state = new_game(rules, seed=12)
    rdef = rules.define()
    scr, tbl_pipboy = _make_screen("pipboy_green")

    # Outside render_map: Fallout theme applies (yellow -> brass x179, brown -> old rust x173).
    cur_table["ref"] = tbl_pipboy
    assert _fg_of(scr._attr("yellow", False, False), tbl_pipboy) == 179
    assert _fg_of(scr._attr("brown", False, False), tbl_pipboy) == 173

    # Health colors stay as they are: this theme would turn the brightest green (77) into 65.
    assert _fg_of(scr._attr("x77", False, False), tbl_pipboy) != 77
    assert _fg_of(scr._glow_attr("x77", False, False), tbl_pipboy) == 77
    assert _fg_of(scr._glow_attr("x167", False, False), tbl_pipboy) == 167

    # Inside render_map: raw world colors are used for visible and dim remembered tiles.
    lvl = state.current_level()
    px, py = state.player().pos[1], state.player().pos[2]
    lvl.set_tile(px + 1, py, "wall")
    lvl.visible.discard((px + 1, py))
    lvl.memory.add(lvl.index(px + 1, py))
    lvl.set_tile(px + 2, py, "floor")
    lvl.visible.add((px + 2, py))

    wall_color = next(str(t.get("color", "white")) for t in rdef["terrain"] if t["id"] == "wall")
    scr_classic, tbl_classic = _make_screen("classic")
    expected_dim_wall_fg = _fg_of(scr_classic._attr(wall_color, False, True), tbl_classic)
    expected_yellow_fg = _fg_of(scr_classic._attr("yellow", False, False), tbl_classic)

    cur_table["ref"] = tbl_pipboy
    calls.clear()
    render_map(scr, state, rdef, theme="pipboy_green")
    assert not scr._bypass_visual_theme
    assert calls

    # QuestMarker.draw() also keeps raw world colors.
    marker = QuestMarker(5, 5)
    cur_table["ref"] = tbl_pipboy
    calls.clear()
    marker.draw(scr, state, steady=True)
    pipboy_marker = [(x, y, txt, _fg_of(a, tbl_pipboy)) for x, y, txt, a in calls]
    cur_table["ref"] = tbl_classic
    calls.clear()
    marker.draw(scr_classic, state, steady=True)
    classic_marker = [(x, y, txt, _fg_of(a, tbl_classic)) for x, y, txt, a in calls]
    assert pipboy_marker and pipboy_marker == classic_marker
    assert not scr._bypass_visual_theme

    # Compare every rendered map cell under pipboy_green vs classic (including dim remembered).
    cur_table["ref"] = tbl_pipboy
    calls.clear()
    render_map(scr, state, rdef, theme="pipboy_green")
    pipboy_map = [(x, y, txt, _fg_of(a, tbl_pipboy)) for x, y, txt, a in calls]
    cur_table["ref"] = tbl_classic
    calls.clear()
    render_map(scr_classic, state, rdef, theme="classic")
    classic_map = [(x, y, txt, _fg_of(a, tbl_classic)) for x, y, txt, a in calls]
    assert pipboy_map == classic_map
    assert any(fg == expected_dim_wall_fg for _, _, _, fg in pipboy_map)

    # Fallout theme resumes immediately after render_map.
    cur_table["ref"] = tbl_pipboy
    assert _fg_of(scr._attr("yellow", False, False), tbl_pipboy) == 179
    assert _fg_of(scr._attr("brown", False, False), tbl_pipboy) == 173

    # Accessibility theme (monochrome) still remaps map cells.
    scr_mono, tbl_mono = _make_screen("monochrome")
    calls.clear()
    render_map(scr_mono, state, rdef, theme="monochrome")
    mono_allowed = {
        _fg_of(scr_mono._attr("white", False, False), tbl_mono),
        _fg_of(scr_mono._attr("white", False, True), tbl_mono),
    }
    assert calls and all(_fg_of(a, tbl_mono) in mono_allowed for _, _, _, a in calls)
    assert expected_yellow_fg != 179


def test_the_help_shows_every_line_in_full_on_a_small_terminal() -> None:
    rules = InProcessRules()
    seen: list[str] = []

    class _Pages(BufferScreen):
        def get_key(self) -> str:
            seen.append(self.render_text())
            return super().get_key()

    keys = [" ", " "]
    engine = GameEngine(new_game(rules, seed=3), rules, _Pages(80, 25, keys=keys))
    assert engine.handle_player_key("?") == 0 and not engine.screen._keys
    assert "stairs," in seen[0] and "(asks if several, waits if none)" in seen[0]
    assert "quit without saving" in seen[1] and "this help screen" in seen[1]
    wide = BufferScreen(149, 60)
    assert not render_help(wide)
    for line in filter(None, (row.strip(" │·├┤┃┌┐└┘") for row in wide.render_text().split("\n"))):
        if "  : " in line:
            assert line in "\n".join(seen)


@pytest.mark.parametrize(
    ("answer", "quits"),
    [("y", True), ("Y", True), ("n", False), ("ENTER", False), ("ESC", False), ("Q", False)],
)
def test_quitting_without_a_save_asks_first(answer: str, quits: bool) -> None:
    rules = InProcessRules()
    saves: list[GameState] = []
    screen = BufferScreen(80, 25, keys=["SCROLL_DOWN", answer])
    engine = GameEngine(new_game(rules, seed=3), rules, screen, on_save=saves.append)
    engine.running = True
    assert engine.handle_player_key("Q") == 0
    assert "Quit without saving? [y/N]" in screen.render_text()
    assert engine.running is not quits
    assert not saves and engine.state.turn == 0
