"""Tests for M10: Steam Deck preset, radial menu, themes/glyphs, msg log, settings, CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.ai.budget import BudgetManager
from udom.cli import build_parser
from udom.cli import main as cli_main
from udom.config import load_settings, save_settings
from udom.engine.game import GameEngine, new_game
from udom.rules.client import InProcessRules
from udom.ui.keymap import DECK_KEYMAP, DEFAULT_KEYMAP, Keymap
from udom.ui.themes import map_color_for_theme, resolve_terrain_glyph
from udom.ui.views.log import render_message_history
from udom.ui.views.map import render_map
from udom.ui.views.radial import render_radial_menu, run_radial_menu
from udom.ui.views.settings import render_settings, run_settings_view


class _FakeScreen:
    def __init__(self, keys: list[str] | None = None) -> None:
        self.width = 80
        self.height = 25
        self._keys = list(keys or ())
        self.cells: list[str] = []

    def clear(self) -> None:
        self.cells.clear()

    def put(
        self,
        x: int,
        y: int,
        text: str,
        color: str = "white",
        bold: bool = False,
        dim: bool = False,
    ) -> None:
        self.cells.append(text)

    def refresh(self) -> None:
        pass

    def get_key(self) -> str:
        return self._keys.pop(0) if self._keys else "ESC"


def test_deck_keymap_and_cli_flags() -> None:
    km = Keymap(DECK_KEYMAP)
    assert km.resolve("UP") == "move_n"
    assert km.resolve("m") == "menu"
    assert km.resolve("\t") == "menu"
    assert km.resolve("M") == "msg_log"
    assert km.resolve("=") == "settings"
    assert km.resolve("&") == "gm_action"

    parser = build_parser()
    args = parser.parse_args(["--deck", "--offline", "--seed", "7"])
    assert args.deck and args.offline and args.seed == 7


def test_radial_menu_render_and_selection() -> None:
    screen = _FakeScreen(["l", "2", "ESC"])
    render_radial_menu(screen, category_idx=0, item_idx=0)
    assert any("Quick Action Menu" in c for c in screen.cells)
    assert any("Actions" in c for c in screen.cells)

    chosen = run_radial_menu(screen)
    # Moving right switches to Items; item 2 is Inventory ('i').
    assert chosen == "i"

    # Cancel returns None.
    assert run_radial_menu(_FakeScreen(["ESC"])) is None


def test_themes_and_ascii_unicode_glyph_toggle() -> None:
    assert resolve_terrain_glyph("wall", "#", "ascii") == "#"
    assert resolve_terrain_glyph("wall", "#", "unicode") == "█"
    assert resolve_terrain_glyph("floor", ".", "unicode") == "·"

    assert map_color_for_theme("red", "monochrome") == ("white", False)
    col, bold = map_color_for_theme("grey", "high_contrast")
    assert col == "white" and not bold
    col2, bold2 = map_color_for_theme("yellow", "high_contrast")
    assert col2 == "yellow" and bold2

    rules = InProcessRules()
    state = new_game(rules, seed=12)
    screen = _FakeScreen()
    render_map(screen, state, rules.define(), glyph_mode="unicode", theme="high_contrast")
    assert screen.cells


def test_message_log_history_and_engine_bindings() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=15)
    state.add_message("First important event", importance="high")
    state.add_message("Second event")

    screen = _FakeScreen(["ESC"])
    render_message_history(screen, state, offset=0)
    assert any("Message Log" in c for c in screen.cells)
    assert any("Second event" in c for c in screen.cells)

    km = Keymap(DEFAULT_KEYMAP)
    engine = GameEngine(state, rules, _FakeScreen(["ESC"]), keymap=km)
    assert engine.handle_player_key("M") == 0


def test_settings_view_persistence_and_budget_dashboard(tmp_path: Path) -> None:
    cfg_path = tmp_path / "settings.json"
    settings = load_settings(cfg_path)
    budget = BudgetManager(caps={"gm": 10, "map": 5}, offline=False)
    budget.record("gm", {"total_tokens": 350})

    # Render dashboard check.
    scr = _FakeScreen()
    render_settings(scr, settings, budget)
    assert any("AI Budget Dashboard" in c for c in scr.cells)
    assert any("350 tokens" in c for c in scr.cells)

    # Toggle theme (default -> high_contrast), glyphs (ascii -> unicode), +5s timeout, save, exit.
    run_settings_view(
        _FakeScreen(["t", "g", "+", "s", "ESC"]),
        settings,
        budget=budget,
        path=cfg_path,
    )
    reloaded = load_settings(cfg_path)
    assert reloaded["theme"] == "high_contrast"
    assert reloaded["glyph_mode"] == "unicode"
    assert reloaded["mists_timeout_s"] == 25.0

    # Ensure save_settings writes valid JSON.
    saved_path = save_settings(reloaded, path=cfg_path)
    assert saved_path.is_file()


def test_cli_version_and_legends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert cli_main(["--legends"]) == 0
    assert "Hall of Legends is empty" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        cli_main(["--version"])
    assert exc.value.code == 0
