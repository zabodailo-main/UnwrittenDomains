"""Tests for the full autopilot, in which the GM plays the hero, and for taking over from it."""

from __future__ import annotations

from typing import Any

import pytest
from tests.gm.test_autopilot import RDEF, ROOM, RULES, _add, _engine, _tile
from tests.gm.test_quests import _ask, _beside, _in_town

from udom.ai.provider import MODEL_OFF, AIRequest, AIResponse
from udom.ai.schemas import load_schema
from udom.engine.game import GameEngine, update_fov
from udom.gm.autopilot import OrderError, parse_order, parse_order_from_ai
from udom.gm.quests import current_quest
from udom.gm.self_play import SelfPlay, parse_goal, situation
from udom.ui.screen import BufferScreen


class _Player(BufferScreen):
    """An animated screen whose player types a command and presses one more key later."""

    supports_animation = True

    def __init__(self, press_after: int) -> None:
        super().__init__(100, 30)
        self.left = press_after

    def poll_key(self, timeout_ms: int = 0) -> str | None:
        if self._keys:
            return self.get_key()
        self.left -= 1
        if self.left < -200:
            raise EOFError("the player has to act in the chat")
        return "x" if self.left == 0 else None


class _Script:
    """A GM that gives one prepared answer after the other, and then only waits."""

    def __init__(self, *turns: Any) -> None:
        self.turns = list(turns)
        self.requests: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.requests.append(req)
        turn = self.turns.pop(0) if self.turns else [{"action": "wait", "steps": 1}]
        if isinstance(turn, str):
            return AIResponse(
                data=None, raw="", model="m", latency_s=0.1, usage={}, error=turn
            )
        data = turn if isinstance(turn, dict) else {"steps": turn}
        data = {"thought": "So be it.", "goal_reached": False, **data}
        return AIResponse(data=data, raw="{}", model="m", latency_s=0.1, usage={})


def _go(engine: GameEngine, words: str) -> str:
    """Type a command and return the last chat line. Reading a further key would raise."""
    engine.screen.push_keys(*words, "ENTER")
    assert engine._run_gm_chat() == 0
    return str(engine.state.gm_chat_history[-1]["text"])


def _run(engine: GameEngine, *steps: dict[str, Any]) -> str:
    order, problem = parse_order_from_ai(engine.state, RDEF, list(steps))
    assert order is not None, problem
    return engine._run_autopilot(order, lambda _: None)


# --- taking over ---------------------------------------------------------------------------


@pytest.mark.parametrize("pinned", [True, False])
def test_an_interrupted_walk_leaves_the_chat_at_once(pinned: bool) -> None:
    engine = _engine(ROOM, _Player(press_after=3))
    engine.settings["gm_chat_pinned"] = pinned
    _go(engine, "walk east 5")
    assert engine.autopilot.broke_off
    said = [m["text"] for m in engine.state.gm_chat_history if m["role"] == "gm"]
    logged = [m.text for m in engine.state.messages]
    assert said and not any(text and text in said[-1] for text in logged), "Told twice"


def test_an_enemy_coming_into_view_leaves_the_chat() -> None:
    engine = _engine(["@.......#....", "........#....", "............."])
    _add(engine, "actor", "cave_rat", 11, 1).stats["speed"] = 0
    assert "Danger" in _go(engine, "walk east 7") or engine.autopilot.broke_off


def test_an_order_that_ends_well_or_cannot_begin_stays_in_the_chat() -> None:
    engine = _engine(ROOM)
    engine.screen.push_keys(*"walk east 2", "ENTER")
    with pytest.raises(EOFError):
        engine._run_gm_chat()
    assert _tile(engine) == (8, 5)


# --- goals ---------------------------------------------------------------------------------


def test_goal_keywords() -> None:
    state = _engine(ROOM).state
    state.player().stats["level"] = 3
    for words, kind, number in (
        ("level 10", "level", 10),
        ("reach level 10", "level", 10),
        ("level up", "level", 4),
        ("gold 500", "gold", 500),
        ("500 gold", "gold", 500),
        ("depth 3", "depth", 3),
        ("turns 50", "turns", state.turn + 50),
        ("explore", "explore", 0),
        ("reach the surface", "surface", 0),
        ("quest", "quest", 0),
        ("all quests", "quests", 0),
        ("", "survive", 0),
        ("Find the lost Amulet", "free", 0),
    ):
        goal = parse_goal(state, RDEF, words)
        assert (goal.kind, goal.number) == (kind, number), words
    assert goal.text == "Find the lost Amulet"


def test_quest_goal_ends_with_its_own_quest() -> None:
    state, person = _in_town()
    _ask(state, person)
    quest = current_quest(state)
    assert quest is not None
    game = SelfPlay(state, RULES, "quest")
    assert game.goal.quest_id == quest["id"] and not game.finished()
    quest["status"] = "failed"
    assert "can't be finished" in game.finished()
    quest["status"] = "done"
    assert "Goal reached" in game.finished()


# --- the run -------------------------------------------------------------------------------


def test_gm_plays_until_the_goal_is_reached() -> None:
    provider = _Script(
        [{"action": "pickup", "item": "Nonsense"}],
        [{"action": "wait", "steps": 4}],
        [{"action": "go", "direction": "e", "steps": 3}],
    )
    engine = _engine(ROOM, ai_provider=provider)
    start = engine.state.turn
    last = _go(engine, "/autopilot go turns 7")
    assert "Goal reached: survive 7 turns" in last and "3 decisions" in last
    assert engine.state.turn == start + 7 and _tile(engine) == (9, 5)
    first, second = provider.requests[0], provider.requests[1]
    assert first.schema_id == "gm_self_play_flat" and "survive 7 turns" in first.prompt
    assert "{{" not in first.prompt
    assert "pickup Nonsense -> Refused" in second.prompt  # The GM learns why it failed.


def test_a_key_stops_the_gm_and_the_player_takes_over() -> None:
    engine = _engine(ROOM, _Player(press_after=12), ai_provider=_Script())
    assert "You took over" in _go(engine, "/autopilot go")


def test_the_autopilot_has_its_own_model_and_counter() -> None:
    provider = _Script([{"action": "wait", "steps": 4}])
    engine = _engine(ROOM, ai_provider=provider)
    engine.settings["roles"] = {
        "gm": {"model": "gemini-4-neon-high"},
        "autopilot": {"model": "ollama:gemma4:12b"},
    }
    _go(engine, "/autopilot go turns 4")
    assert [(r.role, r.model) for r in provider.requests] == [("autopilot", "ollama:gemma4:12b")]
    assert engine.budget is None or engine.budget.used["autopilot"] == 1

    engine.settings["roles"]["autopilot"]["model"] = MODEL_OFF
    engine.screen.push_keys(*"/autopilot go turns 4", "ENTER")
    with pytest.raises(EOFError):  # The chat stays open.
        engine._run_gm_chat()
    assert "Off is set for it" in engine.state.gm_chat_history[-1]["text"]
    assert len(provider.requests) == 1


def test_a_key_stops_the_gm_while_it_thinks() -> None:
    import threading

    cancelled = threading.Event()

    class _Slow(_Script):
        async def generate(self, req: AIRequest) -> AIResponse:
            assert cancelled.wait(10)
            return await super().generate(req)

    engine = _engine(ROOM, _Player(press_after=2), ai_provider=_Slow())
    engine.on_ai_cancel = cancelled.set
    turn = engine.state.turn
    assert "You took over" in _go(engine, "/autopilot go")
    assert engine.state.turn == turn


def test_the_run_ends_if_the_gm_fails_or_gets_nowhere() -> None:
    engine = _engine(ROOM, ai_provider=_Script("timeout", "timeout"))
    assert "doesn't answer (timeout)" in _go(engine, "/autopilot go")
    nonsense = [{"action": "pickup", "item": "Nonsense"}]
    engine = _engine(ROOM, ai_provider=_Script(*[nonsense] * 9))
    assert "getting nowhere" in _go(engine, "/autopilot go")
    engine = _engine(ROOM, ai_provider=_Script({"goal_reached": True, "steps": []}))
    assert "Goal reached: find peace" in _go(engine, "/autopilot go find peace")


def test_without_ai_or_with_a_reached_goal_the_chat_stays() -> None:
    for engine, words, answer in (
        (_engine(ROOM), "/autopilot go", "needs an AI model"),
        (_engine(ROOM, ai_provider=_Script()), "/autopilot go level 1", "nothing to do"),
    ):
        engine.screen.push_keys(*words, "ENTER")
        with pytest.raises(EOFError):
            engine._run_gm_chat()
        assert answer in engine.state.gm_chat_history[-1]["text"]


def test_situation_tells_what_the_hero_needs() -> None:
    engine = _engine(ROOM)
    state = engine.state
    state.player().state["needs"] = {"food": 8, "water": 25, "sleep": 100}
    state.player().stats["hp"] = 50
    text = situation(state, RULES)
    for part in ("50/200 (25%)", "food 8 (critical)", "water 25 (low)", "sleep 100 (fine)"):
        assert part in text


# --- the new orders ------------------------------------------------------------------------


def test_schemas_offer_only_orders_the_game_knows() -> None:
    state = _engine(ROOM).state
    flat = load_schema("gm_self_play_flat")["properties"]["steps"]["items"]
    local = load_schema("gm_self_play")["properties"]["steps"]["items"]["anyOf"]
    actions = set(flat["properties"]["action"]["enum"])
    assert actions == {a for one in local for a in one["properties"]["action"]["enum"]}
    for action in actions:
        _, problem = parse_order_from_ai(state, RDEF, [{"action": action}])
        assert problem is None or problem.code != "unknown_action", action


def test_fight_goes_on_until_the_enemy_is_dead() -> None:
    engine = _engine(ROOM)
    rat = _add(engine, "actor", "cave_rat", 9, 5)
    rat.stats["hp"] = rat.stats["hp_max"] = 30
    update_fov(engine.state, RDEF)
    _run(engine, {"action": "fight", "target": rat.name, "stop_below": 10})
    assert engine.state.entities.get(rat.id) is None
    assert engine.autopilot.arrived


def test_fight_stops_at_low_life() -> None:
    engine = _engine(ROOM)
    rat = _add(engine, "actor", "cave_rat", 7, 5)
    rat.stats["hp"] = rat.stats["hp_max"] = 5000
    update_fov(engine.state, RDEF)
    engine.state.player().stats["hp"] = 101
    words = _run(engine, {"action": "fight", "target": rat.name, "stop_below": 50})
    assert "We are hurt" in words and not engine.autopilot.arrived
    assert 0 < engine.state.player().stats["hp"] < 100


def test_refill_walks_to_the_water_and_drinks() -> None:
    engine = _engine(ROOM)
    state = engine.state
    refused = parse_order_from_ai(state, RDEF, {"action": "refill"})[1]
    assert isinstance(refused, OrderError) and refused.code == "no_water"
    wet = next(t["id"] for t in RDEF["terrain"] if "water" in t.get("tags", ()))
    state.current_level().set_tile(11, 5, wet)
    state.player().state.update(needs={"food": 90, "water": 20, "sleep": 90}, waterskin=0)
    update_fov(state, RDEF)
    _run(engine, {"action": "refill"})
    assert state.player().state["waterskin"] == 3
    assert state.player().state["needs"]["water"] > 90


def test_talk_walks_up_and_asks_for_work() -> None:
    state, person = _in_town()
    _beside(state, person)
    engine = GameEngine(state, RULES, BufferScreen(100, 30), settings={})
    update_fov(state, RDEF)
    _run(engine, {"action": "talk", "target": person.name, "about": "work"})
    assert engine.autopilot.arrived
    assert current_quest(state) is not None
    assert any("Do you have work for me?" in m["text"] for m in state.gm_chat_history)


def test_travel_leaves_town_crosses_the_land_and_finds_the_way_back() -> None:
    state, _ = _in_town()
    engine = GameEngine(state, RULES, BufferScreen(100, 30), settings={})
    town, name = state.current_level_id, state.current_level().name
    for refused, code in (("Nowhereville", "unknown_place"), (name, "no_way")):
        problem = parse_order_from_ai(state, RDEF, {"action": "travel", "target": refused})[1]
        assert problem is not None and problem.code == code
    _run(engine, {"action": "ascend"})
    outside = state.current_level()
    assert outside.kind == "overworld_chunk"
    for ent in list(state.entities.actors_on(outside.id)):
        if ent.id != state.player_id:
            state.entities.remove(ent.id)
    _run(engine, {"action": "travel", "target": name, "ignore_enemies": True})
    assert state.current_level_id == town and engine.autopilot.arrived


def test_plain_words_lead_to_a_town() -> None:
    state, _ = _in_town()
    engine = GameEngine(state, RULES, BufferScreen(100, 30), settings={})
    town, name = state.current_level_id, state.current_level().name
    assert parse_order(state, RDEF, f"go to {name}") is None  # The hero is there.
    _run(engine, {"action": "ascend"})
    for ent in list(state.entities.actors_on(state.current_level_id)):
        if ent.id != state.player_id:
            state.entities.remove(ent.id)
    for text in ("go to town", "return to the nearest town", f"go back to {name}"):
        order = parse_order(state, RDEF, text)
        assert order is not None and (order.kind, order.names) == ("travel", (name,)), text
    for text in ("should i go to town?", "go to town and sell all", "go to nowhereville"):
        assert parse_order(state, RDEF, text) is None, text
    for raw in (
        {"action": "go", "target": name},
        {"action": "travel", "name": name},
        {"action": "travel", "target": "town"},
    ):
        order, problem = parse_order_from_ai(state, RDEF, raw)
        assert problem is None and order is not None and order.kind == "travel"
    _run(engine, {"action": "travel", "target": "town", "ignore_enemies": True})
    assert state.current_level_id == town


def test_quest_order_needs_a_quest() -> None:
    engine = _engine(ROOM, BufferScreen(100, 30))
    refused = parse_order_from_ai(engine.state, RDEF, {"action": "quest"})[1]
    assert refused is not None and refused.code == "no_quest"
