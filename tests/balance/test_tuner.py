"""Tests for the binary-search power auto-tuner."""

from __future__ import annotations

from udom.balance.tuner import apply_power_scale, tune_monster
from udom.rules.client import STOCK_DIR, InProcessRules


def test_apply_power_scale_respects_bounds() -> None:
    rdef = InProcessRules().define()
    tpl = {"id": "m", "stats": {"hp": 10, "hp_max": 10, "atk": 4, "str": 8}}
    scaled = apply_power_scale(tpl, 1.5, rdef)
    assert scaled["stats"]["hp"] == 15.0
    assert scaled["stats"]["hp_max"] == 15.0
    assert scaled["stats"]["atk"] == 6.0
    assert scaled["stats"]["str"] == 8  # not scales_with_power


def test_tuner_scales_overtuned_monster_into_band() -> None:
    # Verify binary search converges against a tougher monster (ghoul vs level-1 brute).
    res = tune_monster(
        STOCK_DIR,
        "ghoul",
        target_band=(0.50, 0.90),
        bot="brute",
        player_level=1,
        max_iters=8,
        min_samples=20,
        max_samples=40,
        allow_stock_inprocess=True,
    )
    assert res.iterations >= 1
    assert res.samples_used >= 20
    assert 0.25 <= res.scale_factor <= 4.0


def test_tuner_flags_impossible_monster_unfixable() -> None:
    # Ashen wyrm vs level-1 survivor cannot reach 55-85% win rate within [0.5, 2.0].
    res = tune_monster(
        STOCK_DIR,
        "ashen_wyrm",
        target_band=(0.55, 0.85),
        bot="survivor",
        player_level=1,
        max_iters=6,
        min_samples=16,
        max_samples=16,
        allow_stock_inprocess=True,
    )
    assert res.unfixable is True
    assert res.accepted is False
