"""Automated UI aesthetics, layout alignment, color separation, and footer invariants."""

from __future__ import annotations

import pytest
from tests.ui.gallery import gallery, sample_world, snapshot

from udom.config import load_settings
from udom.engine.game import GameEngine, new_game, render_help
from udom.gods.codex import Codex
from udom.gods.religion import compute_divine_effects
from udom.legacy.legends import LegendEntry
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen, Cell
from udom.ui.views.chronicle import render_chronicle
from udom.ui.views.codex import render_codex
from udom.ui.views.gm_chat import (
    compute_chat_layout,
    render_folded_chat,
    render_gm_chat,
    run_model_picker,
)
from udom.ui.views.inventory import render_inventory
from udom.ui.views.legends import render_legends
from udom.ui.views.levelup import (
    render_character_sheet,
    render_levelup_skill_step,
    render_levelup_stat_step,
)
from udom.ui.views.log import render_message_history
from udom.ui.views.radial import render_radial_menu
from udom.ui.views.settings import render_settings

SIZES: tuple[tuple[int, int], ...] = (
    (80, 25),
    (106, 30),
    (130, 35),
    (149, 39),
    (180, 45),
)
SIDE_SIZES: tuple[tuple[int, int], ...] = (
    (106, 30),
    (130, 35),
    (149, 39),
    (180, 45),
)
EXIT_KEYWORDS: tuple[str, ...] = ("close", "esc", "cancel", "map", "return", "back")


def _assert_balanced_delimiters(line: str, context: str) -> None:
    """Fail if ``[]`` or ``()`` are unbalanced (catches mid-label/mid-title clipping)."""
    for open_ch, close_ch in (("[", "]"), ("(", ")")):
        depth = 0
        for ch in line:
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                assert depth >= 0, f"Unmatched {close_ch!r} in {context}: {line!r}"
        assert depth == 0, f"Unclosed {open_ch!r} in {context}: {line!r}"


def test_all_screen_footers_and_headers_have_balanced_delimiters_and_exit_hints() -> None:
    rules, state, budget = sample_world()
    rdef = rules.define()
    codex = Codex.from_game(rdef, rules.laws_metadata(), state.pantheon, state.codex_history)
    settings = load_settings()
    legends = [
        LegendEntry(
            run_id="run_1",
            seed=123,
            player_name="Torin",
            player_race="dwarf",
            player_class="fighter",
            world_name="The Frostbell Ossuary",
            turn=42,
            cause_of_death="Slain by Barrow Wight",
            highlights=["Rang the Glacier Bell"],
        )
    ]

    for w, h in SIZES:
        ctx = f"{w}x{h}"

        # Main screen (unpinned).
        scr = BufferScreen(w, h)
        GameEngine(state, rules, scr, settings={"gm_chat_pinned": False}).render()
        _assert_balanced_delimiters(scr.row_text(h - 1), f"main {ctx}")

        # Pinned GM chat: focused/unfocused, scrolled/unscrolled.
        for focused in (True, False):
            for scroll in (0, 5):
                s_chat = BufferScreen(w, h)
                render_gm_chat(
                    s_chat,
                    state,
                    rules,
                    budget=budget,
                    model="gemini-4-hydrogen-medium",
                    focused=focused,
                    scroll_offset=scroll,
                    show_reasoning=True,
                )
                _, _, (_, cy, _, ch) = compute_chat_layout(w, h)
                _assert_balanced_delimiters(
                    s_chat.row_text(cy), f"gm_chat hdr f={focused} s={scroll} {ctx}"
                )
                footer = s_chat.row_text(cy + ch - 1)
                _assert_balanced_delimiters(footer, f"gm_chat ftr f={focused} s={scroll} {ctx}")
                if focused:
                    assert any(k in footer.lower() for k in EXIT_KEYWORDS), (
                        f"Missing exit hint in focused gm_chat {ctx}: {footer!r}"
                    )

        # Overlays & modal views.
        overlays: list[tuple[str, BufferScreen]] = []

        s_set = BufferScreen(w, h)
        render_settings(s_set, settings, budget)
        overlays.append(("settings", s_set))

        s_cod = BufferScreen(w, h)
        render_codex(s_cod, codex)
        overlays.append(("codex", s_cod))

        s_chr = BufferScreen(w, h)
        render_chronicle(s_chr, state)
        overlays.append(("chronicle", s_chr))

        s_log = BufferScreen(w, h)
        render_message_history(s_log, state)
        overlays.append(("msg_log", s_log))

        s_leg = BufferScreen(w, h)
        render_legends(s_leg, legends)
        overlays.append(("legends", s_leg))

        s_char = BufferScreen(w, h)
        render_character_sheet(s_char, state, rules)
        overlays.append(("char_sheet", s_char))

        s_lstat = BufferScreen(w, h)
        render_levelup_stat_step(s_lstat, state, rdef)
        overlays.append(("levelup_stat", s_lstat))

        s_lskill = BufferScreen(w, h)
        render_levelup_skill_step(s_lskill, state, rdef)
        overlays.append(("levelup_skill", s_lskill))

        s_rad = BufferScreen(w, h)
        render_radial_menu(s_rad)
        overlays.append(("radial", s_rad))

        s_inv = BufferScreen(w, h)
        render_inventory(s_inv, state, prompt="[any key] close")
        overlays.append(("inventory", s_inv))

        s_hlp = BufferScreen(w, h)
        render_help(s_hlp)
        overlays.append(("help", s_hlp))

        s_mdl = BufferScreen(w, h, keys=["ESC"])
        run_model_picker(
            s_mdl,
            [("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)")],
            "gemini-4-hydrogen-medium",
        )
        overlays.append(("model_picker", s_mdl))

        for name, o_scr in overlays:
            ftr = o_scr.row_text(h - 1)
            _assert_balanced_delimiters(ftr, f"{name} {ctx}")
            assert any(k in ftr.lower() for k in EXIT_KEYWORDS), (
                f"Missing exit hint in {name} {ctx}: {ftr!r}"
            )

    # Settings at 80x25 with all budget roles must keep both save and close hints.
    s_set80 = BufferScreen(80, 25)
    render_settings(s_set80, settings, budget)
    ftr80 = s_set80.row_text(24)
    assert "[s] save" in ftr80
    assert "close" in ftr80.lower()
    assert "[o] AI Models     : Balanced (default) 3/6" in s_set80.render_text()


def test_split_pane_gutter_focus_cues_and_scroll_badge() -> None:
    rules, state, budget = sample_world()

    for w, h in SIDE_SIZES:
        mode, (_, _, mw, _), (_, cy, cw, ch) = compute_chat_layout(w, h)
        assert mode == "side"

        # Focused chat state.
        s_on = BufferScreen(w, h)
        render_gm_chat(
            s_on,
            state,
            rules,
            budget=budget,
            model="gemini-4-hydrogen-medium",
            focused=True,
            scroll_offset=5,
            show_reasoning=True,
        )
        for y in range(h):
            div = s_on._cells[y][mw]
            gutter = s_on._cells[y][mw + 1]
            assert div.ch == "|" and div.color == "cyan" and div.bold is True
            assert gutter.ch == " ", f"Text bled into gutter at {w}x{h} row {y}"
        hdr_on = s_on.row_text(cy)[mw + 2 : mw + 2 + cw]
        assert "[+5]" in hdr_on
        _assert_balanced_delimiters(hdr_on, f"focused header {w}x{h}")
        assert "> _" in s_on.row_text(cy + ch - 2)
        left_on = "\n".join(s_on.row_text(y)[:mw] for y in range(h))
        assert ".. Game Master" not in left_on
        assert ".. Log .." not in left_on

        # Unfocused chat state (map focused).
        s_off = BufferScreen(w, h)
        render_gm_chat(
            s_off,
            state,
            rules,
            budget=budget,
            model="gemini-4-hydrogen-medium",
            focused=False,
            scroll_offset=5,
            show_reasoning=True,
        )
        for y in range(h):
            div = s_off._cells[y][mw]
            gutter = s_off._cells[y][mw + 1]
            assert div.ch == "|" and div.color == "grey" and div.dim is True
            assert gutter.ch == " ", f"Text bled into gutter at {w}x{h} row {y}"
        assert "> _" not in s_off.row_text(cy + ch - 2)
        in_off = s_off.row_text(cy + ch - 2)[mw + 2 : mw + 2 + cw]
        ftr_off = s_off.row_text(cy + ch - 1)[mw + 2 : mw + 2 + cw]
        assert "[MAP FOCUS]" in ftr_off
        assert "[C-w w]" not in in_off  # no redundant duplicate badge on consecutive rows


def test_rulers_use_dim_dots_and_console_colors_stay_separated() -> None:
    rules, state, _ = sample_world()
    state.gm_commentary = (
        '```json { "gm_commentary": '
        '"Frost-rimmed iron groans in the dark, smelling of wet copper and pine. '
        'A sharp chill warns that teeth are waiting beyond the next archway." } ```'
    )
    state.gm_chat_history = [
        {"turn": 1, "role": "user", "kind": "chat", "text": "USER_LINE_CHECK"},
        {"turn": 1, "role": "gm", "kind": "chat", "text": "REPLY_LINE_CHECK"},
        {"turn": 2, "role": "gm", "kind": "narrator", "text": "NARRATOR_LINE_CHECK"},
    ]

    for w, h in SIZES:
        state.player().state.pop("gm_told", None)  # Tell the long description each time.
        scr = BufferScreen(w, h)
        GameEngine(
            state, rules, scr, settings={"gm_chat_pinned": False, "theme": "classic"}
        ).render()
        full = scr.render_text()
        assert "```" not in full
        assert "gm_commentary" not in full
        assert "----" not in full

        assert ".. Log " not in full
        gm_hdr_y = next(y for y in range(h) if ".. Game Master " in scr.row_text(y))
        # The line above the chat shows the hero's health, so it isn't dimmed.
        assert scr._cells[gm_hdr_y][0].ch == "." and scr._cells[gm_hdr_y][0].dim is False

        # Log lines stay green and GM text yellow, though they stand in one list.
        gm_line = f"GM: {state.gm_commentary[:20]}"
        for needle, expected in (("> You equip", "green"), (gm_line, "yellow")):
            y = next(ry for ry in range(gm_hdr_y, h) if needle in scr.row_text(ry))
            assert scr._cells[y][scr.row_text(y).index(needle)].color == expected

        # GM chat differentiates user (cyan), reply (white), and live narrator (yellow).
        s_chat = BufferScreen(w, h)
        render_gm_chat(s_chat, state, rules, model="offline", focused=True)
        _, _, (cx, _, _, _) = compute_chat_layout(w, h)
        for needle, expected in (
            ("USER_LINE_CHECK", "cyan"),
            ("REPLY_LINE_CHECK", "white"),
            ("NARRATOR_LINE_CHECK", "yellow"),
        ):
            y = next(ry for ry in range(h) if needle in s_chat.row_text(ry))
            x = s_chat.row_text(y).index(needle)
            assert x >= cx
            assert s_chat._cells[y][x].color == expected


def test_fairy_frames_animate_without_corrupting_content() -> None:
    from udom.ui.views.death import render_death
    from udom.ui.views.frame import wait_animated_key

    rules, state, _ = sample_world()
    rdef = rules.define()
    codex = Codex.from_game(rdef, rules.laws_metadata(), state.pantheon, state.codex_history)

    for w, h in ((80, 25), (149, 39)):
        for name, draw_fn, marker in (
            ("death", lambda s, t: render_death(s, state, tick=t), "HERE LIES"),
            ("codex", lambda s, t: render_codex(s, codex, tick=t), "Codex"),
            ("chronicle", lambda s, t: render_chronicle(s, state, tick=t), "Chronicle"),
            ("legends", lambda s, t: render_legends(s, [], tick=t), "Hall of Legends"),
            ("log", lambda s, t: render_message_history(s, state, tick=t), "Message Log"),
            ("help", lambda s, t: render_help(s, tick=t), "Help"),
        ):
            s0 = BufferScreen(w, h)
            s1 = BufferScreen(w, h)
            draw_fn(s0, 0)
            draw_fn(s1, 1)
            t0 = s0.render_text()
            t1 = s1.render_text()
            assert marker in t0 and marker in t1, f"{name} lost title {w}x{h}"
            assert t0 != t1, f"{name} did not animate between tick 0 and 1 ({w}x{h})"
            assert "----" not in t0 and "----" not in t1
            _assert_balanced_delimiters(s0.row_text(0), f"{name} top {w}x{h}")
            _assert_balanced_delimiters(s0.row_text(h - 1), f"{name} ftr {w}x{h}")

    # wait_animated_key advances ticks on supports_animation=True until key arrives.
    class _AnimScreen(BufferScreen):
        supports_animation = True

        def poll_key(self, timeout_ms: int = 0) -> str | None:
            return super().poll_key(timeout_ms)

    seen_ticks: list[int] = []
    anim_scr = _AnimScreen(80, 25)
    polls = [None, None, "ENTER"]

    def _poll(_ms: int = 0) -> str | None:
        return polls.pop(0)

    anim_scr.poll_key = _poll  # type: ignore[method-assign]
    key, end_tick = wait_animated_key(anim_scr, seen_ticks.append, tick_ms=1)
    assert key == "ENTER"
    assert end_tick == 2
    assert seen_ticks == [0, 1, 2]


def test_status_hud_colored_mini_bars_and_glitter() -> None:
    from udom.ui.views.status import format_status_lines, render_status

    rules, state, _ = sample_world()
    rdef = rules.define()
    player = state.player()
    player.stats["hp"] = 30.0
    player.stats["hp_max"] = 30.0
    player.stats["pp"] = 10.0
    player.stats["pp_max"] = 20.0
    player.stats["xp"] = 27.0
    player.stats["level"] = 1.0

    # At 80 cols: a row of bars, and all other stats below it.
    player.state["needs"] = {"food": 80.0, "water": 25.0, "sleep": 4.0}
    s80 = BufferScreen(80, 25)
    stat_line, _ = format_status_lines(state, rdef)
    render_status(s80, state, rdef, tick=0)
    bars, row80 = s80.row_text(21), s80.row_text(22)
    assert stat_line[:35].split() == row80.split()[:6]
    assert "Au:" in row80
    for label, color in (
        ("HP:30/30 █", "green"),
        ("PP:10/20 █", "cyan"),
        ("Food:80 █", "x94"),
        ("Water:25 █", "yellow"),
        ("Sleep:4 █", "red"),
    ):
        if label.startswith("HP"):
            label = label[:-2]  # A full bar glitters.
        assert s80._cells[21][bars.index(label) + len(label) - 1].color == color

    # At 149 cols: colored mini-bars + dynamic HP color thresholds + animated glitter.
    for hp_val, expected_col in ((30.0, "green"), (14.0, "yellow"), (5.0, "red")):
        player.stats["hp"] = hp_val
        s = BufferScreen(149, 39)
        render_status(s, state, rdef, tick=0)
        row = s.row_text(35)
        assert s._cells[35][row.index("HP:")].color == expected_col
        assert s._cells[35][row.index("PP:")].color == "cyan"
        assert s._cells[36][s.row_text(36).index("XP:")].color == "x230"

    # At 90 cols (side-pane width), the ivory XP bar fits too.
    player.stats["hp"] = 24.0
    player.stats["hp_max"] = 79.0
    player.stats["pp"] = 14.0
    player.stats["pp_max"] = 72.0
    player.stats["xp"] = 1189.0
    player.stats["level"] = 9.0
    s90 = BufferScreen(90, 25)
    render_status(s90, state, rdef, tick=0)
    row90 = s90.row_text(22)
    xp_idx = row90.index("XP:1189/1200")
    assert s90._cells[22][xp_idx].color == "x230"
    assert any(ch in row90[xp_idx : xp_idx + 18] for ch in "█░▓")

    s_t0 = BufferScreen(149, 39)
    s_t1 = BufferScreen(149, 39)
    render_status(s_t0, state, rdef, tick=0)
    render_status(s_t1, state, rdef, tick=1)
    assert s_t0.row_text(37) != s_t1.row_text(37)
    _assert_balanced_delimiters(s_t0.row_text(37), "status meta glitter")


def test_genesis_theme_screen_aesthetics_across_sizes() -> None:
    from udom.engine.rng import Rng
    from udom.ui.views.genesis import render_genesis_theme_screen, roll_seed_themes

    themes = roll_seed_themes(Rng(123), 8)
    for w, h in ((80, 25), (106, 30), (140, 40)):
        for has_ai in (False, True):
            scr = BufferScreen(w, h)
            render_genesis_theme_screen(
                scr,
                themes,
                tick=1,
                has_ai=has_ai,
                ai_generated=has_ai,
                status_note="Rolled 8 fresh themes." if not has_ai else "AI imagined 8 new themes.",
            )
            ftr = scr.row_text(h - 1)
            _assert_balanced_delimiters(ftr, f"genesis footer {w}x{h} ai={has_ai}")
            bottom_y = h - 2
            content = "\n".join(scr.row_text(y) for y in range(bottom_y))
            for idx, (name, desc) in enumerate(themes):
                assert f"{"abcdefgl"[idx]}) {name}" in content
                assert desc in content, f"Description clipped at {w}x{h}: {desc!r}"
            assert "t) Type your own theme" in content
            assert "r) Surprise me" in content
            assert "n) Reroll 8 fresh themes" in content
            if has_ai:
                assert "i) Imagine 8 new themes with AI" in content
                assert "[AI]" in content
            else:
                assert "i) Imagine" not in content
            # Every content line must keep the right dot border intact.
            for y in range(1, bottom_y):
                assert scr._cells[y][w - 1].ch in ".:*+"
            # Bottom rail must not be overwritten by content/status note.
            assert scr._cells[bottom_y][0].ch in ".*+"


def test_altar_screen_animation_picture_and_aesthetics(tmp_path) -> None:
    import base64

    from udom.gm.illustrator import Illustrator
    from udom.ui.views.altar import render_altar_screen, run_altar_prompt

    rules, state, _ = sample_world()
    rdef = rules.define()
    god = {
        "id": "korr",
        "name": "Korr the Pale Hound",
        "domain": "hunt",
        "altar_color": "magenta",
        "likes": ["combat", "beast"],
    }
    state.piety["korr"] = 14

    for w, h in ((80, 25), (106, 30), (140, 40)):
        s0 = BufferScreen(w, h)
        s1 = BufferScreen(w, h)
        render_altar_screen(s0, state, rdef, god, input_buf="Strength", tick=0)
        render_altar_screen(s1, state, rdef, god, input_buf="Strength", tick=1)
        assert s0.render_text() != s1.render_text()
        txt = s0.render_text()
        assert "Altar of Korr the Pale Hound" in txt
        assert "Domain: Hunt" in txt and "Favor: 14" in txt
        assert "Offer a prayer to Korr the Pale Hound:" in txt
        assert "> Strength_" in txt
        _assert_balanced_delimiters(s0.row_text(h - 1), f"altar footer {w}x{h}")
        bottom_y = h - 2
        assert s0._cells[bottom_y][0].ch in ".*+"
        for y in range(1, bottom_y):
            assert s0._cells[y][w - 1].ch in ".:*+"

    # Cached altar/god picture renders via Illustrator.peek_picture without mutating chat.
    rgb = base64.b64encode(bytes([200, 120, 200] * 16)).decode("ascii")
    thumb = {"w": 4, "h": 4, "pixel_aspect": 1, "rgb": rgb}
    ill = Illustrator(gallery_dir=tmp_path / "gal")
    ill._gallery = {"altar": thumb}
    chat_len = len(state.gm_chat_history)
    found = ill.peek_picture(state, rdef, ["Korr the Pale Hound", "Altar"])
    assert found is not None and found[1] == "Altar"
    assert len(state.gm_chat_history) == chat_len

    s_pic = BufferScreen(80, 25)
    render_altar_screen(
        s_pic, state, rdef, god, input_buf="Mercy", tick=2, thumb=found[0], thumb_label=found[1]
    )
    assert "[Altar]" in s_pic.render_text()

    # Prompt handles typing, scroll ignore, backspace, and submit cleanly.
    inp = BufferScreen(
        80,
        25,
        keys=["S", "t", "SCROLL_UP", "r", "x", "BACKSPACE", "e", "n", "ENTER"],
    )
    assert run_altar_prompt(inp, state, rdef, god, illustrator=ill) == "Stren"


def test_altar_menu_and_character_sheet_faith_aesthetics() -> None:
    from udom.gen.fallback._common import spawn_entity_from_template
    from udom.gods.piety import PietyTracker
    from udom.gods.religion import sync_player_divine_state
    from udom.ui.views.altar import render_altar_menu, run_altar_menu
    from udom.ui.views.levelup import render_character_sheet

    rules, state, _ = sample_world()
    rdef = rules.define()
    state.pantheon = [
        {"id": "korr", "name": "Korr the Pale Hound", "domain": "war", "altar_color": "magenta"},
        {"id": "solen", "name": "Solen the Lantern", "domain": "mercy", "altar_color": "yellow"},
    ]
    state.piety = {"korr": 55, "solen": -30}
    sync_player_divine_state(state)
    tracker = PietyTracker(rdef)

    for w, h in ((80, 25), (106, 30), (140, 40)):
        for mode in ("menu", "convert", "desecrate"):
            scr = BufferScreen(w, h)
            render_altar_menu(
                scr,
                state,
                rdef,
                state.pantheon[0],
                mode=mode,
                tracker=tracker,
                tick=0,
            )
            txt = scr.render_text()
            assert "Altar of Korr the Pale Hound" in txt
            _assert_balanced_delimiters(scr.row_text(h - 1), f"altar {mode} footer {w}x{h}")

        shattered = BufferScreen(w, h)
        render_altar_menu(shattered, state, rdef, None, shattered=True, mode="menu", tick=1)
        assert "Shattered Altar" in shattered.render_text()

        cs = BufferScreen(w, h)
        render_character_sheet(cs, state, rules, tick=0)
        cs_txt = cs.render_text()
        assert "Faith:" in cs_txt and "Korr:Devoted" in cs_txt
        _assert_balanced_delimiters(cs.row_text(h - 1), f"char sheet footer {w}x{h}")

    inp = BufferScreen(80, 25, keys=["c", "a", "ENTER"])
    action, payload = run_altar_menu(inp, state, rdef, state.pantheon[0], tracker=tracker)
    assert (action, payload) == ("convert", "solen")

    # The last find in a full pack can be offered, and ENTER doesn't offer what is worn.
    player = state.player()
    swords = [t for t in rdef["item_templates"] if t["id"] == "short_sword"]
    items = [
        spawn_entity_from_template(state.entities, "item", swords[0], None, None, None)
        for _ in range(40)
    ]
    for n, item in enumerate(items):
        item.name = f"Relic {n}"
    player.inventory[:] = [item.id for item in items]
    player.equipment.clear()
    player.equipment["main_hand"] = items[0].id
    inp = BufferScreen(140, 40, keys=["s", *["DOWN"] * 38, "ENTER"])
    chosen = run_altar_menu(inp, state, rdef, state.pantheon[0], tracker=tracker)
    assert chosen == ("sacrifice", items[39].id)
    assert "Relic 39" in inp.render_text() and "favor, favored" in inp.render_text()
    inp = BufferScreen(140, 40, keys=["s", "ENTER"])
    chosen = run_altar_menu(inp, state, rdef, state.pantheon[0], tracker=tracker)
    assert chosen == ("sacrifice", items[1].id)


def test_ranged_ammo_hud_and_inventory_aesthetics() -> None:
    from udom.ui.views.status import ranged_hud_tag

    rules = InProcessRules()
    state = new_game(rules, seed=5, class_id="archer")
    rdef = rules.define()
    tag, col = ranged_hud_tag(state.player(), state.entities, rdef)
    assert tag == "Short Bow 24" and col == "green"

    for w, h in ((80, 25), (106, 30), (140, 40)):
        inv = BufferScreen(w, h)
        render_inventory(inv, state, rules_def=rdef)
        txt = inv.render_text()
        assert "Short Bow" in txt
        assert "Iron Arrow x24" in txt
        _assert_balanced_delimiters(inv.row_text(h - 1), f"ranged inv footer {w}x{h}")

        cs = BufferScreen(w, h)
        render_character_sheet(cs, state, rules, tick=0)
        assert "Ranged: Short Bow" in cs.render_text()
        _assert_balanced_delimiters(cs.row_text(h - 1), f"ranged char footer {w}x{h}")


def test_local_setup_wizard_aesthetics() -> None:
    from udom.ai.local_setup import (
        CodeChangeProposal,
        HostSpecs,
        LocalRequirementReport,
        LocalTroubleshootReport,
        SetupProgress,
        build_fallback_setup_plan,
    )
    from udom.ui.views.local_setup import (
        render_local_setup_plan,
        render_local_setup_progress,
        render_local_setup_troubleshoot,
    )

    report = LocalRequirementReport(
        host="http://localhost:11434",
        model="phi4-mini",
        ollama_bin=None,
        daemon_online=False,
        pulled_models=(),
        missing=("ollama_binary", "model:phi4-mini"),
        specs=HostSpecs("Linux", "x86_64", 8, 14.0, 10.0, 230.0, True, False),
    )
    plan = build_fallback_setup_plan(report)
    det_prog = SetupProgress(
        stage="pull",
        stage_index=4,
        stage_total=4,
        label="Pulling 'phi4-mini'",
        detail="layer 3c168af1dea0",
        completed=int(1.8 * 1024**3),
        total=int(2.5 * 1024**3),
        speed_bps=11.0 * 1024**2,
        eta_s=65.0,
    )
    indet_prog = SetupProgress(
        stage="extract",
        stage_index=2,
        stage_total=4,
        label="Extracting Ollama",
        detail="18 files (libllama.so)",
    )
    diag = LocalTroubleshootReport(
        phase="smoke_test",
        error="timed out",
        diagnosis="Ollama dropped the Vulkan iGPU and truncated the input prompt.",
        likely_cause_type="daemon_config",
        safe_fix_action="restart_ollama_igpu",
        fix_explanation="Restart local Ollama with OLLAMA_IGPU_ENABLE=1.",
        steps_documented=(
            "Checked /tmp/udom-ollama.log",
            "Detected dropping integrated GPU",
        ),
        code_change_proposal=CodeChangeProposal(
            has_flaw=True,
            title="Oversized local prompt",
            files=("src/udom/gm/chat.py",),
            explanation="Full visible_tiles array exceeded 8k context.",
            proposed_diff_notes="Drop visible_tiles for local models.",
        ),
        consulted_agy=True,
    )
    for w, h in ((80, 25), (106, 30), (140, 40)):
        scr = BufferScreen(w, h)
        render_local_setup_plan(scr, report, plan, tick=0)
        txt = scr.render_text()
        assert "Local LLM Setup" in txt
        assert "What will be done:" in txt
        assert "Disk impact:" in txt
        assert "RAM impact:" in txt
        _assert_balanced_delimiters(scr.row_text(h - 1), f"local setup footer {w}x{h}")

        prog = BufferScreen(w, h)
        render_local_setup_progress(
            prog,
            report,
            ["[ok] Downloaded Ollama (1.42 GB)", "[ok] Server ready on http://localhost:11434"],
            progress=det_prog,
            tick=1,
        )
        ptxt = prog.render_text()
        assert "Installing Local LLM" in ptxt
        assert "Step 4/4: Pulling 'phi4-mini'" in ptxt
        assert "72.0%" in ptxt
        assert "1.80 GB / 2.50 GB" in ptxt
        _assert_balanced_delimiters(prog.row_text(h - 1), f"local progress footer {w}x{h}")
        # Ensure single in-place bar row (never flooded across log rows).
        assert ptxt.count("72.0%") == 1

        iprog = BufferScreen(w, h)
        render_local_setup_progress(
            iprog,
            report,
            ["[ok] Downloaded Ollama (1.42 GB)"],
            progress=indet_prog,
            tick=2,
        )
        assert "Step 2/4: Extracting Ollama" in iprog.render_text()
        _assert_balanced_delimiters(iprog.row_text(h - 1), f"local indet footer {w}x{h}")

        tscr = BufferScreen(w, h)
        render_local_setup_troubleshoot(
            tscr,
            report,
            diag,
            proposal_path=None,
            tick=0,
        )
        ttxt = tscr.render_text()
        assert "Local LLM Diagnostics" in ttxt
        assert "Diagnosis:" in ttxt
        assert "Checks & Evidence:" in ttxt
        assert "Code Change Proposal:" in ttxt
        _assert_balanced_delimiters(tscr.row_text(h - 1), f"local diag footer {w}x{h}")


def test_trade_screen_pictures_and_aesthetics() -> None:
    import base64

    from udom.engine.trade import ensure_merchants
    from udom.ui.views.inventory import _ICONS, _kind
    from udom.ui.views.trade import _MERCHANT_ICON, _goods, render_trade

    rules, state, _ = sample_world()
    rdef = rules.define()
    ensure_merchants(state, state.current_level(), rdef)
    merchant = next(
        (e for e in state.entities.actors_on(state.current_level_id) if e.state.get("merchant")),
        None,
    )
    if merchant is None:
        merchant = state.entities.create(
            "actor",
            "Otis the Merchant",
            "@",
            "yellow",
            pos=(state.current_level_id, 1, 1),
            state={"merchant": True},
        )
        for tpl in rdef["item_templates"][:2]:
            itm = state.entities.create(
                "item",
                tpl["name"],
                tpl.get("glyph", "!"),
                tpl.get("color", "white"),
                template_id=tpl["id"],
            )
            merchant.inventory.append(itm.id)

    state.player().inventory.clear()
    state.player().equipment.clear()
    goods = _goods(state, merchant, False, rdef)
    assert goods
    item = goods[0][0]
    icon_lines = _ICONS[_kind(item, rdef)]
    icon_marker = icon_lines[len(icon_lines) // 2].strip()
    merch_marker = _MERCHANT_ICON[2].strip()

    rgb = base64.b64encode(bytes([220, 160, 80] * 64)).decode("ascii")
    thumb = {"w": 8, "h": 8, "pixel_aspect": 1, "rgb": rgb}

    for w, h in ((80, 25), (106, 30), (140, 40), (180, 45)):
        # With picture thumbnail in right pane.
        s_pic = BufferScreen(w, h)
        render_trade(
            s_pic,
            state,
            merchant,
            rules,
            picture=thumb,
            picture_note="Picture: Test (library)",
            tick=0,
        )
        txt_pic = s_pic.render_text()
        assert merchant.name in txt_pic
        assert item.name[: min(len(item.name), w // 2 - 4)] in txt_pic
        _assert_balanced_delimiters(s_pic.row_text(h - 1), f"trade footer pic {w}x{h}")
        assert any(k in s_pic.row_text(h - 1).lower() for k in ("esc", "leave"))
        # Right border and vertical ':' divider stay intact.
        for y in range(1, h - 2):
            assert s_pic._cells[y][w - 1].ch in ".:*+"
        left_inner = 2
        right_inner = w - 2
        list_w = (right_inner - left_inner) // 2
        div_x = left_inner + list_w
        assert s_pic._cells[4][div_x].ch in "│█" and s_pic._cells[4][div_x].dim is True
        # Non-empty art characters drawn inside the right pane.
        right_art = "".join(
            s_pic.row_text(y)[div_x + 2 : right_inner] for y in range(5, min(h - 6, 15))
        )
        assert right_art.strip(), f"Expected picture art in right pane at {w}x{h}"

        # With picture=None, falls back to ASCII _ICONS.
        s_ico = BufferScreen(w, h)
        render_trade(s_ico, state, merchant, rules, picture=None, tick=1)
        assert icon_marker in s_ico.render_text(), f"Missing fallback icon at {w}x{h}"

        # Empty selling tab shows merchant picture or _MERCHANT_ICON fallback.
        s_mpic = BufferScreen(w, h)
        render_trade(
            s_mpic,
            state,
            merchant,
            rules,
            selling=True,
            merchant_picture=thumb,
            merchant_note="Picture: Merchant (library)",
        )
        assert "You have nothing to sell." in s_mpic.render_text()
        assert "Picture: Merchant" in s_mpic.render_text()
        for y in range(1, h - 2):
            assert s_mpic._cells[y][w - 1].ch in ".:*+"

        s_mico = BufferScreen(w, h)
        render_trade(s_mico, state, merchant, rules, selling=True, merchant_picture=None)
        assert merch_marker in s_mico.render_text()
        for y in range(1, h - 2):
            assert s_mico._cells[y][w - 1].ch in ".:*+"


def test_screen_decoration_themes_glitter_and_tech_aesthetics() -> None:
    from udom.ui.deco import (
        WorldDeco,
        infer_deco_theme,
        normalize_deco_name,
        resolve_world_deco,
        set_active_deco,
        validate_deco_aesthetics,
    )
    from udom.ui.views.frame import render_fairy_frame

    sizes = ((80, 25), (106, 30), (149, 39))

    # Theme inference from tech_era / world keywords, plus legacy 'fairy' normalization.
    assert normalize_deco_name("fairy") == "glitter"
    assert infer_deco_theme({"name": "Radium Frontier", "tech_era": "modern"}) == "tech"
    assert infer_deco_theme({"name": "Clockwork Theocracy"}) == "tech"
    assert infer_deco_theme({"name": "Bronze Sea", "tech_era": "ancient"}) == "glitter"
    assert infer_deco_theme({"deco_theme": "fairy"}) == "glitter"

    # Multiple imagined world palettes validate cleanly across all sizes.
    palettes = [
        ("Radium Frontier", ["green", "yellow", "white"], "modern", "tech"),
        ("Neon Spire", ["cyan", "magenta", "white"], "scifi", "tech"),
        ("Foundry Citadel", ["red", "yellow"], "blackpowder", "tech"),
        ("Single Color", ["green"], "scifi", "tech"),
        ("Drowned Kingdom", ["yellow", "cyan"], "ancient", "glitter"),
        ("Emerald Fae", ["green", "magenta"], "medieval", "glitter"),
    ]
    for title, pal, era, expected_theme in palettes:
        wc = {"name": title, "tech_era": era, "aesthetic": {"palette": pal, "motif": title}}
        deco = resolve_world_deco(wc, setting="auto")
        assert deco.theme == expected_theme
        assert deco.inner_color != deco.outer_color
        report = validate_deco_aesthetics(deco, title=title, sizes=sizes)
        assert report.ok, f"{title} failed deco aesthetics: {report.issues}"

    # Invalid identical colors are flagged by the shared validator.
    bad = validate_deco_aesthetics(WorldDeco(theme="tech", inner_color="cyan", outer_color="cyan"))
    assert not bad.ok and bad.issues

    # Active Tech decoration renders solid inner border + moving outer parallax + section dividers.
    rules, state, _ = sample_world()
    tech_deco = WorldDeco(theme="tech", inner_color="green", outer_color="yellow")
    try:
        set_active_deco(tech_deco)
        for w, h in sizes:
            s0, s1 = BufferScreen(w, h), BufferScreen(w, h)
            render_fairy_frame(s0, "Radium Terminal", tick=0, show_crest=(h >= 25))
            render_fairy_frame(s1, "Radium Terminal", tick=1, show_crest=(h >= 25))
            # Solid inner corners stay identical and inner-colored across ticks.
            for cx, cy in ((1, 1), (w - 2, 1), (1, h - 3), (w - 2, h - 3)):
                assert s0._cells[cy][cx].ch == s1._cells[cy][cx].ch
                assert s0._cells[cy][cx].color == "green"
            # Outer row 0 moves between ticks (parallax).
            assert s0.row_text(0) != s1.row_text(0)

            # Section dividers in console use solid '═' in world inner_color.
            c_scr = BufferScreen(w, h)
            render_folded_chat(c_scr, state, top=h - 10, rows=6, tick=1)
            assert "══ Game Master " in c_scr.row_text(h - 10)
            assert c_scr._cells[h - 10][0].ch == "═"
            assert c_scr._cells[h - 10][0].color == "green"
            # Bottom rail has parallax outer_color accents.
            gm_scr = BufferScreen(w, h)
            render_gm_chat(
                gm_scr, state, rules, model="offline", focused=True, hud_tick=1
            )
            mode, (_, _, mw, mh), _ = compute_chat_layout(w, h)
            if mode == "side":
                assert gm_scr._cells[0][mw].ch == "║"
                assert gm_scr._cells[0][mw].color == "green"
                assert gm_scr._cells[0][mw + 1].ch == " "
            else:
                assert "[ GM CHAT ]" in gm_scr.row_text(mh)
    finally:
        set_active_deco(None)


def test_visual_deco_themes_distinct_shapes_motion_and_speeds() -> None:
    from udom.ui.deco import (
        WorldDeco,
        deco_tick_ms,
        resolve_world_deco,
        set_active_deco,
        validate_deco_aesthetics,
    )
    from udom.ui.views.console import ruler
    from udom.ui.views.frame import render_fairy_frame
    from udom.ui.views.status import render_status

    sizes = ((80, 25), (130, 35))
    visual_decos = (
        WorldDeco(theme="pipboy", inner_color="green", outer_color="cyan"),
        WorldDeco(theme="mojave", inner_color="yellow", outer_color="red"),
        WorldDeco(theme="vault", inner_color="cyan", outer_color="yellow"),
        resolve_world_deco(color_theme="morrowind"),
        resolve_world_deco(color_theme="heroes_of_mm"),
    )
    for d in visual_decos:
        report = validate_deco_aesthetics(d, title="Vault Status", sizes=sizes)
        assert report.ok, f"{d.theme} failed deco aesthetics: {report.issues}"

    # Distinct tick speeds per theme.
    assert (
        deco_tick_ms("pipboy")
        < deco_tick_ms("mojave")
        < deco_tick_ms("tech")
        < deco_tick_ms("glitter")
        < deco_tick_ms("vault")
    )
    assert len({deco_tick_ms(d.theme) for d in visual_decos}) == len(visual_decos)

    # Auto-pairing with Fallout color themes, overridable by explicit deco setting.
    assert resolve_world_deco(setting="auto", color_theme="pipboy_green").theme == "pipboy"
    assert resolve_world_deco(setting="auto", color_theme="vegas_amber").theme == "mojave"
    assert resolve_world_deco(setting="auto", color_theme="vault_tec").theme == "vault"
    assert resolve_world_deco(setting="tech", color_theme="pipboy_green").theme == "tech"
    assert resolve_world_deco(setting="glitter", color_theme="vault_tec").theme == "glitter"

    # These two keep their own colors in a world that has a palette.
    red_world = {"deco_colors": ["red", "green"], "aesthetic": {"palette": ["red", "green"]}}
    for deco in visual_decos[3:]:
        assert deco.theme in ("ashland", "castle")
        assert resolve_world_deco(red_world, setting=deco.theme) == deco

    # Distinct inner shapes, outer motion frames, ruler glyphs, and HUD animations across all 7.
    rules, state, _ = sample_world()
    inner_rows: set[str] = set()
    outer_rows: set[str] = set()
    hud_rows_seen: set[str] = set()
    ruler_texts: set[str] = set()
    all_decos = (
        WorldDeco(theme="glitter", inner_color="yellow", outer_color="cyan"),
        WorldDeco(theme="tech", inner_color="cyan", outer_color="yellow"),
        *visual_decos,
    )
    try:
        for d in all_decos:
            set_active_deco(d)
            s0, s1 = BufferScreen(80, 25), BufferScreen(80, 25)
            render_fairy_frame(s0, "Status", tick=0, show_crest=True)
            render_fairy_frame(s1, "Status", tick=1, show_crest=True)
            outer_rows.add(s0.row_text(0))
            inner_rows.add(s0.row_text(1 if d.theme != "glitter" else 0))
            assert s0.row_text(0) != s1.row_text(0)
            ruler_texts.add(ruler(40, "Log", "", d))
            h0, h1 = BufferScreen(149, 30), BufferScreen(149, 30)
            render_status(h0, state, rules.define(), tick=0)
            render_status(h1, state, rules.define(), tick=1)
            assert h0.row_text(28) != h1.row_text(28)
            hud_rows_seen.add(h0.row_text(28))
    finally:
        set_active_deco(None)

    assert len(outer_rows) == 7
    assert len(inner_rows) == 7
    assert len(hud_rows_seen) == 6  # glitter & tech share _HUD_GLITTER
    assert len(ruler_texts) == 6  # tech & vault share '═'


def test_minimum_terminal_size_and_proportional_scaling(tmp_path, monkeypatch) -> None:
    from udom.config import (
        MIN_CHAT_PANE_WIDTH,
        MIN_MAP_PANE_WIDTH,
        MIN_TERM_HEIGHT,
        MIN_TERM_WIDTH,
        PANE_DIVIDER_WIDTH,
        ROOMY_MAP_PANE_WIDTH,
    )
    from udom.ui.views.gm_chat import _header_rows

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    assert MIN_TERM_WIDTH == 120 and MIN_TERM_HEIGHT == 30
    assert MIN_MAP_PANE_WIDTH + PANE_DIVIDER_WIDTH + MIN_CHAT_PANE_WIDTH == MIN_TERM_WIDTH

    rules, state, _ = sample_world()
    prev_mw = prev_cw = 0
    for w, h in ((120, 30), (149, 39), (180, 45)):
        mode, (_, _, mw, mh), (_, _, cw, ch) = compute_chat_layout(w, h)
        assert mode == "side"
        # The map pane grows to its roomy width first, then the chat gets every column.
        assert mw == min(ROOMY_MAP_PANE_WIDTH, MIN_MAP_PANE_WIDTH + w - MIN_TERM_WIDTH)
        assert cw >= MIN_CHAT_PANE_WIDTH
        assert mw + PANE_DIVIDER_WIDTH + cw == w
        hrows = _header_rows(cw, ch, "gemini-4-hydrogen-medium", offline=False)
        body_h = ch - hrows - 2
        assert body_h >= 14  # enough room for inline pixel-art + caption
        assert mw >= prev_mw and cw >= prev_cw
        prev_mw, prev_cw = mw, cw

    # Default GameEngine (no override) renders with GM chat ON by default, removable via '\'.
    scr = BufferScreen(120, 30)
    eng = GameEngine(state, rules, scr, settings={})
    eng.render()
    assert "[MAP FOCUS]" in scr.render_text()
    eng.handle_player_key("\\")
    assert eng.settings["gm_chat_pinned"] is False
    eng.render()
    assert "[MAP FOCUS]" not in scr.render_text()




def _art_message(width: int = 80, height: int = 60) -> dict:
    import base64

    rgb = base64.b64encode(bytes([200, 40, 40]) * (width * height)).decode()
    return {
        "role": "gm",
        "kind": "art",
        "text": "Illustration: Rusted Shield",
        "art": {"w": width, "h": height, "pixel_aspect": 1, "rgb": rgb},
    }


def test_gm_message_wraps_around_its_picture() -> None:
    from udom.ui.views.gm_chat import _wrap_history

    _, state, _ = sample_world()
    words = [f"word{i}" for i in range(400)]

    def _lines(count: int, width: int, kind: str = "narrator"):
        text = " ".join(words[:count])
        state.gm_chat_history = [{"role": "gm", "kind": kind, "text": text}, _art_message()]
        body = _wrap_history(state, width, art_rows=30)
        assert "Illustration" not in " ".join(line.text for line in body)
        name = body[-1]
        assert name.text.strip() == "Rusted Shield"
        if name.art:
            # The name stands beside the foot of its picture and touches the gap.
            assert len(name.text) == name.art_x - 2
            body[-1] = name._replace(text="")
        else:
            body.pop()
        shown = " ".join(line.text for line in body).split()
        assert shown == ["GM:" if kind == "narrator" else "[Sys]", *words[:count]]
        rows = [i for i, line in enumerate(body) if line.art]
        # The picture is whole, and nothing follows it.
        assert rows == list(range(rows[0], len(body)))
        return body, rows

    body, rows = _lines(10, 110)
    assert rows[0] == 0 and body[0].text
    for line in body:
        assert len(line.text) < line.art_x

    # A longer message starts above the picture in full width and ends beside it.
    body, rows = _lines(400, 110)
    assert rows[0] > 0 and any(line.text for line in body[-5:])
    assert max(len(line.text) for line in body[: rows[0]]) > body[-1].art_x
    assert all(len(line.text) < line.art_x for line in body[rows[0] :])

    # Narrow panes and system notices keep the picture below the text.
    for args in ((10, 69), (10, 110, "system")):
        body, _ = _lines(*args)
        assert not any(line.text and line.art for line in body)


@pytest.mark.parametrize(
    ("w", "h", "art_w", "shown"),
    [
        (154, 41, 80, None),  # Not enough columns.
        (240, 32, 80, None),  # Not enough rows.
        (184, 56, 80, 72),  # Nearly full.
        (184, 56, 60, 60),
        (240, 70, 80, 80),
    ],
)
def test_chat_picture_is_full_if_text_fits_beside_it(
    w: int, h: int, art_w: int, shown: int | None
) -> None:
    rules, state, _ = sample_world()
    words = [f"word{i}" for i in range(60)]
    state.gm_chat_history = [
        {"role": "gm", "kind": "narrator", "text": " ".join(words)},
        _art_message(art_w, 80),
    ]
    scr = BufferScreen(w, h)
    render_gm_chat(scr, state, rules, focused=False)
    _, _, (cx, cy, _, ch) = compute_chat_layout(w, h)
    pane = [scr.row_text(y)[cx:] for y in range(cy, cy + ch)]
    rows = [row for row in pane if "█" * 20 in row]
    if shown is None:
        assert 14 <= len(rows) <= min(20, ch // 2)
    else:
        assert max(row.count("█") for row in rows) == shown
        assert len(rows) == shown * 40 // art_w
    # The text stands beside it, whole and in a column of its own.
    told = " ".join(row.split("█")[0] for row in pane).split()
    assert [word for word in told if word.startswith("word")] == words
    assert "word59" in "".join(rows)
    assert all(row.index("█") >= 28 for row in rows)


@pytest.mark.parametrize(("w", "h", "shown"), [(155, 34, 0), (155, 42, 14), (186, 70, 33)])
def test_folded_chat_shows_pictures_if_it_has_the_rows(w: int, h: int, shown: int) -> None:
    rules, state, _ = sample_world()
    state.gm_chat_history = [
        {"role": "gm", "kind": "narrator", "text": "A chest stands here."},
        _art_message(80, 80),
    ]
    scr = BufferScreen(w, h)
    engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": False})
    engine._render_chat()
    rows = [scr.row_text(y) for y in range(h)]
    art = [row for row in rows if "█" * 20 in row]
    if not shown:
        assert not art
        return
    assert len(art) >= shown
    assert any("A chest stands here." in row.split("█")[0] for row in art)


@pytest.mark.parametrize(("w", "h"), [(80, 25), (155, 42)])
def test_nothing_moves_when_the_player_types_in_the_folded_chat(w: int, h: int) -> None:
    rules, state, _ = sample_world()
    seen = []
    for focused in (False, True):
        scr = BufferScreen(w, h)
        render_gm_chat(scr, state, rules, focused=focused, folded=True, input_buf="hello" * focused)
        seen.append([scr.row_text(y) for y in range(h)])
    moved = [y for y in range(h) if seen[0][y] != seen[1][y]]
    assert len(moved) == 3, "Only the title, the prompt and the key hints may change"
    assert "Game Master" in seen[1][moved[0]]
    assert "> hello" in seen[1][moved[1]] and moved[2] == h - 1


def test_side_column_keeps_needs_quiet_and_supplies_apart() -> None:
    from udom.gen.fallback._common import spawn_entity_from_template

    rules, state, _ = sample_world()
    hero = state.player()
    bow = spawn_entity_from_template(
        state.entities,
        "item",
        next(i for i in rules.define()["item_templates"] if i["id"] == "short_bow"),
        "x",
        0,
        0,
    )
    hero.inventory.append(bow.id)
    hero.equipment.clear()
    hero.equipment["ranged"] = bow.id
    hero.state["needs"] = {"food": 80.0, "water": 20.0, "sleep": 80.0}
    scr = BufferScreen(155, 42)
    GameEngine(state, rules, scr, settings={"gm_chat_pinned": False})._render_chat()
    rows = [scr.row_text(y)[:24] for y in range(42)]

    def _cell(label: str) -> tuple[int, Cell]:
        y = next(y for y, row in enumerate(rows) if label in row)
        return y, scr._cells[y][rows[y].index(label)]

    assert _cell("HP:")[1].bold and not _cell("HP:")[1].dim
    assert _cell("Food:")[1].dim and _cell("Sleep:")[1].dim
    for label, color in (("Food:", "x94"), ("Water:", "yellow"), ("Sleep:", "x55")):
        y = _cell(label)[0]
        assert scr._cells[y][rows[y].index("━")].color == color
    low = _cell("Water:")[1]
    assert low.color == "yellow" and low.bold and not low.dim, "A low need must stand out"
    assert _cell("Lv:")[1].color == _cell("XP:")[1].color
    gold = _cell("Au:")[0]
    assert not rows[gold - 1].strip(" │┤┃├") and "Short Bow 0" in rows[gold + 1]
    assert "Short Bow 0" not in scr.row_text(40), "Shown twice"


def test_a_picture_without_text_beside_it_keeps_its_size() -> None:
    rules, state, _ = sample_world()
    state.gm_chat_history = [
        {"role": "gm", "kind": "narrator", "text": "A chest stands here."},
        _art_message(44, 60),
    ]
    scr = BufferScreen(120, 45)
    render_gm_chat(scr, state, rules, focused=False)
    _, _, (cx, _, cw, _) = compute_chat_layout(120, 45)
    rows = [y for y in range(45) if "█" * 20 in scr.row_text(y)[cx:]]
    assert 44 <= cw < 70
    assert len(rows) == 30 and "█" * 44 in scr.row_text(rows[0])


def test_later_messages_fill_the_space_beside_a_picture() -> None:
    from udom.ui.views.gm_chat import _wrap_history

    _, state, _ = sample_world()

    def _gm(text: str, kind: str = "narrator") -> dict:
        return {"role": "gm", "kind": kind, "text": text}

    def _row(lines, text: str) -> int:
        return next(i for i, line in enumerate(lines) if text in line.text)

    def _wrap(*messages: dict):
        state.gm_chat_history = list(messages)
        lines = _wrap_history(state, 120, art_rows=30)
        assert all(len(line.text) < line.art_x for line in lines if line.art)
        return lines

    # The usual case in play: a short line, its picture, and then more short lines.
    before = _wrap(_gm("It enters sight."), _art_message())
    lines = _wrap(
        _gm("It enters sight."), _art_message(), _gm("It falls."), {"role": "user", "text": "Hm?"}
    )
    assert len(lines) == len(before)
    assert [_row(lines, t) for t in ("enters", "falls", "Hm?")] == [0, 1, 2]

    # Text that does not fit beside the picture goes on below it in full width.
    words = [f"word{i}" for i in range(500)]
    lines = _wrap(_art_message(), _gm(" ".join(words)))
    shown = [line for line in lines if line.text.strip() != "Rusted Shield"]
    assert len(shown) == len(lines) - 1
    assert " ".join(line.text for line in shown).split() == ["GM:", *words]
    assert lines[0].art and lines[0].text and not lines[-1].art
    assert max(len(line.text) for line in lines if not line.art) > lines[0].art_x

    # A short message is not cut in two by the name of the picture.
    fill = [_gm(f"Line {i}.") for i in range(len(before) - 3)]
    lines = _wrap(_gm("It enters."), _art_message(), *fill, _gm("tea " * 30 + "end"))
    first = _row(lines, "tea")
    assert first == len(before) and "end" in lines[first + 1].text

    # A message with its own picture, and a system notice, start below the previous picture.
    for tail in ((_gm("Next one."), _art_message()), (_gm("Next one.", "system"),)):
        lines = _wrap(_gm("First one."), _art_message(), *tail)
        assert _row(lines, "Next one.") == len(before)


def test_panel_takes_the_rows_the_map_leaves_free() -> None:

    rules, state, _ = sample_world()
    level_h = state.current_level().height
    h = level_h + 40
    scr = BufferScreen(150, h)
    render_gm_chat(scr, state, rules, focused=False)
    panel_y = next(y for y in range(h) if "In sight" in scr.row_text(y)[:14])
    assert level_h <= panel_y <= level_h + 1
    assert "Quest" in scr.row_text(panel_y)


def test_minimized_chat_grows_with_the_screen_and_leaves_the_map_its_share() -> None:
    from udom.ui.views.status import hud_rows

    rules, state, _ = sample_world()
    level_h = state.current_level().height
    for i in range(80):
        state.add_message(f"Log line {i}.")
    chat_before = map_before = 0
    for h in range(25, level_h + 60):
        scr = BufferScreen(130, h)
        GameEngine(state, rules, scr, settings={"gm_chat_pinned": False}).render()
        rows = [scr.row_text(y) for y in range(h)]
        map_h = next(y for y, row in enumerate(rows) if "Game Master" in row)
        # The bars stand beside the map, so the status has two rows less below it.
        chat_h = h - (hud_rows(h) - 2) - map_h
        assert rows[map_h + 1].strip() and rows[map_h + chat_h - 2].strip()
        assert chat_h >= chat_before and map_h >= map_before
        assert "@" in "".join(rows[:map_h])
        if map_h < level_h:
            assert chat_h <= map_h, "The chat may not push away a map that scrolls"
        elif h > level_h + 40:
            assert map_h <= level_h + 1, "Rows that the map can't use go to the chat"
        chat_before, map_before = chat_h, map_h


@pytest.mark.parametrize(
    ("w", "h"),
    [(80, 25), (101, 30), (102, 25), (120, 16), (130, 30), (131, 30), (186, 56)],
)
def test_status_stands_left_of_the_map_if_there_is_room(w: int, h: int) -> None:
    from udom.ui.views.status import side_status

    rules, state, _ = sample_world()
    level_w = state.current_level().width
    play = BufferScreen(w, h)
    GameEngine(state, rules, play, settings={"gm_chat_pinned": False}).render()
    look = BufferScreen(w, h)
    pos = state.player().pos
    assert pos is not None
    GameEngine(state, rules, look, settings={"gm_chat_pinned": False})._render_cursor(
        (pos[1] + 1, pos[2]), "Look", ["[ESC] close"]
    )
    beside = w >= level_w + 22 and h >= 20
    for scr in (play, look):
        rows = [scr.row_text(y).ljust(w) for y in range(h)]
        needs = ("Food:", "Water:", "Sleep:") if beside else ()
        labels = ("HP:", "PP:", *needs, "XP:", "St:", "Dx:", "Au:")
        for label in labels:
            assert any(label in row for row in rows), label
        assert any("In sight" in row for row in rows) is (beside and w >= level_w + 51)
        hp_y = next(y for y, row in enumerate(rows) if "HP:" in row)
        if not beside:
            assert hp_y > next(y for y, row in enumerate(rows) if "@" in row)
            continue
        side = side_status(scr, state, rules.define())
        assert side is not None
        line = side.map_left - 2
        assert 19 <= line <= 25
        lines = {row[line] for row in rows[hp_y : hp_y + 5]}
        assert lines.isdisjoint(" .#@"), "No line left of the map"
        bars = [sum(row[:line].count(ch) for ch in "━╍─") for row in rows[hp_y : hp_y + 5]]
        assert all(3 <= bar <= 10 for bar in bars), "Longer bars than below the map"
        if w > line + level_w + 3:
            assert rows[hp_y][line + level_w + 3] == rows[hp_y][line], "No line right of the map"
        assert "━" in rows[hp_y][:line]
        assert not set("█▓▒░") & set("".join(row[:line] for row in rows[hp_y : hp_y + 6])), (
            "Bars in rows above each other would melt together"
        )
        for label in labels:
            assert any(label in row[:line] for row in rows), label
        # The bars stand close together, and the map keeps its place beside them.
        assert "Sleep:" in rows[hp_y + 4]
        assert any(row[line + 2 + pos[1]] == "@" for row in rows)
        if w >= level_w + 51:
            for label in ("In sight", "Quest"):
                assert any(label in row[line + 2 + level_w :] for row in rows), label


def test_status_rows_get_wider_gaps_in_a_roomy_pane() -> None:
    from udom.ui.views.status import render_stats, render_vitals

    rules, state, _ = sample_world()
    for width, gap in ((70, 1), (80, 2)):
        scr = BufferScreen(width, 30)
        render_vitals(scr, state, rules.define(), 0, width)
        render_stats(scr, state, rules.define(), 1, width)
        vitals, stats = scr.row_text(0), scr.row_text(1)
        assert "Sleep:" in vitals and len(vitals.rstrip()) <= width
        for text, label in ((vitals, "PP:"), (stats, "Dx:")):
            before = text[: text.index(label)]
            assert len(before) - len(before.rstrip()) >= gap


@pytest.mark.parametrize(("w", "h"), [(80, 25), (106, 30), (154, 41)])
def test_full_screen_views_are_balanced(w: int, h: int) -> None:
    centered_vertically = {"backstory", "race choice", "death", "sleep", "mists", "quick menu"}
    top = 6 if h >= 28 else 2  # Below the crest.
    for name, draw in gallery().items():
        rows = [row.ljust(w)[2 : w - 2] for row in snapshot(draw, w, h)]
        used = [y for y in range(top, h - 2) if rows[y].strip()]
        assert used, f"{name} is empty at {w}x{h}"
        left = min(len(rows[y]) - len(rows[y].lstrip()) for y in used)
        right = min(len(rows[y]) - len(rows[y].rstrip()) for y in used)
        # Ragged text may end a little before the edge of its block.
        assert abs(left - right) <= max(6, w // 12), f"{name} leans at {w}x{h}: {left} | {right}"
        if name in centered_vertically and h >= 28:
            above, below = used[0] - top, h - 3 - used[-1]
            assert abs(above - below) <= 2, f"{name} is off at {w}x{h}: {above} / {below}"


HEALTH_LEVELS = (0.01, 0.1, 0.25, 0.5, 0.75, 0.99, 1.0)


def _greenness(colors: list[str]) -> float:
    """Return how far the average hue is from red (0.0) to green (1.0), as a player sees it."""
    from colorsys import rgb_to_hsv

    from udom.ui.world_theme import spec_rgb

    hues = [rgb_to_hsv(*(c / 255 for c in spec_rgb(color)))[0] * 3 for color in colors]
    return sum(hues) / len(hues)


def _shows_health(colors: list[str], health: float, context: str) -> float:
    from udom.ui.health_glow import CALM, SHADES

    assert colors, f"Nothing shows the health: {context}"
    assert set(colors) <= {*SHADES, CALM}, f"Theme colors left: {context} {set(colors)}"
    green = _greenness(colors)
    assert abs(green - health) < 0.17, f"{health:.0%} health looks {green:.0%} green: {context}"
    return green


def _set_health(state: object, share: float) -> None:
    stats = state.player().stats  # type: ignore[attr-defined]
    stats["hp_max"] = 100
    stats["hp"] = round(share * 100)


def test_moving_borders_and_the_chat_divider_show_the_health() -> None:
    from udom.ui.deco import (
        RESOLVED_DECO_THEMES,
        WorldDeco,
        _outer_perimeter,
        get_active_deco,
        set_active_deco,
    )
    from udom.ui.health_glow import GLOW
    from udom.ui.views.frame import render_fairy_frame
    from udom.ui.views.status import render_side_status, side_status
    from udom.ui.world_theme import fallback_visual_theme, register_world_themes, world_theme_ids

    concept = {"name": "Ember Court", "aesthetic": {"palette": ["cyan", "red"]}}
    register_world_themes(
        [{"universe_id": "ember", "visual_theme": fallback_visual_theme(concept, 7)}]
    )
    rules, state, _ = sample_world()
    try:
        for theme in (*RESOLVED_DECO_THEMES, *world_theme_ids()):
            set_active_deco(WorldDeco(theme, "cyan", "magenta"))
            for w, h in ((80, 25), (106, 30), (149, 39)):
                last = -1.0
                inner_before = None
                for health in HEALTH_LEVELS:
                    ctx = f"{theme} {w}x{h} at {health:.0%}"
                    _set_health(state, health)
                    GLOW.follow(None)
                    GLOW.follow(state)
                    assert get_active_deco() is not None

                    frame = BufferScreen(w, h)
                    render_fairy_frame(frame, "Pack", tick=3)
                    rim = [
                        color
                        for _, _, ch, color in _outer_perimeter(frame, h - 2)
                        if ch != " " and color.startswith("x")
                    ]
                    if len(rim) >= 20:
                        green = _shows_health(rim, health, f"border {ctx}")
                        assert green >= last - 0.02, f"More health looks redder: {ctx}"
                        assert last < 0 or green - last < 0.4, f"Sudden change: {ctx}"
                        last = green
                    inner = [(c.ch, c.color) for c in frame._cells[1]]
                    inner = [c for c in inner[1:-1] if not c[1].startswith("x")]
                    assert inner_before in (None, inner), f"Inner border changed: {ctx}"
                    inner_before = inner

                    if w == 149:
                        looks = set()
                        for tick in range(12):
                            scr = BufferScreen(w, h)
                            side = side_status(scr, state, rules.define())
                            assert side is not None
                            render_side_status(
                                scr, state, rules.define(), side, top=1, rows=20, tick=tick
                            )
                            xs = (side.map_left - 2, side.map_left + side.map_width + 1)
                            lines = [[scr._cells[y][x] for y in range(1, 21)] for x in xs]
                            for line in lines:
                                assert all(c.ch != " " and not c.bold for c in line)
                                assert sum(c.dim for c in line) >= 10, f"Too loud: {ctx}"
                                _shows_health([c.color for c in line], health, f"map {ctx}")
                            looks.add("".join(c.ch for c in lines[0]))
                        assert len(looks) > 1 or theme in ("tech", "glitter"), f"Still: {ctx}"

                    mode, (_, _, mw, mh), _ = compute_chat_layout(w, h)
                    for focused in (True, False):
                        chat = BufferScreen(w, h)
                        render_gm_chat(
                            chat, state, rules, model="offline", focused=focused
                        )
                        cells = (
                            [chat._cells[y][mw] for y in range(h)]
                            if mode == "side"
                            else chat._cells[mh]
                        )
                        assert not any(c.dim and c.ch in ".|" for c in cells)
                        _shows_health(
                            [c.color for c in cells if c.ch != " "], health, f"chat {ctx}"
                        )

                    small = BufferScreen(w, h)
                    console_top = h - 12
                    render_folded_chat(small, state, top=console_top, rows=7, tick=3)
                    for y in (console_top, console_top + 8):
                        line = [c.color for c in small._cells[y] if c.ch != " "]
                        _shows_health(line, health, f"minimized chat {ctx} row {y}")
    finally:
        register_world_themes([])
        set_active_deco(None)


def test_brightest_green_lasts_five_turns_after_healing() -> None:
    from udom.ui.health_glow import BRIGHT_TURNS, CALM, SHADES, HealthGlow

    _, state, _ = sample_world()
    now = [0.0]
    glow = HealthGlow(clock=lambda: now[0])
    row = range(60)

    def shades() -> set[str]:
        return {glow.color_at(x, 0, soft=False) for x in row}

    _set_health(state, 1.0)
    glow.follow(state)
    calm = {SHADES[-2], CALM}
    assert shades() == calm, "A loaded healthy hero starts calm"
    _set_health(state, 0.99)
    assert SHADES[-1] not in shades()
    _set_health(state, 1.0)
    for _ in range(BRIGHT_TURNS):
        assert shades() == {SHADES[-1]}
        state.turn += 1
    assert shades() == calm
    state.turn += 1
    assert shades() == calm

    # A heavy hit turns the line red over several frames, never at once.
    _set_health(state, 0.01)
    seen = [_greenness([glow.color_at(x, 0) for x in row])]
    while glow.moving:
        now[0] += 0.1
        seen.append(_greenness([glow.color_at(x, 0) for x in row]))
        assert len(seen) < 100
    assert len(seen) > 10
    assert all(0 <= a - b < 0.12 for a, b in zip(seen, seen[1:], strict=False))
    assert seen[-1] < 0.05

    state.alive = False
    assert not glow.active


@pytest.mark.parametrize(("w", "h"), [(80, 25), (106, 30), (149, 39), (186, 56)])
def test_altar_never_cuts_what_it_tells_about_the_god(w: int, h: int) -> None:
    from udom.ui.views.altar import render_altar_menu, render_altar_screen

    rules = InProcessRules()
    state = new_game(rules, seed=3)
    likes = [f"a long deed that pleases the hive, number {i}" for i in range(4)]
    god = {
        "id": "hive",
        "name": "The Kreegan Hive of Eofol",
        "domain": "hellfire, ruin, and conquering fury of war",
        "likes": likes,
    }
    state.pantheon = [god]
    state.piety = {"hive": 60}
    state.patron_god_id = "hive"

    def words(scr: BufferScreen) -> str:
        rows = [row[2:-2] for row in scr.render_text().splitlines()]  # Without the frame.
        return " ".join(" ".join(rows).split())

    menu = BufferScreen(w, h)
    render_altar_menu(menu, state, rules.define(), god)
    text = words(menu)
    summary = compute_divine_effects(state.piety, state.pantheon, "hive")["summary"]
    for part in ("with more critical hits)", "+60 [PATRON]", "[p] Pray", "[X] Desecrate altar"):
        assert part in text
    assert summary in text

    prayer = BufferScreen(w, h)
    render_altar_screen(prayer, state, rules.define(), god, input_buf="a" * 110 + " the end")
    text = words(prayer)
    assert "the end_" in text and "Offer a prayer to" in text
    assert all(like in text for like in likes)
