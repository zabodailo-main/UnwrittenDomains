"""Tests for deterministic headless simulation and 1,000-duel in-process benchmark."""

from __future__ import annotations

import time
from pathlib import Path

from udom.balance.headless import run_duel, run_explorer, run_job
from udom.rules.client import InProcessRules

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"


def test_duel_and_explorer_are_deterministic() -> None:
    rules = InProcessRules()
    d1 = run_duel(rules, "brute", "cave_rat", seed=42)
    d2 = run_duel(rules, "brute", "cave_rat", seed=42)
    assert d1 == d2
    assert isinstance(d1["won"], bool)
    assert d1["turns"] >= 1

    e1 = run_explorer(rules, seed=101, target_danger=3, max_turns=250)
    e2 = run_explorer(rules, seed=101, target_danger=3, max_turns=250)
    assert e1 == e2
    assert e1["max_danger"] >= 1


def test_1000_duels_inprocess_under_60s() -> None:
    job = {
        "kind": "duels",
        "bot": "brute",
        "monster_id": "goblin_scout",
        "player_level": 1,
        "seeds": list(range(1000)),
    }
    t0 = time.perf_counter()
    res = run_job(STOCK_DIR, job, timeout_s=60.0)
    elapsed = time.perf_counter() - t0
    assert len(res["results"]) == 1000
    assert elapsed < 60.0, f"1,000 duels took {elapsed:.2f}s (budget < 60s)"
