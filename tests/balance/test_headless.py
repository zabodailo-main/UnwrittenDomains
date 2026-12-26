"""Tests for deterministic headless simulation and 1,000-duel sandboxed benchmark."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from udom.balance.headless import run_duel, run_explorer, run_job_sandboxed
from udom.rules.client import InProcessRules
from udom.sandbox.bwrap import is_bwrap_available

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"
BWRAP_OK, BWRAP_REASON = is_bwrap_available()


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


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
def test_1000_duels_inside_single_sandbox_under_60s() -> None:
    job = {
        "kind": "duels",
        "bot": "brute",
        "monster_id": "goblin_scout",
        "player_level": 1,
        "seeds": list(range(1000)),
    }
    t0 = time.perf_counter()
    res = run_job_sandboxed(STOCK_DIR, job, timeout_s=60.0)
    elapsed = time.perf_counter() - t0
    assert len(res["results"]) == 1000
    assert elapsed < 60.0, f"1,000 duels took {elapsed:.2f}s (budget < 60s)"
