"""Tests for the animated Genesis ASCII-art & evolving story screen."""

from __future__ import annotations

import asyncio
from pathlib import Path

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.gen.pipeline import run_genesis
from udom.gen.validators.ruleset import RulesetValidationResult
from udom.rules.manifest import verify_manifest
from udom.ui.screen import BufferScreen
from udom.ui.views.genesis import SEED_THEMES, GenesisConfig
from udom.ui.views.genesis_loader import (
    GenesisProgress,
    build_genesis_story,
    compute_read_time_s,
    render_genesis_screen,
    run_with_genesis_screen,
    select_ascii_art,
)


def test_select_ascii_art_covers_all_seed_themes_and_keywords() -> None:
    seen_first_lines: set[str] = set()
    for name, _ in SEED_THEMES:
        color, frames = select_ascii_art(name)
        assert color
        assert len(frames) == 2
        for frame in frames:
            assert 1 <= len(frame) <= 10
            for line in frame:
                assert len(line) <= 56
        seen_first_lines.add(frames[0][0] + frames[0][2])
    assert len(seen_first_lines) == len(SEED_THEMES)

    # Keyword match for custom theme and fallback for unknown theme.
    _, custom_frames = select_ascii_art("Volcanic Ember Bastion")
    _, ashen_frames = select_ascii_art("Ashen Steppe")
    assert custom_frames == ashen_frames

    _, fallback_frames = select_ascii_art("Quiet Lavender Paradox")
    assert any("UNWRITTEN" in line for line in fallback_frames[0])


def test_build_genesis_story_reflects_config_and_live_progress() -> None:
    cfg = GenesisConfig(theme="Drowned Kingdom", tone="whimsical", run_length="long", seed=77)
    base_pages = build_genesis_story(cfg)
    assert len(base_pages) == 4
    joined = " ".join(f"{h} {b}" for h, b in base_pages)
    assert "Drowned Kingdom" in joined
    assert "whimsical" in joined.lower()
    assert "77" in joined

    prog = GenesisProgress(
        stage="pantheon",
        world_concept={
            "name": "Salt & Spire",
            "premise": "Sunken towers breathe salt.",
            "cosmology": "Tides bind oaths.",
            "seed_conflicts": ["Salt vs Iron", "Dead vs Tide"],
        },
        pantheon=[{"id": "solen", "name": "Solen", "domain": "tide"}],
    )
    live_pages = build_genesis_story(cfg, prog)
    assert len(live_pages) == 8
    assert "World Revealed: Salt & Spire" in live_pages[0][0]
    assert "How This World Works" in live_pages[1][0]
    assert "Solen (tide)" in live_pages[-1][1]


def test_render_genesis_screen_fits_80x25() -> None:
    cfg = GenesisConfig(theme="Clockwork Theocracy", tone="heroic", run_length="short", seed=12)
    prog = GenesisProgress(stage="ruleset", stage_num=2, total_stages=3, detail="Forging laws...")
    scr = BufferScreen(80, 25)
    total = render_genesis_screen(scr, cfg, prog, elapsed_s=65.0, frame_idx=1, page_idx=0)
    assert total >= 4
    text = scr.render_text()
    assert "Clockwork Theocracy" in text
    assert "[heroic · short]" in text
    assert "01:05" in text
    assert "<-/->" in scr.row_text(24)
    assert "skip to The Old Law" in scr.row_text(24)


def test_long_world_concept_splits_into_short_readable_slides() -> None:
    premise = (
        "Once every century, the dead of the Frostbell Ossuary toll their glacier-chime to "
        "auction off memories for another hundred years of crisp preservation. "
        "This winter, the klutzy Master Bellringer dropped the glowing Sun-Clapper into the "
        "deepest catacombs, waking the necropolis in lopsided melting patches while clerks "
        "scramble to audit overdue eternity permits. "
        "You tumbled through a frost-cracked skylight to claim the Sun-Clapper before the "
        "thawed aristocracy mounts you in a snowglobe."
    )
    cosmology = (
        "Death never sticks here: when a mortal expires, their soul freezes into a chiming "
        "rime-crystal lodged in the ribcage. "
        "Warmth softens both frost and sanity, turning dignified revenants giddy before "
        "melting them into whispering puddles. "
        "Magic is woven by striking tuned icicles and invoking notarized epitaphs, always "
        "demanding a thermal bargain."
    )
    prog = GenesisProgress(
        stage="ruleset",
        world_concept={
            "name": "The Frostbell Ossuary",
            "premise": premise,
            "cosmology": cosmology,
            "seed_conflicts": ["Clerks vs Thaw", "Curators vs Bells", "Warmth vs Preservation"],
        },
    )
    cfg = GenesisConfig(theme="Frozen Necropolis", tone="whimsical", run_length="standard", seed=1)
    pages = build_genesis_story(cfg, prog)
    headings = [h for h, _ in pages]
    assert any(h.startswith("World Revealed: The Frostbell Ossuary") for h in headings)
    assert any(h.startswith("How This World Works") for h in headings)
    # Every world-concept slide stays short and digestible.
    for h, body in pages:
        if h.startswith(("World Revealed", "How This World Works")):
            assert len(body) <= 320
    assert compute_read_time_s("Short.") == 10.0
    assert compute_read_time_s("word " * 200) == 28.0
    assert 10.0 < compute_read_time_s(" ".join(["word"] * 25)) < 28.0

    # Wide terminal caps story prose width at 84 columns (inside frame borders).
    wide = BufferScreen(160, 25)
    render_genesis_screen(wide, cfg, prog, elapsed_s=5.0, page_idx=0, manual_mode=True)
    assert "(manual)" in wide.row_text(24)
    for y in range(13, 21):
        assert len(wide.row_text(y)[2:-2].strip()) <= 84


def test_run_with_genesis_screen_animates_pages_and_skip() -> None:
    cfg = GenesisConfig(theme="Ashen Steppe", tone="grim", run_length="standard", seed=5)
    scr = BufferScreen(80, 25, keys=["n", "s"])

    async def _job(prog: GenesisProgress) -> bool:
        prog.update(stage="concept", stage_num=1, detail="Dreaming...")
        await asyncio.sleep(0.05)
        prog.update(
            world_concept={
                "name": "Cinder Reach",
                "premise": "Ash falls like rain.",
                "cosmology": "Bells keep time.",
            }
        )
        await asyncio.sleep(0.08)
        return prog.is_skip_requested()

    skipped = run_with_genesis_screen(scr, cfg, _job, tick_s=0.02, auto_advance_s=10.0)
    assert skipped is True
    assert scr.refresh_count >= 1


def test_pipeline_progress_skip_and_timeout_fast_fallback(tmp_path: Path) -> None:
    events: list[str] = []

    class _TimeoutProvider:
        def __init__(self) -> None:
            self.kinds: list[str] = []

        async def generate(self, req: AIRequest) -> AIResponse:
            self.kinds.append(req.kind)
            if req.kind == "world_concept":
                return AIResponse(
                    data={
                        "name": "Ash Vale",
                        "premise": "Smoke remembers.",
                        "tone": "grim",
                        "cosmology": "Iron holds.",
                        "seed_conflicts": ["A", "B"],
                        "aesthetic": {"palette": ["red"], "motif": "ash"},
                    },
                    raw="{}",
                    model="m",
                    latency_s=0.1,
                )
            if req.kind == "ruleset_code":
                return AIResponse(data=None, raw="", model="m", latency_s=75.0, error="timeout")
            return AIResponse(data=None, raw="", model="m", latency_s=0.1, error="skip")

    provider = _TimeoutProvider()
    res = asyncio.run(
        run_genesis(
            provider,
            BudgetManager(),
            GenesisConfig(theme="Ashen Steppe", seed=3),
            tmp_path / "v1",
            max_repairs=2,
            on_progress=lambda ev, _payload: events.append(ev),
        )
    )
    assert res.used_fallback is True
    # Must fast-fall back after the first ruleset_code timeout (no wasted repair retries).
    assert provider.kinds.count("ruleset_code") == 1
    assert "concept_start" in events
    assert "concept_done" in events
    assert "ruleset_done" in events
    assert "pantheon_done" in events

    # Explicit should_skip skips all AI calls cleanly.
    skip_provider = _TimeoutProvider()
    res_skip = asyncio.run(
        run_genesis(
            skip_provider,
            BudgetManager(),
            GenesisConfig(theme="Drowned Kingdom", seed=9),
            tmp_path / "v1_skip",
            should_skip=lambda: True,
        )
    )
    assert res_skip.used_fallback is True
    assert skip_provider.kinds == []


def test_run_with_genesis_screen_fires_on_skip() -> None:
    cfg = GenesisConfig(theme="Drowned Kingdom", seed=11)
    scr = BufferScreen(80, 25, keys=["s"])
    fired = False

    def _on_skip() -> None:
        nonlocal fired
        fired = True

    async def _job(prog: GenesisProgress) -> bool:
        await asyncio.sleep(0.08)
        return prog.is_skip_requested()

    skipped = run_with_genesis_screen(
        scr, cfg, _job, on_skip=_on_skip, tick_s=0.02, auto_advance_s=10.0
    )
    assert skipped is True
    assert fired is True


def test_pipeline_layered_mode_accepts_valid_and_rejects_bad_law(tmp_path: Path) -> None:
    good_rules = [
        {
            "hook": "melee",
            "priority": 55,
            "when": {"result_has_op": "damage"},
            "effect": {"type": "damage", "who": "target", "amount": 1, "kind": "cold"},
        }
    ]
    bad_rules = [{"hook": "bogus_hook", "effect": {"type": "message", "text": "evil"}}]

    class _LayeredProvider:
        def __init__(self, law_payloads: list[dict]) -> None:
            self._laws = list(law_payloads)

        async def generate(self, req: AIRequest) -> AIResponse:
            if req.kind == "world_concept":
                return AIResponse(
                    data={
                        "name": "Salt Spire",
                        "premise": "Salt binds steel.",
                        "tone": "grim",
                        "cosmology": "Tides endure.",
                        "seed_conflicts": ["A", "B"],
                        "aesthetic": {"palette": ["cyan"], "motif": "salt"},
                    },
                    raw="{}",
                    model="m",
                    latency_s=0.1,
                )
            if req.kind == "genesis_law":
                return AIResponse(data=self._laws.pop(0), raw="{}", model="m", latency_s=0.1)
            return AIResponse(data=None, raw="", model="m", latency_s=0.1, error="skip")

    provider = _LayeredProvider(
        [
            {
                "action": "add",
                "law_id": "salt_oath",
                "title": "Salt Oath",
                "text": "Salt remembers.",
                "mechanics": "+1 cold damage on melee hit.",
                "rules": good_rules,
            },
            {
                "action": "add",
                "law_id": "evil_law",
                "title": "Evil",
                "text": "Bad.",
                "mechanics": "Bad.",
                "rules": bad_rules,
            },
        ]
    )
    res = asyncio.run(
        run_genesis(
            provider,
            BudgetManager(),
            GenesisConfig(theme="Drowned Kingdom", seed=21),
            tmp_path / "v1",
            mode="layered",
            layered_law_count=2,
            validate_fn=lambda _: RulesetValidationResult(ok=True, stage="accepted"),
        )
    )
    assert res.used_fallback is False
    assert verify_manifest(res.rules_dir).ok
    assert (res.rules_dir / "laws" / "law_salt_oath.json").is_file()
    assert not (res.rules_dir / "laws" / "law_evil_law.json").exists()
    assert any("law_schema" in e for e in res.errors)


def test_generation_log_lists_steps_and_problems() -> None:
    prog = GenesisProgress()
    prog.record("pantheon_done", {"pantheon": [{"name": "Solen"}, {"name": "Mire"}]})
    prog.record("content_part", {"part": "items", "named": 0, "done": 1, "total": 4})
    prog.record("problem", {"text": "world_concept: timeout"})
    prog.record("unknown_event", {})
    assert [(e.kind, e.text) for e in prog.log] == [
        ("done", "Gods named: Solen, Mire"),
        ("problem", "Gear: kept the stock names (1/4)"),
        ("problem", "world_concept: no answer in time"),
    ]
    for i in range(40):
        prog.add_log(f"step {i}")
    cfg = GenesisConfig(theme="Clockwork Theocracy", tone="heroic", run_length="short", seed=12)
    screen = BufferScreen(120, 30)
    render_genesis_screen(screen, cfg, prog, 5.0)
    assert "step 39" in screen.render_text() and "step 20" not in screen.render_text()
    render_genesis_screen(screen, cfg, prog, 5.0, show_log=True)
    assert "step 39" in screen.render_text() and "step 20" in screen.render_text()
    render_genesis_screen(screen, cfg, prog, 5.0, show_log=True, log_back=99)
    assert "Gods named" in screen.render_text() and "step 39" not in screen.render_text()


def test_genesis_pipeline_validates_deco_and_loader_renders_tech_parallax(tmp_path: Path) -> None:
    events: list[tuple[str, dict]] = []

    class _TechProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            if req.schema_id == "world_concept":
                return AIResponse(
                    data={
                        "name": "The Radium Frontier",
                        "premise": "Atomic silos hum across irradiated dunes.",
                        "tone": "gritty",
                        "tech_era": "modern",
                        "cosmology": "Old reactors govern survival.",
                        "seed_conflicts": ["Vaults vs Drifters"],
                        "aesthetic": {
                            "palette": ["green", "yellow", "white"],
                            "motif": "radium silo",
                        },
                    },
                    raw="{}",
                    model="fake",
                    latency_s=0.1,
                )
            return AIResponse(data=None, raw="", model="fake", latency_s=0.1, error="skip")

    res = asyncio.run(
        run_genesis(
            _TechProvider(),
            BudgetManager(),
            GenesisConfig(theme="Radium Frontier", seed=99),
            tmp_path / "v1",
            mode="stock",
            on_progress=lambda ev, payload: events.append((ev, payload)),
        )
    )
    assert res.world_concept["deco_theme"] == "tech"
    assert res.world_concept["deco_colors"] == ["green", "yellow"]
    deco_events = [p for ev, p in events if ev == "deco_checked"]
    assert len(deco_events) == 1 and deco_events[0]["ok"] is True

    prog = GenesisProgress(world_concept=res.world_concept)
    prog.record("deco_checked", deco_events[0])
    assert any("tech: green/yellow" in e.text and "verified" in e.text for e in prog.log)

    cfg = GenesisConfig(theme="Radium Frontier", tone="gritty", run_length="short", seed=99)
    s0, s1 = BufferScreen(80, 25), BufferScreen(80, 25)
    render_genesis_screen(s0, cfg, prog, 3.0, frame_idx=0)
    render_genesis_screen(s1, cfg, prog, 3.0, frame_idx=1)
    # Solid inner border stays stationary & world-colored (green) while outer parallax moves.
    assert s0._cells[1][1].ch == "╔" and s0._cells[1][1].color == "green"
    assert s1._cells[1][1].ch == "╔" and s1._cells[1][1].color == "green"
    assert s0.row_text(0) != s1.row_text(0)

