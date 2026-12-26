"""Tests verifying all 5 reference bots work cleanly on The Old Law."""

from __future__ import annotations

import pytest

from udom.balance.headless import run_duel, run_explorer
from udom.rules.client import InProcessRules


@pytest.mark.parametrize(
    ("bot_name", "class_id"),
    [
        ("brute", "fighter"),
        ("caster", "wizard"),
        ("skirmisher", "archer"),
        ("survivor", "priest"),
        ("explorer", "fighter"),
    ],
)
def test_all_bots_beat_early_stock_monster(bot_name: str, class_id: str) -> None:
    rules = InProcessRules()
    wins = sum(
        1
        for seed in range(20)
        if run_duel(rules, bot_name, "cave_rat", seed, class_id=class_id)["won"]
    )
    assert wins / 20 >= 0.65, f"{bot_name} ({class_id}) win rate too low: {wins}/20"


def test_explorer_bot_runs_dungeon() -> None:
    rules = InProcessRules()
    res = run_explorer(rules, seed=17, race_id="human", class_id="fighter", target_danger=3)
    assert res["max_danger"] >= 1
    assert res["turns"] >= 1
