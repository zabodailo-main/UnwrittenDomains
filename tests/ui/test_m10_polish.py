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
from udom.ui.mouse import Clicks
from udom.ui.themes import map_color_for_theme, resolve_terrain_glyph
from udom.ui.views.log import render_message_history
from udom.ui.views.map import render_map
from udom.ui.views.radial import RADIAL_CATEGORIES, render_radial_menu, run_radial_menu
from udom.ui.views.settings import render_settings, run_settings_view


class _FakeScreen:
    def __init__(self, keys: list[str] | None = None) -> None:
        self.width = 80
        self.height = 25
        self._keys = list(keys or ())
        self.cells: list[str] = []
        self.clicks = Clicks()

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
    assert km.resolve(",") == "pickup"
    assert km.resolve("\t") == "menu"
    assert km.resolve("M") == "msg_log"
    assert km.resolve("=") == "settings"
    assert km.resolve("&") == "gm_action"

    parser = build_parser()
    args = parser.parse_args(["--deck", "--offline", "--seed", "7"])
    assert args.deck and args.offline and args.seed == 7


@pytest.mark.parametrize("keys", [DEFAULT_KEYMAP, DECK_KEYMAP], ids=["default", "deck"])
def test_each_key_has_one_action_and_the_menu_uses_these_keys(keys: dict[str, list[str]]) -> None:
    bound = [key for action in keys.values() for key in action]
    assert len(bound) == len(set(bound))
    assert {key for _, items in RADIAL_CATEGORIES for _, key in items} <= set(bound)


def test_letters_around_j_move_like_a_numpad() -> None:
    km = Keymap(DEFAULT_KEYMAP)
    for letters, digits in (("yui", "789"), ("hjk", "456"), ("nm,", "123")):
        assert [km.resolve(k) for k in letters] == [km.resolve(k) for k in digits]


def test_radial_menu_render_and_selection() -> None:
    screen = _FakeScreen(["k", "2", "ESC"])
    render_radial_menu(screen, category_idx=0, item_idx=0)
    assert any("Quick Action Menu" in c for c in screen.cells)
    assert any("Actions" in c for c in screen.cells)

    chosen = run_radial_menu(screen)
    # Moving right switches to Items; item 2 is Equip ('e').
    assert chosen == "e"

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
    assert map_color_for_theme("white", "classic") == ("white", False)

    # Visual themes have distinct rusty-accented palettes, stay idempotent, and preserve
    # pixel art, urgent red alerts, and raw map world colors.
    from udom.ui.screen import BufferScreen
    from udom.ui.themes import (
        DEFAULT_THEME,
        THEMES,
        is_visual_theme,
        theme_dim_color,
        theme_label,
        theme_pinned_256,
    )

    assert DEFAULT_THEME == "pipboy_green"
    visual = ("pipboy_green", "vegas_amber", "vault_tec", "morrowind", "heroes_of_mm")
    for tid in visual:
        assert tid in THEMES
        assert is_visual_theme(tid) is True
        assert theme_label(tid) != tid
        assert theme_pinned_256(tid)
        # Pixel art half-block pairs stay untouched.
        assert map_color_for_theme("x196:x21", tid) == ("x196:x21", False)
        # Urgent red alerts stay red.
        assert map_color_for_theme("red", tid) == ("x203", False)
        assert map_color_for_theme("x203", tid) == ("x203", False)
        # Old rusty/weathered accents add non-monochrome variety.
        brown_col = map_color_for_theme("brown", tid)[0]
        mag_col = map_color_for_theme("magenta", tid)[0]
        assert brown_col != map_color_for_theme("green", tid)[0]
        assert brown_col != map_color_for_theme("white", tid)[0]
        assert mag_col != map_color_for_theme("cyan", tid)[0]
        # Idempotent under double-mapping (UI then CursesScreen._attr).
        for cname in ("white", "grey", "green", "yellow", "brown", "cyan", "blue", "magenta"):
            mapped, fbold = map_color_for_theme(cname, tid)
            assert not fbold
            assert map_color_for_theme(mapped, tid) == (mapped, False)
            assert theme_dim_color(cname, tid) == theme_dim_color(mapped, tid)
            assert theme_dim_color(cname, tid) is not None
    for tid in ("classic", "high_contrast", "monochrome"):
        assert is_visual_theme(tid) is False
    # All visual themes are visually distinct from one another.
    palettes = {tuple(map_color_for_theme(c, tid)[0] for c in ("white", "grey", "green"))
                for tid in visual}
    assert len(palettes) == 5

    rules = InProcessRules()
    state = new_game(rules, seed=12)
    screen = _FakeScreen()
    render_map(screen, state, rules.define(), glyph_mode="unicode", theme="high_contrast")
    assert screen.cells

    # Fallout visual themes keep map world colors untouched; monochrome still remaps.
    buf_classic = BufferScreen(80, 25)
    buf_pipboy = BufferScreen(80, 25)
    buf_mono = BufferScreen(80, 25)
    rdef = rules.define()
    render_map(buf_classic, state, rdef, theme="classic")
    render_map(buf_pipboy, state, rdef, theme="pipboy_green")
    render_map(buf_mono, state, rdef, theme="monochrome")
    assert [
        (c.ch, c.color, c.bold, c.dim) for row in buf_pipboy._cells for c in row
    ] == [
        (c.ch, c.color, c.bold, c.dim) for row in buf_classic._cells for c in row
    ]
    non_blank_mono = [c.color for row in buf_mono._cells for c in row if c.ch != " "]
    assert non_blank_mono and set(non_blank_mono) <= {"white", "cursor:white"}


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
    assert settings["theme"] == "pipboy_green"
    assert settings["art_style"] == "blocks"
    assert settings["deco_theme"] == "auto"
    assert settings["gm_narrator_ai"] is True
    budget = BudgetManager(caps={"gm": 10, "content": 5}, offline=False)
    budget.record("gm", {"total_tokens": 350, "cache_read_tokens": 250})

    # Render dashboard check.
    scr = _FakeScreen()
    render_settings(scr, settings, budget)
    assert any("Pip-Boy Green" in c for c in scr.cells)
    assert any("AI Budget Dashboard" in c for c in scr.cells)
    assert any("350 tokens" in c for c in scr.cells)
    assert any("350 tokens  (+250 cached)" in c for c in scr.cells)
    assert any("Total: 350 new tokens, plus 250 cached" in c for c in scr.cells)
    assert any("GM Chat" in c and "sided" in c for c in scr.cells)
    assert any("Pixel Art" in c and "ON" in c for c in scr.cells)
    assert any("Narrator AI" in c and "ON" in c for c in scr.cells)

    # Toggle theme (pipboy_green -> vegas_amber), deco (auto -> glitter -> tech), glyphs,
    # chat (sided -> folded), auto art (True -> False), pixel art (blocks -> ascii),
    # narrator AI (True -> False), +5s timeout, save, exit.
    run_settings_view(
        _FakeScreen(["t", "v", "v", "g", "p", "a", "r", "n", "e", "+", "s", "ESC"]),
        settings,
        budget=budget,
        path=cfg_path,
    )
    reloaded = load_settings(cfg_path)
    assert reloaded["theme"] == "vegas_amber"
    assert reloaded["deco_theme"] == "tech"
    assert reloaded["glyph_mode"] == "unicode"

    # Legacy 'default' upgrades to 'pipboy_green'; 'classic' stays 'classic'.
    old_default = tmp_path / "old_default_settings.json"
    old_default.write_text('{"theme": "default"}', encoding="utf-8")
    assert load_settings(old_default)["theme"] == "pipboy_green"
    classic_path = tmp_path / "classic_settings.json"
    classic_path.write_text('{"theme": "classic"}', encoding="utf-8")
    assert load_settings(classic_path)["theme"] == "classic"

    # Legacy 'fairy' in settings.json transparently migrates to 'glitter'.
    legacy_path = tmp_path / "legacy_settings.json"
    legacy_path.write_text('{"deco_theme": "fairy"}', encoding="utf-8")
    assert load_settings(legacy_path)["deco_theme"] == "glitter"
    assert reloaded["gm_chat_pinned"] is False
    assert reloaded["auto_illustrate_mentions"] is False
    assert reloaded["art_style"] == "ascii"
    assert reloaded["gm_narrator_ai"] is False
    assert reloaded["content_generation"] is False
    assert reloaded["mists_timeout_s"] == 25.0

    scr_pinned = _FakeScreen()
    render_settings(scr_pinned, reloaded, budget)
    assert any("GM Chat" in c and "folded" in c for c in scr_pinned.cells)
    assert any("Auto Pictures" in c and "OFF" in c for c in scr_pinned.cells)
    assert any("Pixel Art" in c and "OFF" in c for c in scr_pinned.cells)
    assert any("Narrator AI" in c and "OFF" in c for c in scr_pinned.cells)

    # Ensure save_settings writes valid JSON.
    saved_path = save_settings(reloaded, path=cfg_path)
    assert saved_path.is_file()


def test_settings_per_task_model_smart_defaults_and_clear_counters(tmp_path: Path) -> None:
    from udom.config import ROLE_DEFAULTS, SMART_LOCAL_ROLES, compute_smart_role_models

    cfg_path = tmp_path / "settings.json"
    settings = load_settings(cfg_path)
    budget = BudgetManager(caps={k: int(v["cap"]) for k, v in ROLE_DEFAULTS.items()})
    budget.record("content", {"total_tokens": 400})
    budget.record("flavor", {"total_tokens": 900, "cache_read_tokens": 300})
    budget.record("gm", {"total_tokens": 500})

    # Smart allocation puts SMART_LOCAL_ROLES on local Ollama and keeps heavy/image roles on agy.
    smart_map = compute_smart_role_models(settings, ["phi4-mini:latest"])
    for r in SMART_LOCAL_ROLES:
        assert smart_map[r] == "ollama:phi4-mini:latest"
    for r in ("genesis", "law_patch", "content", "minor", "illustration"):
        assert smart_map[r] == ROLE_DEFAULTS[r]["model"]

    # Press 'd' to apply smart defaults, 'x' to clear 'gm' (the first task),
    # 'ENTER' + 'c' to switch 'gm' to a custom model (the preset becomes custom),
    # then 'c' to clear all counters and 's' to save.
    catalog = [
        ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
        ("gemini-4-carbon-medium", "Gemini Carbon (Medium)"),
    ]
    scr = _FakeScreen(["d", "x", "ENTER", "c", "c", "s", "ESC"])
    run_settings_view(
        scr,
        settings,
        budget=budget,
        path=cfg_path,
        models_catalog=catalog,
        local_models=["phi4-mini:latest"],
    )
    assert settings["roles"]["flavor"]["model"] == "ollama:phi4-mini:latest"
    assert settings["roles"]["autopilot"]["model"] == "ollama:phi4-mini:latest"
    assert settings["roles"]["genesis"]["model"] == ROLE_DEFAULTS["genesis"]["model"]
    assert settings["roles"]["gm"]["model"] == "gemini-4-neon-medium"
    assert settings["model_preset"] == "custom"
    assert budget.total_tokens_all() == 0

    # Image role picker must NOT offer local Ollama models.
    from udom.ui.views.settings import _picker_entries_for_role

    img_entries = _picker_entries_for_role(
        "illustration", ROLE_DEFAULTS["illustration"]["model"], ["phi4-mini:latest"], catalog
    )
    assert img_entries[0][0] == "__smart_default__"
    assert all(not mid.startswith("ollama:") for mid, _ in img_entries)

    # Toggling 'l' OFF with the default preset moves all roles back to cloud defaults.
    run_settings_view(
        _FakeScreen(["d", "l", "ESC"]),
        settings,
        budget=budget,
        path=cfg_path,
        models_catalog=catalog,
        local_models=["phi4-mini:latest"],
    )
    assert settings["local_ai"]["enabled"] is False
    assert settings["model_preset"] == "balanced"
    for r, cfg in ROLE_DEFAULTS.items():
        assert settings["roles"][r]["model"] == cfg["model"]

    # Verify per-task 'x' clears only the selected role.
    budget.record("flavor", {"total_tokens": 250})
    budget.record("gm", {"total_tokens": 600})
    run_settings_view(
        _FakeScreen(["x", "ESC"]),
        settings,
        budget=budget,
        path=cfg_path,
        models_catalog=catalog,
        local_models=[],
    )
    assert budget.tokens["gm"] == 0
    assert budget.tokens["flavor"] == 250


def test_cli_version_and_legends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert cli_main(["--legends"]) == 0
    assert "Hall of Legends is empty" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        cli_main(["--version"])
    assert exc.value.code == 0


def test_cli_live_ai_uses_layered_declarative_laws(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from udom import cli as cli_mod
    from udom.ai.provider import AIRequest, AIResponse
    from udom.engine.universe import list_universes
    from udom.gen.pipeline import DEFAULT_PANTHEON, GenesisResult
    from udom.gen.validators.ruleset import fallback_reskinned_stock
    from udom.rules.client import InProcessRules
    from udom.ui import deco
    from udom.ui.screen import BufferScreen
    from udom.ui.views.genesis import GenesisConfig

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setattr(cli_mod, "is_agy_available", lambda: True)

    class _FakeCliBackend:
        def __init__(self, **kwargs: object) -> None:
            pass

        def cancel(self) -> None:
            pass

        async def generate(self, req: AIRequest) -> AIResponse:
            return AIResponse(data={}, raw="{}", model="fake", latency_s=0.01)

    captured: dict[str, object] = {}

    async def _fake_run_genesis(provider, budget, gcfg, out_rules_dir, **kwargs):
        captured["mode"] = kwargs.get("mode")
        fallback_reskinned_stock(out_rules_dir, version=1, created_by="genesis")
        return GenesisResult(
            world_concept={
                "name": "Salt & Spire",
                "premise": "Submerged towers chime in salt.",
                "tone": "grim",
                "cosmology": "Tides bind oaths.",
                "seed_conflicts": ["Salt vs Iron"],
                "aesthetic": {"palette": ["cyan"], "motif": "salt"},
                "tech_era": "scifi",
            },
            rules_dir=out_rules_dir,
            pantheon=list(DEFAULT_PANTHEON),
            used_fallback=False,
            repair_attempts=0,
        )

    async def _fake_backstory(*args, **kwargs):
        return {
            "backstory": "Cast ashore by an iron tide.",
            "starting_situation": "Crossroads.",
            "thread_seeds": [],
            "starting_location_concept": "Reach",
        }

    class _FakeEngine:
        def __init__(self, state, rules, screen, **kwargs) -> None:
            captured["state"] = state
            captured["rules"] = rules
            captured["ai_provider"] = kwargs.get("ai_provider")

        def run(self):
            return captured["state"]

    monkeypatch.setattr(cli_mod, "CliBackend", _FakeCliBackend)
    monkeypatch.setattr(cli_mod, "CursesScreen", lambda _stdscr: BufferScreen(100, 30, keys=[" "]))
    monkeypatch.setattr(cli_mod, "run_local_setup_wizard", lambda *_a, **_kw: ("ready", ""))
    monkeypatch.setattr(
        cli_mod,
        "run_genesis_wizard",
        lambda _s, default_seed=1, **_kw: _see_deco() or GenesisConfig(theme="Drowned"),
    )
    monkeypatch.setattr(cli_mod, "run_genesis", _fake_run_genesis)
    monkeypatch.setattr(cli_mod, "generate_backstory", _fake_backstory)
    # The screens before the first turn must already look like the world.
    monkeypatch.setattr(deco, "_ACTIVE_DECO", None)
    decos: list[str] = []

    def _see_deco() -> None:
        active = deco.get_active_deco()
        decos.append(active.theme if active else "")

    def _fake_creation(_screen, _rules):
        _see_deco()
        # Saved already, so quitting here doesn't lose the world.
        captured["saved"] = [u["world_name"] for u in list_universes()]
        return "human", "fighter", "Kay"

    monkeypatch.setattr(cli_mod, "run_character_creation", _fake_creation)
    monkeypatch.setattr(cli_mod, "show_story", lambda *_a, **_k: _see_deco())
    monkeypatch.setattr(
        cli_mod,
        "run_with_genesis_screen",
        lambda _s, _g, coro_fn, **kw: __import__("asyncio").run(coro_fn(kw["progress"])),
    )
    monkeypatch.setattr(cli_mod, "GameEngine", _FakeEngine)

    rc = cli_mod._curses_main(None, cli_mod.build_parser().parse_args(["--new", "--seed", "7"]))
    assert rc == 0
    assert captured["mode"] == "layered"
    assert isinstance(captured["rules"], InProcessRules)
    state = captured["state"]
    assert state.offline_mode is False
    assert state.rules_dir is not None
    assert state.world_name == "Salt & Spire"
    assert captured["saved"] == ["Salt & Spire"]
    assert state.world_concept["source_universe_id"] == "salt_spire"
    assert captured["ai_provider"] is not None
    assert decos == ["pipboy", "pipboy", "pipboy"]
    assert (
        deco.resolve_world_deco(
            {"tech_era": "scifi"}, setting="auto", color_theme="classic"
        ).theme
        == "tech"
    )
