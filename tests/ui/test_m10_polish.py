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
    assert settings["art_style"] == "blocks"
    assert settings["deco_theme"] == "auto"
    assert settings["gm_narrator_ai"] is True
    budget = BudgetManager(caps={"gm": 10, "map": 5}, offline=False)
    budget.record("gm", {"total_tokens": 350, "cache_read_tokens": 250})

    # Render dashboard check.
    scr = _FakeScreen()
    render_settings(scr, settings, budget)
    assert any("AI Budget Dashboard" in c for c in scr.cells)
    assert any("350 tokens" in c for c in scr.cells)
    assert any("350 tokens  (+250 cached)" in c for c in scr.cells)
    assert any("Total: 350 new tokens, plus 250 cached" in c for c in scr.cells)
    assert any("Keep GM Chat" in c and "ON" in c for c in scr.cells)
    assert any("Pixel Art" in c and "ON" in c for c in scr.cells)
    assert any("Narrator AI" in c and "ON" in c for c in scr.cells)

    # Toggle theme (default -> high_contrast), deco (auto -> glitter -> tech), glyphs,
    # pin chat (True -> False), auto art (True -> False), pixel art (blocks -> ascii),
    # narrator AI (True -> False), +5s timeout, save, exit.
    run_settings_view(
        _FakeScreen(["t", "v", "v", "g", "p", "a", "r", "n", "+", "s", "ESC"]),
        settings,
        budget=budget,
        path=cfg_path,
    )
    reloaded = load_settings(cfg_path)
    assert reloaded["theme"] == "high_contrast"
    assert reloaded["deco_theme"] == "tech"
    assert reloaded["glyph_mode"] == "unicode"

    # Legacy 'fairy' in settings.json transparently migrates to 'glitter'.
    legacy_path = tmp_path / "legacy_settings.json"
    legacy_path.write_text('{"deco_theme": "fairy"}', encoding="utf-8")
    assert load_settings(legacy_path)["deco_theme"] == "glitter"
    assert reloaded["gm_chat_pinned"] is False
    assert reloaded["auto_illustrate_mentions"] is False
    assert reloaded["art_style"] == "ascii"
    assert reloaded["gm_narrator_ai"] is False
    assert reloaded["mists_timeout_s"] == 25.0

    scr_pinned = _FakeScreen()
    render_settings(scr_pinned, reloaded, budget)
    assert any("Keep GM Chat" in c and "OFF" in c for c in scr_pinned.cells)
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
    budget.record("arc", {"total_tokens": 400})
    budget.record("flavor", {"total_tokens": 900, "cache_read_tokens": 300})
    budget.record("gm", {"total_tokens": 500})

    # Smart allocation puts SMART_LOCAL_ROLES on local Ollama and keeps heavy/image roles on agy.
    smart_map = compute_smart_role_models(settings, ["phi4-mini:latest"])
    for r in SMART_LOCAL_ROLES:
        assert smart_map[r] == "ollama:phi4-mini:latest"
    for r in ("genesis", "law_patch", "arc", "illustration", "loading_art"):
        assert smart_map[r] == ROLE_DEFAULTS[r]["model"]

    # Press 'd' to apply smart defaults, 'x' to clear 'arc' (first sorted role),
    # 'ENTER' + 'b' to switch 'arc' to a custom model (flips smart_model_defaults False),
    # then 'c' to clear all counters and 's' to save.
    catalog = [
        ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
        ("gemini-4-carbon-medium", "Gemini Carbon (Medium)"),
    ]
    scr = _FakeScreen(["d", "x", "ENTER", "b", "c", "s", "ESC"])
    run_settings_view(
        scr,
        settings,
        budget=budget,
        path=cfg_path,
        models_catalog=catalog,
        local_models=["phi4-mini:latest"],
    )
    assert settings["roles"]["flavor"]["model"] == "ollama:phi4-mini:latest"
    assert settings["roles"]["gm"]["model"] == "ollama:phi4-mini:latest"
    assert settings["roles"]["genesis"]["model"] == ROLE_DEFAULTS["genesis"]["model"]
    assert settings["roles"]["arc"]["model"] == "ollama:phi4-mini:latest"
    assert settings["smart_model_defaults"] is False
    assert budget.total_tokens_all() == 0

    # Image role picker must NOT offer local Ollama models.
    from udom.ui.views.settings import _picker_entries_for_role

    img_entries = _picker_entries_for_role(
        "illustration", ROLE_DEFAULTS["illustration"]["model"], ["phi4-mini:latest"], catalog
    )
    assert img_entries[0][0] == "__smart_default__"
    assert all(not mid.startswith("ollama:") for mid, _ in img_entries)

    # Toggling 'l' OFF while smart_model_defaults is True moves all roles back to cloud defaults.
    run_settings_view(
        _FakeScreen(["d", "l", "ESC"]),
        settings,
        budget=budget,
        path=cfg_path,
        models_catalog=catalog,
        local_models=["phi4-mini:latest"],
    )
    assert settings["local_ai"]["enabled"] is False
    assert settings["smart_model_defaults"] is True
    for r, cfg in ROLE_DEFAULTS.items():
        assert settings["roles"][r]["model"] == cfg["model"]

    # Verify per-task 'x' clears only the selected role.
    budget.record("arc", {"total_tokens": 250})
    budget.record("gm", {"total_tokens": 600})
    run_settings_view(
        _FakeScreen(["x", "ESC"]),
        settings,
        budget=budget,
        path=cfg_path,
        models_catalog=catalog,
        local_models=[],
    )
    assert budget.tokens["arc"] == 0
    assert budget.tokens["gm"] == 600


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
        lambda _s, default_seed=1, **_kw: GenesisConfig(theme="Drowned"),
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
        return "human", "fighter", "Kay"

    monkeypatch.setattr(cli_mod, "run_character_creation", _fake_creation)
    monkeypatch.setattr(cli_mod, "show_story", lambda *_a: _see_deco())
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
    assert captured["ai_provider"] is not None
    assert decos == ["tech", "tech"]
