"""Tests for Chronicle v0 event logging, JSONL persistence, and death screen rendering."""

from __future__ import annotations

from pathlib import Path

from udom.engine.actions import descend_or_enter, handle_post_effects
from udom.engine.game import new_game
from udom.engine.level import provide_location_level
from udom.engine.save import save_game
from udom.rules.client import InProcessRules
from udom.story.chronicle import (
    compute_event_weight,
    parse_jsonl,
    top_highlights,
    weighted_sum_since,
)
from udom.ui.screen import BufferScreen
from udom.ui.views.death import render_death


def test_chronicle_records_lifecycle_events_and_renders_on_death(tmp_path: Path) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=404, race_id="orc", class_id="fighter", player_name="Kael")
    hero = state.player()
    assert any(ev["type"] == "discover" for ev in state.chronicle)

    # Enter town -> logs enter event.
    ow = state.levels["ow:0,0"]
    town_ex = next(e for e in ow.exits if e.get("loc_kind") == "town")
    hero.pos = (ow.id, town_ex["pos"][0], town_ex["pos"][1])
    descend_or_enter(state, hero.id, rules, level_provider=provide_location_level)
    assert any(ev["type"] == "enter" for ev in state.chronicle)

    # Kill monster with enough XP to level up -> logs kill + level_up.
    rat = state.entities.create(
        "actor",
        "Dire Rat",
        "r",
        "red",
        pos=(state.current_level_id, 1, 1),
        template_id="cave_rat",
        tags={"beast"},
        stats={"hp": 0, "hp_max": 10, "xp_value": 45, "danger": 2},
        faction="hostile",
    )
    handle_post_effects(state, rules, hero.id, [rat.id])
    types = {ev["type"] for ev in state.chronicle}
    assert "kill" in types
    assert "level_up" in types

    # Near-death -> logs near_death.
    hero.stats["hp"] = 2.0
    handle_post_effects(state, rules, None, [hero.id])
    assert any(ev["type"] == "near_death" for ev in state.chronicle)

    # Death -> logs death.
    hero.stats["hp"] = 0.0
    handle_post_effects(state, rules, None, [hero.id])
    assert not state.alive
    assert any(ev["type"] == "death" for ev in state.chronicle)

    # Save writes valid JSONL.
    run_dir = save_game(state, saves_dir=tmp_path / "saves")
    parsed = parse_jsonl((run_dir / "chronicle.jsonl").read_text(encoding="utf-8"))
    assert len(parsed) == len(state.chronicle)
    assert top_highlights(state.chronicle, limit=1)[0]["type"] == "death"

    # Death screen renders cause, turn count, and chronicle deeds.
    scr = BufferScreen(80, 25)
    render_death(scr, state)
    out = scr.render_text()
    assert "Kael" in out
    assert state.cause_of_death in out
    assert "Dire Rat" in out
    assert compute_event_weight("kill", danger=10) > compute_event_weight("kill", danger=1)
    assert compute_event_weight("kill", danger=1, is_unique=True) >= 0.9
    assert weighted_sum_since(state.chronicle, 0) > 1.0
