"""Tests for balance metrics, bands.json curve, and udom --sim CLI."""

from __future__ import annotations

from udom.balance.metrics import (
    load_bands,
    summarize_duels,
    summarize_survival,
    wilson_interval,
)
from udom.cli import main


def test_bands_json_covers_danger_1_to_50() -> None:
    bands = load_bands()
    assert len(bands["danger_curve"]) == 50
    for d in range(1, 51):
        assert str(d) in bands["danger_curve"]
    assert bands["monster_normal"]["win_rate_min"] == 0.55
    assert bands["monster_normal"]["win_rate_max"] == 0.85


def test_wilson_and_summaries() -> None:
    lo, hi = wilson_interval(0, 0)
    assert (lo, hi) == (0.0, 1.0)
    lo2, hi2 = wilson_interval(50, 100)
    assert 0.39 < lo2 < 0.42
    assert 0.58 < hi2 < 0.61

    ds = summarize_duels(
        [
            {
                "won": True,
                "turns": 4,
                "dmg_dealt": 10.0,
                "dmg_taken": 3.0,
                "bot_hp_max": 20.0,
                "monster_hp_max": 10.0,
            },
            {
                "won": False,
                "turns": 6,
                "dmg_dealt": 5.0,
                "dmg_taken": 20.0,
                "bot_hp_max": 20.0,
                "monster_hp_max": 10.0,
            },
        ]
    )
    assert ds.wins == 1 and ds.n == 2 and ds.win_rate == 0.5 and ds.mean_ttk == 4.0

    ss = summarize_survival(
        [
            {"reached_target": True, "max_danger": 5, "level_reached": 3, "kills": 9},
            {"reached_target": False, "max_danger": 2, "level_reached": 1, "kills": 2},
        ]
    )
    assert ss.survival_rate == 0.5 and ss.mean_max_danger == 3.5


def test_cli_sim_runs_cleanly(capsys: object) -> None:
    rc = main(["--sim"])
    assert rc == 0
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "Balance Report" in captured.out
    assert "Explorer survival" in captured.out
