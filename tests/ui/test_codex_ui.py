"""Tests for the tabbed Codex UI (laws, gods, races, classes) and K keybinding."""

from __future__ import annotations

from udom.engine.game import GameEngine, new_game
from udom.gen.pipeline import DEFAULT_PANTHEON
from udom.gods.codex import Codex, CodexEntry
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.codex import render_codex


def test_codex_all_four_tabs_render() -> None:
    rules = InProcessRules()
    codex = Codex.from_game(rules.define(), rules.laws_metadata(), list(DEFAULT_PANTHEON))
    codex.record_change(
        CodexEntry(version=2, action="replace", law_id="iron_momentum", title="Iron Law", turn=50)
    )
    scr = BufferScreen(80, 25)
    render_codex(scr, codex, tab_idx=0)
    assert "Iron Momentum" in scr.render_text()
    render_codex(scr, codex, tab_idx=0, offset=10)
    assert "Iron Law" in scr.render_text()

    render_codex(scr, codex, tab_idx=1)
    assert "Solen" in scr.render_text()

    render_codex(scr, codex, tab_idx=2)
    assert "Dwarf" in scr.render_text()

    render_codex(scr, codex, tab_idx=3)
    assert "Wizard" in scr.render_text()


def test_codex_opens_via_K_key_in_engine() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=12, pantheon=list(DEFAULT_PANTHEON))
    scr = BufferScreen(80, 25, keys=["K", "2", "3", "4", "ESC", "Q"])
    eng = GameEngine(state, rules, scr)
    eng.run()
    assert scr.refresh_count >= 5
