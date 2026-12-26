"""Tests for Genesis wizard UI flows and D-20 content ceiling filter."""

from __future__ import annotations

from udom.ui.screen import BufferScreen
from udom.ui.views.genesis import SEED_THEMES, check_content_ceiling, run_genesis_wizard


def test_wizard_seed_theme_and_tone() -> None:
    scr = BufferScreen(80, 25, keys=["b", "2", "1"])
    cfg = run_genesis_wizard(scr, default_seed=42)
    assert cfg.theme == SEED_THEMES[1][0]
    assert cfg.tone == "heroic"
    assert cfg.run_length == "short"
    assert not cfg.surprise
    assert cfg.seed == 42


def test_wizard_free_text_and_surprise() -> None:
    custom = list("Glass Desert")
    scr = BufferScreen(80, 25, keys=["f", *custom, "ENTER", "3", "2"])
    cfg = run_genesis_wizard(scr, default_seed=7)
    assert cfg.theme == "Glass Desert"
    assert cfg.tone == "grim"
    assert cfg.run_length == "standard"

    scr2 = BufferScreen(80, 25, keys=["r", "1", "3"])
    cfg2 = run_genesis_wizard(scr2, default_seed=99)
    assert cfg2.surprise is True
    assert cfg2.tone == "whimsical"
    assert cfg2.run_length == "long"
    assert cfg2.theme in {t[0] for t in SEED_THEMES}


def test_content_ceiling_filter() -> None:
    assert check_content_ceiling("A bleak kingdom of bone and iron.")[0] is True
    ok, reason = check_content_ceiling("An explicit sex dungeon.")
    assert ok is False and reason is not None
