"""Monsters that poison their victim or make it bleed."""

from __future__ import annotations

import copy

import pytest

from udom.engine.actions import tick_actor_turn
from udom.engine.game import GameState, new_game
from udom.engine.items import format_item_stats
from udom.engine.ops import apply_ops
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.api import Ctx, Rng
from udom.rules.client import InProcessRules, snapshot_entity
from udom.ui.screen import BufferScreen
from udom.ui.views.status import render_status

RULES = InProcessRules()
RDEF = RULES.define()


def _bitten(seed: int, monster: str, *, hp: float = 500.0, old_save: bool = False) -> GameState:
    """Let a monster strike the hero once."""
    state = new_game(RULES, seed=3)
    hero = state.player()
    hero.stats["hp"] = hero.stats["hp_max"] = hp
    tpl = next(t for t in RDEF["monster_templates"] if t["id"] == monster)
    foe = spawn_entity_from_template(state.entities, "actor", tpl, state.current_level_id, 1, 1)
    if old_save:
        foe.tags.clear()
    ctx = Ctx(
        rng=Rng(seed),
        turn=1,
        actor=snapshot_entity(foe, state.entities),
        target=snapshot_entity(hero, state.entities),
    )
    state.messages.clear()
    apply_ops(state, RULES.melee(ctx), RDEF)
    return state


@pytest.mark.parametrize("old_save", [False, True])
@pytest.mark.parametrize(
    ("monster", "status", "dmg"),
    [("ghoul", "poisoned", 1), ("wild_dog", "bleeding", 1), ("void_stalker", "bleeding", 2)],
)
def test_some_hits_cause_a_condition(monster: str, status: str, dmg: int, old_save: bool) -> None:
    hits = caused = 0
    for seed in range(80):
        state = _bitten(seed, monster, old_save=old_save)
        hero = state.player()
        hit = hero.stats["hp"] < 500
        hits += hit
        if hero.statuses:
            assert hit
            assert set(hero.statuses) == {status}
            assert hero.statuses[status]["data"]["dmg"] == dmg
            assert any("suffers from" in m.text for m in state.messages)
            caused += 1
    assert 0.15 < caused / hits < 0.45


def test_other_monsters_and_deadly_blows_cause_none() -> None:
    assert not any(_bitten(seed, "cave_rat").player().statuses for seed in range(60))
    for seed in range(60):
        state = _bitten(seed, "ghoul", hp=1.0)
        assert not any("suffers from" in m.text for m in state.messages)


def test_condition_hurts_until_it_runs_out() -> None:
    state = new_game(RULES, seed=3)
    hero = state.player()
    hero.stats["hp"] = hero.stats["hp_max"] = 500.0
    for status in ("poisoned", "bleeding"):
        hero.statuses[status] = {"turns_left": 3, "data": {"dmg": 2}}
    state.messages.clear()
    for _ in range(5):
        tick_actor_turn(state, hero.id, RULES)
    assert not hero.statuses
    texts = [m.text for m in state.messages]
    assert sum("suffers from poison (-2)" in t for t in texts) == 3
    assert sum("suffers from bleeding (-2)" in t for t in texts) == 3


def test_antidote_text_and_status_row_use_the_names_of_the_world() -> None:
    rdef = copy.deepcopy(RDEF)
    next(s for s in rdef["statuses"] if s["id"] == "poisoned")["name"] = "Verdigris"
    antidote = next(t for t in rdef["item_templates"] if t["id"] == "antidote")
    assert "Cures Verdigris/bleed" in format_item_stats(antidote, rules_def=rdef)

    state = new_game(RULES, seed=3)
    state.player().statuses["poisoned"] = {"turns_left": 3, "data": {}}
    screen = BufferScreen(60, 24)
    render_status(screen, state, rdef)
    assert "[verdigris]" in screen.render_text()
