"""The difficulty scales the hits between the hero and others (D-155)."""

from __future__ import annotations

import pytest

from udom.engine import difficulty
from udom.engine.game import GameState, new_game
from udom.engine.ops import apply_ops
from udom.engine.save import deserialize_state, serialize_state
from udom.engine.universe import save_universe
from udom.gm.chat import apply_god_ops, handle_chat_command
from udom.rules.client import InProcessRules


def _game() -> tuple[GameState, InProcessRules, int, int]:
    rules = InProcessRules()
    state = new_game(rules, seed=3, world_concept={"name": "Test", "tone": "whimsical"})
    hero = state.player()
    hero.stats.update(hp=100.0, hp_max=100.0)
    assert hero.pos is not None
    foe = state.entities.create(
        "actor", "Ogre", "O", "red", pos=hero.pos, stats={"hp": 100.0, "hp_max": 100.0},
        faction="hostile",
    )
    return state, rules, hero.id, foe.id


def _hit(state: GameState, rules: InProcessRules, target: int, source: int | None) -> float:
    victim = state.entities.get(target)
    assert victim is not None
    before = victim.stats["hp"]
    op = {"op": "damage", "target": target, "amount": 10.0, "source": source, "math": "10 dmg"}
    apply_ops(state, [{"op": "message", "text": "A hit for 10."}, op], rules.define())
    return before - victim.stats["hp"]


@pytest.mark.parametrize(
    ("level", "taken", "dealt"), [("", 10, 10), ("heroic", 15, 8), ("grim", 20, 6)]
)
def test_only_hits_between_the_hero_and_others_change(
    level: str, taken: int, dealt: int
) -> None:
    state, rules, hero, foe = _game()
    if level:
        difficulty.change(state, level)
    assert _hit(state, rules, hero, foe) == taken
    # The log and the queue of new messages name the damage that was really done.
    assert state.unread_messages[-1] == f"A hit for {taken}."
    assert [m.text for m in state.messages if m.text.startswith("A hit")] == [
        f"A hit for {taken}."
    ]
    assert _hit(state, rules, foe, hero) == dealt
    assert _hit(state, rules, hero, None) == 10
    assert _hit(state, rules, hero, hero) == 10


def test_the_gm_changes_it_by_command_by_sentence_and_in_god_mode() -> None:
    state, rules, _, _ = _game()
    assert handle_chat_command(state, "/difficulty heroic", rules) is not None
    assert difficulty.current(state).id == state.world_concept["tone"] == "heroic"
    assert handle_chat_command(state, "set difficulty to grim please", rules) is not None
    assert difficulty.current(deserialize_state(serialize_state(state))).id == "grim"

    op = {"op": "set_difficulty", "level": "whimsical"}
    assert apply_god_ops(state, [op], rules)[0] == 0
    state.god_mode = True
    assert apply_god_ops(state, [op], rules)[0] == 1
    assert difficulty.current(state).id == "whimsical"


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("do you mind changing the difficulty level from Whimsy to Heroic", "heroic"),
        ("make the difficulty grim", "grim"),
        ("switch difficulty to whymsical", "whimsical"),
        ("what changes if I set the difficulty to grim?", ""),
        ("is heroic difficulty hard?", ""),
        ("change the difficulty", ""),
        ("tell me a heroic tale", ""),
    ],
)
def test_a_sentence_changes_it_only_if_it_is_an_order(text: str, level: str) -> None:
    assert difficulty.asked_for(text) == level


def test_saving_the_universe_again_keeps_its_own_tone(tmp_path) -> None:
    state, rules, _, _ = _game()
    dirs = {"universes_dir": tmp_path / "u", "gallery_dir": tmp_path / "g"}
    save_universe(state, rules.define(), **dirs)
    difficulty.change(state, "heroic")
    concept = save_universe(state, rules.define(), **dirs)["world_concept"]
    assert concept["tone"] == "whimsical"
    assert "difficulty" not in concept
