"""Tests for atomic save/load, identical state_hash round-trip, and permadeath."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.engine.game import GameEngine, new_game
from udom.engine.save import (
    PermadeathError,
    archive_dead_run,
    list_saves,
    load_game,
    save_game,
    state_hash,
)
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen


def test_save_load_preserves_identical_state_hash(tmp_path: Path) -> None:
    saves = tmp_path / "saves"
    rules = InProcessRules()
    state = new_game(rules, seed=31415, race_id="elf", class_id="wizard", player_name="Sera")
    # Drive movement into the town gate and enter it.
    keys = ["h"] * 8 + [">", "l", "l", "Q"]
    eng = GameEngine(state, rules, BufferScreen(80, 25, keys=keys))
    eng.run()

    before = state_hash(state)
    run_dir = save_game(state, saves_dir=saves)
    assert (run_dir / "run.json").is_file()
    assert (run_dir / "state.json").is_file()
    assert (run_dir / "chronicle.jsonl").is_file()
    assert len(list_saves(saves)) == 1

    loaded = load_game(run_dir, graveyard_root=tmp_path / "graveyard")
    assert state_hash(loaded) == before


def test_permadeath_archives_and_refuses_load(tmp_path: Path) -> None:
    saves = tmp_path / "saves"
    graveyard = tmp_path / "graveyard"
    rules = InProcessRules()
    state = new_game(rules, seed=999, player_name="Brin")
    save_path = save_game(state, saves_dir=saves)
    assert save_path.is_dir()

    state.cause_of_death = "Slain by Cave Rat"
    archived = archive_dead_run(state, saves_dir=saves, graveyard_dir=graveyard)
    assert not save_path.exists()
    assert archived.is_dir()
    assert list_saves(saves) == []

    with pytest.raises(PermadeathError):
        load_game(archived, graveyard_root=graveyard)
