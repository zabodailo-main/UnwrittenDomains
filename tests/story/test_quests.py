"""Tests for typed engine-verifiable quests."""

from __future__ import annotations

from udom.engine.game import new_game
from udom.rules.client import InProcessRules
from udom.story.chronicle import append_event
from udom.story.quests import Quest, QuestObjective, evaluate_quests, seed_quest_from_thread


def test_typed_quest_verification() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=5)
    q_go = seed_quest_from_thread(
        {"id": "t1", "title": "Enter D1"}, objective_kind="goto", target="dng:1:1"
    )
    q_kill = Quest(
        id="q_kill",
        title="Slay Rat",
        thread_id="t2",
        objectives=[QuestObjective(kind="kill", target="cave_rat")],
    )
    q_fetch = Quest(
        id="q_fetch",
        title="Carry Ration",
        thread_id="t3",
        objectives=[QuestObjective(kind="fetch", target="ration")],
    )

    state.current_level_id = "dng:1:1"
    append_event(state, "kill", "Slew Cave Rat", actors=["tpl:cave_rat"], weight=0.3)
    done = evaluate_quests(state, [q_go, q_kill, q_fetch])
    assert "q_t1" in done
    assert "q_kill" in done
    assert "q_fetch" in done  # fighter starts with ration
    assert q_go.status == "completed"
