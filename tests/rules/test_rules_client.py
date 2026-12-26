"""Tests for RulesClient (AST gate enforcement, parity, batching, sandboxed game loop)."""

from __future__ import annotations

import math
import time
from pathlib import Path

import pytest

from udom.engine.game import GameEngine, new_game
from udom.rules.api import Ctx, Rng, Snapshot
from udom.rules.client import InProcessRules, RulesClient
from udom.sandbox.bwrap import is_bwrap_available
from udom.ui.screen import BufferScreen

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"
BWRAP_OK, BWRAP_REASON = is_bwrap_available()


def test_rules_client_rejects_bad_ast_before_launch(tmp_path: Path) -> None:
    bad = tmp_path / "bad_rules"
    bad.mkdir()
    (bad / "core.py").write_text("import os\ndef define():\n    return {}\n", encoding="utf-8")
    with pytest.raises(PermissionError, match="AST gate"):
        RulesClient(bad)


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
def test_rules_client_parity_and_sandboxed_turn_latency() -> None:
    inproc = InProcessRules()
    with RulesClient(STOCK_DIR) as client:
        # define() cached and matches in-process.
        assert client.define() == inproc.define()
        assert client.define() is client.define()
        assert client.laws_metadata() == inproc.laws_metadata()

        # Core functions: exact determinism & schema parity with in-process.
        ch_c1 = client.create_character("human", "fighter", Rng(77))
        ch_c2 = client.create_character("human", "fighter", Rng(77))
        assert ch_c1 == ch_c2
        ch_i = inproc.create_character("human", "fighter", Rng(77))
        assert set(ch_c1["stats"]) == set(ch_i["stats"])
        assert ch_c1["inventory"] == ch_i["inventory"]
        assert ch_c1["abilities"] == ch_i["abilities"]
        assert 15.0 <= ch_c1["stats"]["gold"] <= 35.0

        snap = Snapshot(id=1, kind="actor", name="Hero", tags=("player",), stats=ch_c1["stats"])
        foe = Snapshot(
            id=2,
            kind="actor",
            name="Rat",
            tags=("hostile",),
            stats={"hp": 8.0, "hp_max": 8.0, "str": 5.0, "dex": 9.0},
        )
        assert client.derive(snap) == inproc.derive(snap)
        assert client.speed(snap) == inproc.speed(snap)
        assert client.speeds_batch([snap, foe]) == [inproc.speed(snap), inproc.speed(foe)]
        assert client.is_dead(snap) == inproc.is_dead(snap)
        # Melee determinism with identical seed input.
        m1 = client.melee(Ctx(rng=Rng(55), actor=snap, target=foe))
        m2 = client.melee(Ctx(rng=Rng(55), actor=snap, target=foe))
        assert m1 == m2 and len(m1) >= 1

        # Drive a 40-turn scripted dungeon game entirely inside bwrap and measure median turn time.
        state = new_game(client, seed=1234, player_name="SandboxedHero")
        keys = ["l"] * 10 + [">"] + ["h", "l", ".", "j", "k"] * 6
        scr = BufferScreen(80, 25, keys=[*keys, "Q"])
        eng = GameEngine(state, client, scr)
        timings_ms: list[float] = []
        eng._run_world_until_player()
        for k in keys:
            t0 = time.perf_counter()
            cost = eng.handle_player_key(k)
            if cost > 0 and state.alive:
                state.turn += 1
                eng._run_world_until_player()
            timings_ms.append((time.perf_counter() - t0) * 1000.0)
            if not state.alive:
                break
        timings_ms.sort()
        median_ms = timings_ms[math.floor(len(timings_ms) * 0.5)]
        assert state.turn >= 20
        assert median_ms < 20.0, f"Median turn latency {median_ms:.2f} ms exceeded 20 ms budget"
