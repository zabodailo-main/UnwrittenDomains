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
    scr = BufferScreen(80, 25, keys=[" ", "i", " ", "X", "ESC", "C", "ESC", "?", " ", "l", "Q"])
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


def test_adaptive_hint_bars_pack_complete_labels_by_width() -> None:
    from udom.ui.views.gm_chat import _format_focused_chat_footer, render_gm_chat
    from udom.ui.views.status import format_hint_bar, render_status

    items = ("[hjkl] move", "[@] char", "[/] gm", "[i] inv", "[K] codex")
    narrow = format_hint_bar(items, 28)
    assert narrow == "[hjkl] move  [@] char"
    assert "[/]" not in narrow or narrow.endswith("[/] gm")
    assert format_hint_bar(items, 5) == "[hjkl"

    rules = InProcessRules()
    state = new_game(rules, seed=21)
    rdef = rules.define()

    scr80 = BufferScreen(80, 25)
    render_status(scr80, state, rdef)
    bar80 = scr80.row_text(24).rstrip()
    assert "[hjkl] move" in bar80
    assert "[C] chron" in bar80
    assert "[S] save" in bar80
    assert len(bar80) <= 80

    scr150 = BufferScreen(150, 25)
    render_status(scr150, state, rdef)
    bar150 = scr150.row_text(24).rstrip()
    for token in ("[\\] pin", "[g] get", "[e] equip", "[q] use", "[z] abil"):
        assert token in bar150

    scr_chat = BufferScreen(160, 35)
    render_gm_chat(scr_chat, state, rules, model="offline", focused=True, pinned=True)
    chat_footer = scr_chat.row_text(34)
    for token in ("[ENTER] send", "/pin", "/draw", "/model", "/think", "/god", "Tab/ESC"):
        assert token in chat_footer

    compact59 = _format_focused_chat_footer(59)
    assert len(compact59) <= 59
    for token in ("/pin", "/draw", "/model", "/think", "/god"):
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
    assert "[X] look" in _MAIN_SCREEN_HINTS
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
    player.equipment["ranged"] = bow.id
    player.equipment["missile"] = arrows.id

    # Seed a gallery portrait for Goblin so looking shows it in GM chat (no duplicate on re-render).
    rgb = base64.b64encode(bytes([90, 200, 90] * 16)).decode("ascii")
    thumb = {"w": 4, "h": 4, "pixel_aspect": 1, "rgb": rgb}

    shots: list[str] = []

    class _CaptureScreen(BufferScreen):
        def get_key(self) -> str:
            shots.append(self.render_text())
            return super().get_key()

    # 1. Pinned wide screen (130x35): Tab jumps to Goblin, picture renders live in GM chat,
    #    then 'z' lists ONLY remote abilities (no Power Strike / Second Wind / Mend Wounds)
    #    and zaps immediately without re-aiming.
    scr_z = _CaptureScreen(130, 35, keys=["\t", "z", "a"])
    eng_z = GameEngine(state, rules, scr_z, settings={"gm_chat_pinned": True})
    eng_z.illustrator._gallery_dir = tmp_path / "gal"
    eng_z.illustrator._gallery = {"goblin scout": thumb}
    eng_z.illustrator._load_gallery = lambda _st: eng_z.illustrator._gallery  # type: ignore[method-assign]
    cost_z = eng_z.handle_player_key("X")
    assert cost_z > 0
    assert foe.stats["hp"] < 25.0
    assert "[t] shoot" in shots[0] and "[z] zap" in shots[0] and "[ESC] done" in shots[0]
    assert "Goblin Raider" in shots[1]
    assert "d=2, LOS" in shots[1]
    assert "Illustration:" not in shots[1] and "Goblin Scout" in shots[1]
    ability_screen = shots[2]
    assert "Remote Abilities" in ability_screen
    assert "Arcane Bolt" in ability_screen
    assert "Power Strike" not in ability_screen
    assert "Second Wind" not in ability_screen
    assert "Mend Wounds" not in ability_screen
    art_entries = [m for m in state.gm_chat_history if m.get("kind") == "art"]
    assert len(art_entries) == 1

    # 2. Unpinned 80x25: Tab jumps to Goblin, 't' opens ranged-only picker and shoots target.
    foe.stats["hp"] = 25.0
    shots.clear()
    scr_t = _CaptureScreen(80, 25, keys=["\t", "t", "ENTER"])
    eng_t = GameEngine(state, rules, scr_t, settings={"gm_chat_pinned": False})
    eng_t.illustrator._gallery_dir = tmp_path / "gal"
    eng_t.illustrator._gallery = {"goblin scout": thumb}
    eng_t.illustrator._load_gallery = lambda _st: eng_t.illustrator._gallery  # type: ignore[method-assign]
    cost_t = eng_t.handle_player_key("X")
    assert cost_t > 0
    assert "[t] shoot" in shots[0] and "[z] zap" in shots[0] and "[ESC] done" in shots[0]
    assert "Shoot at Target" in shots[2]
    assert "Short Bow" in shots[2]
    # Still only 1 art entry because Goblin was already the most recent art entry.
    assert len([m for m in state.gm_chat_history if m.get("kind") == "art"]) == 1
