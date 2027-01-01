"""Tests for Genesis wizard UI flows, procedural themes, AI brainstorm, and D-20 filter."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import run_character_creation
from udom.engine.rng import Rng
from udom.gen.pipeline import default_world_concept
from udom.rules.content import TECH_ERAS, infer_tech_era
from udom.ui.deco import resolve_world_deco, set_active_deco
from udom.ui.screen import BufferScreen
from udom.ui.views.genesis import (
    DEFAULT_TONE,
    LEGENDARY_THEMES,
    SURPRISE_THEME,
    TONES,
    GenesisConfig,
    check_content_ceiling,
    lookup_legendary_theme,
    pick_universe,
    roll_seed_themes,
    run_genesis_wizard,
)
from udom.ui.views.genesis_loader import (
    GenesisProgress,
    render_genesis_screen,
    run_with_genesis_screen,
)
from udom.ui.views.quit import LeaveGame
from udom.ui.views.story import show_story


class _FakeThemeProvider:
    def __init__(self, themes: list[dict[str, str]]) -> None:
        self.themes = themes
        self.requests: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.requests.append(req)
        return AIResponse(
            data={"themes": self.themes},
            raw="{}",
            model="fake",
            latency_s=0.01,
            usage={"total_tokens": 120},
        )


def test_wizard_seed_theme_and_tone() -> None:
    expected = roll_seed_themes(Rng(42), 8)
    scr = BufferScreen(80, 25, keys=["b", "2", "1"])
    cfg = run_genesis_wizard(scr, default_seed=42)
    assert cfg.theme == expected[1][0]
    assert cfg.tone == "heroic"
    assert cfg.run_length == "short"
    assert not cfg.surprise
    assert cfg.seed == 42


def test_different_seeds_and_reroll_produce_fresh_themes() -> None:
    roll_a = roll_seed_themes(Rng(1), 8)
    roll_b = roll_seed_themes(Rng(999), 8)
    names_a = {n for n, _ in roll_a}
    names_b = {n for n, _ in roll_b}
    assert len(names_a) == 8 and len(names_b) == 8
    assert names_a != names_b

    # Press 'n' to reroll 8 disjoint themes, then pick 'c'.
    rng = Rng(12)
    initial = roll_seed_themes(rng, 8)
    seen = {n.lower() for n, _ in initial}
    rerolled = roll_seed_themes(rng, 8, exclude=seen)
    assert not ({n for n, _ in initial} & {n for n, _ in rerolled})

    scr = BufferScreen(80, 25, keys=["n", "c", "1", "1"])
    cfg = run_genesis_wizard(scr, default_seed=12)
    assert cfg.theme == rerolled[2][0]


def test_wizard_free_text_and_surprise() -> None:
    custom = list("Glass Desert")
    scr = BufferScreen(80, 25, keys=["t", *custom, "ENTER", "3", "2"])
    cfg = run_genesis_wizard(scr, default_seed=7)
    assert cfg.theme == "Glass Desert"
    assert cfg.tone == "grim"
    assert cfg.run_length == "standard"

    # Offline surprise rolls a fresh procedural theme outside the initial 8.
    initial = {n for n, _ in roll_seed_themes(Rng(99), 8)}
    scr2 = BufferScreen(80, 25, keys=["r", "1", "3"])
    cfg2 = run_genesis_wizard(scr2, default_seed=99)
    assert cfg2.surprise is True
    assert cfg2.tone == "whimsical"
    assert cfg2.run_length == "long"
    assert cfg2.theme not in initial

    # Live-AI surprise passes the unscripted surprise sentinel straight to Genesis.
    provider = _FakeThemeProvider([])
    scr3 = BufferScreen(80, 25, keys=["r", "2", "1"])
    cfg3 = run_genesis_wizard(scr3, default_seed=99, provider=provider)
    assert cfg3.surprise is True
    assert cfg3.theme == SURPRISE_THEME


def test_ai_brainstorm_generates_filters_and_falls_back_offline() -> None:
    ai_themes = [
        {"name": "Chrome Bayou", "desc": "Cyber-gators prowl glowing cypress canals."},
        {"name": "Explicit Sex Realm", "desc": "Filtered nsfw theme."},
        {"name": "Paper Citadel", "desc": "Origami empires wage silent ink wars."},
        {"name": "Tidal Choir", "desc": "Singing whales hold back the boiling sea."},
        {"name": "Debt Moon", "desc": "Creditors mine oxygen from sleeping craters."},
    ]
    provider = _FakeThemeProvider(ai_themes)
    budget = BudgetManager(caps={"minor": 10}, offline=False)
    scr = BufferScreen(80, 25, keys=["i", "b", "1", "1"])
    cfg = run_genesis_wizard(scr, default_seed=5, provider=provider, budget=budget)

    assert len(provider.requests) == 1
    req = provider.requests[0]
    assert req.role == "minor"
    assert req.kind == "theme_ideas"
    assert req.schema_id == "theme_ideas"
    assert budget.used["minor"] == 1
    # Flagged entry was removed, so 'b' selects "Paper Citadel".
    assert cfg.theme == "Paper Citadel"

    # Offline 'i' falls back cleanly to rolling fresh procedural themes.
    initial = {n for n, _ in roll_seed_themes(Rng(5), 8)}
    scr_off = BufferScreen(80, 25, keys=["i", "a", "1", "1"])
    cfg_off = run_genesis_wizard(scr_off, default_seed=5)
    assert cfg_off.theme not in initial


def test_content_ceiling_filter() -> None:
    assert check_content_ceiling("A bleak kingdom of bone and iron.")[0] is True
    ok, reason = check_content_ceiling("An explicit sex dungeon.")
    assert ok is False and reason is not None


def test_every_listed_theme_can_be_picked() -> None:
    expected = roll_seed_themes(Rng(1), 8)
    for letter, (name, *_) in zip("abcdefgl", expected, strict=True):
        scr = BufferScreen(80, 25, keys=[letter, "1", "1"])
        assert run_genesis_wizard(scr, default_seed=1).theme == name


def test_long_story_is_shown_in_full() -> None:
    words = [f"word{i}" for i in range(400)]
    pages: list[str] = []

    class Recorder(BufferScreen):
        def get_key(self) -> str:
            pages.append(self.render_text())
            return "ENTER"

    show_story(Recorder(80, 25), "Mara", " ".join(words))
    assert len(pages) > 1
    assert [w for w in " ".join(pages).split() if w.startswith("word")] == words
    assert "begin" in pages[-1] and "begin" not in pages[0]


def test_legendary_themes_pool_and_constraints() -> None:
    valid_colors = {"red", "green", "yellow", "blue", "magenta", "cyan", "white", "grey"}
    names = {entry.name for entry in LEGENDARY_THEMES}
    for required in (
        "ADOM: Ancardia",
        "Civilization",
        "DOOM: Phobos & Hell",
        "Quake: Slipgates",
        "Fallout Wasteland",
        "Heroes of M&M",
    ):
        assert required in names
    assert any(entry.category == "game" for entry in LEGENDARY_THEMES)
    assert any(entry.category == "cinema" for entry in LEGENDARY_THEMES)
    for entry in LEGENDARY_THEMES:
        assert 1 <= len(entry.name) <= 22, f"name too long: {entry.name!r}"
        assert 1 <= len(entry.desc) <= 45, f"desc too long: {entry.desc!r}"
        assert entry.tech_era in TECH_ERAS
        assert entry.deco_theme in ("glitter", "tech")
        assert 2 <= len(entry.palette) <= 4 and all(c in valid_colors for c in entry.palette)
        assert len(entry.conflicts) == 3 and all(c.strip() for c in entry.conflicts)
        assert entry.premise.strip() and entry.cosmology.strip() and entry.motif.strip()


def test_roll_seed_themes_mixes_games_and_cinema_and_overflows() -> None:
    by_name = {entry.name: entry for entry in LEGENDARY_THEMES}
    rolled = roll_seed_themes(Rng(77), 8)
    cats = {by_name[name].category for name, _ in rolled}
    assert cats == {"game", "cinema"}

    # Exhaust every curated entry across consecutive rerolls, then verify overflow still works.
    seen: set[str] = set()
    rng = Rng(5)
    for _ in range(len(LEGENDARY_THEMES) // 8 + 2):
        batch = roll_seed_themes(rng, 8, exclude=seen)
        assert len(batch) == 8
        assert not ({n.lower() for n, _ in batch} & seen)
        seen.update(n.lower() for n, _ in batch)


def test_lookup_and_default_world_concept_use_legendary_lore() -> None:
    for query, expected_name in (
        ("doom", "DOOM: Phobos & Hell"),
        ("civilisation", "Civilization"),
        ("heroes of might and magic", "Heroes of M&M"),
        ("fallout", "Fallout Wasteland"),
        ("adom", "ADOM: Ancardia"),
        ("quake", "Quake: Slipgates"),
        ("dune", "Dune: Arrakis"),
    ):
        found = lookup_legendary_theme(query)
        assert found is not None and found.name == expected_name

    assert infer_tech_era(None, "Civilisation") == "mixed"
    assert infer_tech_era(None, "DOOM") == "scifi"

    doom_wc = default_world_concept(GenesisConfig(theme="DOOM: Phobos & Hell", seed=1))
    assert doom_wc["tech_era"] == "scifi"
    assert doom_wc["deco_theme"] == "tech"
    assert "red" in doom_wc["aesthetic"]["palette"]
    assert "UAC" in doom_wc["premise"]

    fo_wc = default_world_concept(GenesisConfig(theme="Fallout Wasteland", seed=2))
    assert fo_wc["tech_era"] == "modern"
    assert fo_wc["deco_theme"] == "tech"
    assert fo_wc["aesthetic"]["palette"][0] == "green"

    adom_wc = default_world_concept(GenesisConfig(theme="ADOM: Ancardia", seed=3))
    assert adom_wc["tech_era"] == "medieval"
    assert adom_wc["deco_theme"] == "glitter"
    assert "Chaos" in adom_wc["premise"]

    civ_wc = default_world_concept(GenesisConfig(theme="Civilisation", seed=4))
    assert civ_wc["name"] == "Civilization"
    assert civ_wc["tech_era"] == "mixed"


def test_start_menus_have_the_controls_of_the_inventory() -> None:
    themes = roll_seed_themes(Rng(42), 8)
    # The third world, one tone below the default, one length above the default.
    keys = ["DOWN", "SCROLL_DOWN", "ENTER", "DOWN", "ENTER", "UP", "ENTER"]
    cfg = run_genesis_wizard(BufferScreen(80, 25, keys=keys), default_seed=42)
    tone = min(TONES.index(DEFAULT_TONE) + 1, len(TONES) - 1)
    assert (cfg.theme, cfg.tone) == (themes[2][0], TONES[tone])
    assert cfg.run_length == "short"

    # Rows below the worlds work too, and the cursor stops at the last one.
    keys = [*["DOWN"] * 30, "UP", "ENTER", "ESC", "ESC"]
    cfg = run_genesis_wizard(BufferScreen(80, 25, keys=keys), default_seed=42)
    assert cfg.surprise
    assert (cfg.tone, cfg.run_length) == (DEFAULT_TONE, "standard")


def test_race_and_class_are_chosen_with_the_cursor_or_a_letter() -> None:
    rdef = {
        key: [{"id": f"{key}{i}", "name": f"Name {i}"} for i in range(3)]
        for key in ("races", "classes")
    }
    scr = BufferScreen(80, 25, keys=["UP", "DOWN", "x", "ESC", "ENTER", "c"])
    with pytest.raises(EOFError):  # It asks for the name next.
        run_character_creation(scr, rdef)
    assert "the Name 1 Name 2?" in scr.render_text()
    scr = BufferScreen(80, 25, keys=["ENTER"])
    with pytest.raises(EOFError):
        run_character_creation(scr, rdef)
    text = scr.render_text()
    assert "Classes" in text and ">a) Name 0" in text.replace("*a)", ">a)")


@pytest.mark.parametrize(
    ("typed", "name"),
    [
        ([*"Brom j. O'Hara"], "Brom j. O'Hara"),
        ([*" Торин  II "], "Торин II"),
        ([*"{<龍Zoex>}", "BACKSPACE", "CLICK", "SCROLL_UP", "LEFT"], "Zoe"),
        ([*"Abcdefghij" * 3], "Abcdefghij" * 2),
        ([], "Wanderer"),
        ([*" -."], "Wanderer"),
    ],
)
def test_hero_gets_the_typed_name(typed: list[str], name: str) -> None:
    rdef = {key: [{"id": key, "name": key}] for key in ("races", "classes")}
    scr = BufferScreen(80, 25, keys=["ENTER", "ENTER", *typed, "ENTER"])
    assert run_character_creation(scr, rdef) == ("races", "classes", name)


def _creation_screens() -> dict[str, tuple[list[str], Callable[[BufferScreen], object]]]:
    """Return each screen before the first turn, with the keys that lead to it."""
    rdef = {key: [{"id": key, "name": key}] for key in ("races", "classes")}
    saved = [{"universe_id": "u1", "name": "World 1"}]
    config = GenesisConfig(theme="Ashen Steppe", tone="grim", run_length="standard", seed=5)

    def _wizard(scr: BufferScreen) -> object:
        return run_genesis_wizard(scr, default_seed=1, universes=saved)

    def _hero(scr: BufferScreen) -> object:
        return run_character_creation(scr, rdef)

    async def _slow(prog: GenesisProgress) -> None:
        while not prog.is_skip_requested():
            await asyncio.sleep(0.01)

    return {
        "theme": ([], _wizard),
        "saved universes": (["s"], _wizard),
        "tone": (["a"], _wizard),
        "length": (["a", "ENTER"], _wizard),
        "race": ([], _hero),
        "class": (["ENTER"], _hero),
        "name": (["ENTER", "ENTER", "Q"], _hero),
        "loading": ([], lambda scr: run_with_genesis_screen(scr, config, _slow, tick_s=0.01)),
        "story": ([], lambda scr: show_story(scr, "Mara", "word " * 900)),
    }


@pytest.mark.parametrize("name", list(_creation_screens()))
def test_every_creation_screen_offers_to_quit_and_asks_first(name: str) -> None:
    keys, run = _creation_screens()[name]
    key = "ESC" if name == "name" else "Q"  # A name may have a Q in it.
    footers: list[str] = []

    class Recorder(BufferScreen):
        def refresh(self) -> None:
            super().refresh()
            footers.append(self.row_text(24))

    # No stays on the same screen, so the second time works, too.
    with pytest.raises(LeaveGame):
        run(Recorder(80, 25, keys=[*keys, key, "n", key, "y"]))
    asked = [i for i, footer in enumerate(footers) if "[y] quit" in footer]
    assert len(asked) == 2
    assert all(f"[{key}] quit" in footers[i - 1] for i in asked)


def test_new_world_row_of_the_saved_universes_can_be_reached() -> None:
    saved = [{"universe_id": f"u{i}", "name": f"World {i}"} for i in range(11)]

    def _pick(*keys: str) -> str | None:
        return pick_universe(BufferScreen(80, 25, keys=list(keys)), saved, allow_stock=True)[0]

    assert _pick("DOWN", "ENTER") == "u1"
    assert _pick("o") == "u9"
    assert _pick("m", "j") == "u1"
    assert _pick(*["DOWN"] * 11, "ENTER") is None


def test_loading_screen_keeps_the_chosen_visual_theme() -> None:
    cfg = GenesisConfig(theme="Drowned")
    rows = []
    try:
        for theme in ("morrowind", "classic"):
            set_active_deco(resolve_world_deco(color_theme=theme))
            scr = BufferScreen(100, 30)
            render_genesis_screen(scr, cfg, GenesisProgress(), 0.0)
            rows.append(scr.row_text(1))
    finally:
        set_active_deco(None)
    assert "╓" in rows[0] and "╓" not in rows[1]
