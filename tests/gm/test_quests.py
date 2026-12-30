"""Delivery quests: offer, directions, the item in the dungeon, hand-over and reward."""

from __future__ import annotations

from typing import Any

import pytest

from udom.ai.provider import AIRequest, AIResponse
from udom.engine.actions import descend_or_enter, move_or_bump
from udom.engine.entities import Entity
from udom.engine.game import GameState, new_game
from udom.engine.level import provide_location_level
from udom.engine.loot import _drop
from udom.engine.save import deserialize_state, serialize_state
from udom.gm import quests
from udom.gm.chat import handle_chat_command
from udom.gm.dialogue import run_dialogue_turn
from udom.rules.client import InProcessRules

RULES = InProcessRules()


def _template(tid: str) -> dict[str, Any]:
    return next(t for t in RULES.define()["item_templates"] if t["id"] == tid)


def _give(state: GameState, quest: dict[str, Any]) -> None:
    pos = state.player().pos
    assert pos is not None
    item = _drop(state, _template(quest["template"]), pos)
    item.pos = None
    state.player().inventory.append(item.id)


def _stand_at(state: GameState, level_id: str, x: int, y: int) -> None:
    state.player().pos = (level_id, x, y)
    state.current_level_id = level_id


def _enter(state: GameState, map_id: str, ex: dict[str, Any]) -> None:
    _stand_at(state, map_id, *ex["pos"])
    result = descend_or_enter(
        state, state.player_id, RULES, level_provider=provide_location_level
    )
    assert result.transitioned


def _in_town(seed: int = 5) -> tuple[GameState, Entity]:
    state = new_game(RULES, seed=seed, offline_mode=True)
    if not list(quests._entrances(state, "town")):
        from udom.engine.level import ensure_overworld_chunk

        for cx in range(-2, 3):
            for cy in range(-2, 3):
                ensure_overworld_chunk(state, cx, cy, RULES.define())
    level, ex, _ = next(quests._entrances(state, "town"))
    _enter(state, level.id, ex)
    return state, quests._people(state, state.current_level_id)[0]


def _ask(state: GameState, npc: Entity, text: str = "Do you have a quest?", **kw: Any) -> str:
    return run_dialogue_turn(state, f"e:{npc.id}", npc.name, text, RULES, **kw).reply


def _beside(state: GameState, npc: Entity) -> tuple[int, int]:
    assert npc.pos is not None
    lid, x, y = npc.pos
    level = state.levels[lid]
    others = [
        a.pos for a in state.entities.actors_on(lid) if a.id not in (npc.id, state.player_id)
    ]

    def company(way: tuple[int, int]) -> int:
        """Count who else is next to that spot: the game would ask whom to talk to."""
        sx, sy = x + way[0], y + way[1]
        return sum(p is not None and max(abs(p[1] - sx), abs(p[2] - sy)) <= 1 for p in others)

    for dx, dy in sorted(((1, 0), (-1, 0), (0, 1), (0, -1)), key=company):
        spot = (x + dx, y + dy)
        if level.in_bounds(*spot) and state.entities.actor_at(lid, *spot) is None:
            _stand_at(state, lid, *spot)
            return -dx, -dy
    raise AssertionError("no room")


def _texts(state: GameState) -> str:
    return "\n".join(m.text for m in state.messages)


def _deliver_only(monkeypatch: pytest.MonkeyPatch) -> None:
    real_offer = quests.offer

    def _wrapped(state: GameState, giver: Entity, rules_def: dict[str, Any], **kw: Any) -> Any:
        kw.setdefault("kind", "deliver")
        return real_offer(state, giver, rules_def, **kw)

    monkeypatch.setattr(quests, "offer", _wrapped)


def test_a_quest_names_a_real_person_elsewhere_and_an_item_that_can_be_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deliver_only(monkeypatch)
    state, giver = _in_town()
    reply = _ask(state, giver)
    (quest,) = state.quests
    recipient = state.entities.get(quest["to_id"])
    assert recipient is not None and recipient.pos is not None
    assert recipient.pos[0] == quest["level"] != state.current_level_id
    assert quest["item"] in reply and quest["to"] in reply
    assert f"Quest from {giver.name}" in _texts(state)

    _ask(state, giver)
    assert len(state.quests) == 1  # Asking again repeats it.

    source = quest["source"]
    assert source is not None and f"One lies in {source['name']}" in _texts(state)
    ex = state.levels[source["map"]].exit_at(*source["pos"])
    assert ex is not None
    _enter(state, source["map"], ex)
    assert quests._on_floor(state, quest, state.current_level_id)
    assert "lies on the first floor" in quests.next_step(state, quest)


def test_directions_point_to_the_town_outside_and_to_the_person_inside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deliver_only(monkeypatch)
    state, giver = _in_town()
    _ask(state, giver)
    (quest,) = state.quests
    _give(state, quest)
    for level, ex, spot in quests._entrances(state, "town"):
        if ex.get("to_level") == quest["level"]:
            _stand_at(state, level.id, *ex["pos"])
            assert quests.world_spot(state, quest["level"]) == spot
            assert f"{quest['place']} is right here" in quests.next_step(state, quest)
            before = len(state.messages)
            _enter(state, level.id, ex)
            new = " ".join(m.text for m in state.messages[before:])
            assert f"{quest['to']} is " in new and " of here, about " in new
            return
    pytest.fail("the recipient is not in a town")


@pytest.mark.parametrize("bump", [True, False])
def test_the_recipient_takes_the_item_and_the_hero_gets_xp(
    bump: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    _deliver_only(monkeypatch)
    state, giver = _in_town()
    _ask(state, giver)
    (quest,) = state.quests
    hero = state.player()
    recipient = state.entities.get(quest["to_id"])
    assert recipient is not None
    step = _beside(state, recipient)

    _ask(state, recipient, "hello")
    assert quest["status"] == "open"  # Nothing to hand over yet.

    _give(state, quest)
    item = next(i for i in quests._carried(state) if i.template_id == quest["template"])
    hero.inventory.remove(item.id)
    hero.equipment["spare"] = item.id
    _ask(state, recipient, "hello")
    assert quest["status"] == "open" and "Take the" in _texts(state)

    del hero.equipment["spare"]
    hero.inventory.append(item.id)
    if bump:
        assert move_or_bump(state, hero.id, *step, RULES).ok
    else:
        _ask(state, recipient, "hello")
    assert quest["status"] == "done"
    assert state.entities.get(item.id) is None and item.id not in hero.inventory
    step_xp = RULES.define()["xp_table"][1]
    assert step_xp * 30 // 100 <= hero.stats["xp"] <= step_xp * 75 // 100
    assert hero.stats["level"] == 1


def test_at_the_highest_level_the_reward_includes_money(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deliver_only(monkeypatch)
    state, giver = _in_town()
    _ask(state, giver)
    (quest,) = state.quests
    hero = state.player()
    hero.stats["level"] = len(RULES.define()["xp_table"])
    _give(state, quest)
    gold = hero.stats.get("gold", 0)
    assert quests.deliver(state, quest["to_id"], RULES) is quest
    assert hero.stats["gold"] > gold


def test_a_quest_fails_when_its_recipient_is_dead(monkeypatch: pytest.MonkeyPatch) -> None:
    _deliver_only(monkeypatch)
    state, giver = _in_town()
    _ask(state, giver)
    state.entities.remove(state.quests[0]["to_id"])
    assert quests.open_quests(state) == []
    assert state.quests[0]["status"] == "failed" and "Quest failed" in _texts(state)


def test_the_ai_can_notice_a_request_for_work_but_gets_the_facts_from_the_game() -> None:
    class _Talker:
        prompt = ""

        async def generate(self, req: AIRequest) -> AIResponse:
            self.prompt = req.prompt
            data = {"reply": "I do have something.", "topics": [], "wants_work": True}
            return AIResponse(data=data, raw="", model="m", latency_s=0.0)

    state, giver = _in_town()
    state.offline_mode = False
    talker = _Talker()
    _ask(state, giver, "Anything I should do for you?", provider=talker)
    (quest,) = state.quests
    _ask(state, giver, "Where was that quest again?", provider=talker)
    assert len(state.quests) == 1 and quests.goal(quest) in talker.prompt


def test_quests_are_saved_listed_and_dropped() -> None:
    state, giver = _in_town()
    _ask(state, giver)
    again = deserialize_state(serialize_state(state))
    assert again.quests == state.quests
    listed = handle_chat_command(again, "/quests", RULES)
    assert listed is not None and again.quests[0]["from"] in listed["reply"]
    handle_chat_command(again, "/quests drop 1", RULES)
    assert quests.open_quests(again) == [] and len(quests.open_quests(state)) == 1


def test_known_places_do_not_claim_an_early_town_was_visited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deliver_only(monkeypatch)
    state, giver = _in_town()
    _ask(state, giver)
    place = state.quests[0]["place"]
    entry = next(p for p in quests.known_places(state) if p["name"] == place)
    assert not entry["entered"] and state.quests[0]["to"] in entry["people"]
