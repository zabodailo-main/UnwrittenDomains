"""Priests beside the altars, and the work and gossip of each kind of person."""

from __future__ import annotations

from typing import Any

import pytest
from tests.gm.test_quests import _beside, _give, _in_town

from udom.engine import trade
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.priests import ensure_priests, god_of, is_priest, shunned_gods
from udom.engine.save import deserialize_state, serialize_state
from udom.gm import quests, requests, roles, rumors
from udom.gm.dialogue import run_dialogue_turn
from udom.gods.pantheon import convert_altar, desecrate_altar, opposed_gods
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
RDEF = RULES.define()
GODS: list[dict[str, Any]] = [
    {"id": "sun", "name": "Auris", "domain": "healing light", "alignment": "lawful good"},
    {"id": "war", "name": "Brakk", "domain": "war", "alignment": "chaotic evil"},
    {"id": "sea", "name": "Cyra", "domain": "storm", "alignment": "neutral"},
]


def _altars(state: GameState) -> list[tuple[str, int, int]]:
    return [
        (level.id, n % level.width, n // level.width)
        for level in state.levels.values()
        for n, tile in enumerate(level.terrain)
        if tile == "altar"
    ]


def _priests(state: GameState) -> list[Entity]:
    return [e for lid in state.levels for e in state.entities.actors_on(lid) if is_priest(e)]


def _world(serves: str = "sun") -> tuple[GameState, Entity]:
    """Return a world with altars of several gods, and a priest of one of them."""
    state, _ = _in_town()
    state.pantheon = [dict(g) for g in GODS]
    quests.explore_around(state, RDEF)
    priest = _priests(state)[0]
    priest.state["god_id"] = serves
    return state, priest


def _person(state: GameState, name: str, *tags: str) -> Entity:
    return state.entities.create(
        "actor", name, "@", "white", pos=state.player().pos, tags={"npc", *tags}, faction="peaceful"
    )


def _say(state: GameState, npc: Entity, text: str) -> str:
    return run_dialogue_turn(state, f"e:{npc.id}", npc.name, text, RULES).reply


def test_every_altar_has_one_priest_nearby_and_old_saves_get_theirs() -> None:
    state, _ = _world()
    altars = _altars(state)
    assert len(altars) > 2
    assert sorted(tuple(p.state["altar"]) for p in _priests(state)) == sorted(altars)
    for priest in _priests(state):
        lid, x, y = priest.state["altar"]
        assert priest.pos is not None and priest.pos[0] == lid
        assert max(abs(priest.pos[1] - x), abs(priest.pos[2] - y)) <= 2
        assert state.levels[lid].exit_at(*priest.pos[1:]) is None

    # A save from before has neither the priests nor the note about them.
    for priest in _priests(state):
        state.entities.remove(priest.id)
    data = serialize_state(state)
    for level in data["levels"].values():
        level.pop("priests", None)
    again = deserialize_state(data)
    GameEngine(again, RULES, BufferScreen(80, 25))
    assert len(_priests(again)) == len(altars)

    # Who dies is not replaced, also after another save.
    again.entities.remove(_priests(again)[0].id)
    again = deserialize_state(serialize_state(again))
    for level in again.levels.values():
        ensure_priests(again, level, RDEF)
    assert len(_priests(again)) == len(altars) - 1


def test_a_priest_sells_scrolls_potions_and_books_only() -> None:
    state, priest = _world()
    trade.restock(state, priest, 3, RDEF)
    goods = [state.entities.require(i) for i in priest.inventory]
    kinds = {
        next((t["category"] for t in RDEF["item_templates"] if t["id"] == i.template_id), "book")
        for i in goods
    }
    assert {"scroll", "potion"} <= kinds <= {"scroll", "potion", "book"}
    assert any("Auris" in str((i.name, i.state)) for i in goods)


def test_each_kind_of_person_gives_their_own_work() -> None:
    state, priest = _world()
    trader = next(m for _, m, _ in quests._merchants(state))
    people = {
        roles.PRIEST: priest,
        roles.TRADER: trader,
        roles.NOBLE: _person(state, "Zed the Captain"),
        roles.COMMON: _person(state, "Zed the Cook"),
    }
    for role, npc in people.items():
        assert roles.role_of(npc, RDEF) == role
        for _ in range(5):
            quest = quests.offer(state, npc, RDEF)
            assert quest is not None and quest["kind"] in roles.WORK[role]
            state.quests.clear()


@pytest.mark.parametrize("how", ["desecrate", "consecrate"])
def test_a_priest_wants_the_altar_of_an_enemy_gone(how: str) -> None:
    state, priest = _world()
    quest = quests.offer(state, priest, RDEF, kind="desecrate")
    assert quest is not None and (quest["god_id"], quest["rival_id"]) == ("sun", "war")
    spot = (quest["altar_level"], *quest["altar_pos"])
    if how == "desecrate":
        desecrate_altar(state, "war", altar_pos=spot)
        favor = state.piety.get("sun", 0)
        quests.on_altar_desecrated(state, spot, RULES)
    else:
        convert_altar(state, "sun", previous_god_id="war", altar_pos=spot)
        favor = state.piety.get("sun", 0)
        quests.on_altar_consecrated(state, "sun", spot, RULES)
    assert quest["status"] == "done"
    assert state.piety["sun"] == favor + quests.DESECRATE_FAVOR


@pytest.mark.parametrize("way", ["talk", "sale"])
def test_a_merchant_pays_more_than_usual_for_what_they_asked_for(way: str) -> None:
    state, _ = _world()
    trader = next(m for _, m, _ in quests._merchants(state))
    quest = quests.offer(state, trader, RDEF)
    assert quest is not None and quest["kind"] == "supply"
    buyer = state.entities.require(quest["to_id"])
    _give(state, quest)
    _beside(state, buyer)
    before = state.player().stats.get("gold", 0)
    if way == "talk":
        assert quests.deliver(state, buyer.id, RULES) is quest
    else:
        trade.sell(state, buyer, state.player().inventory[-1], RULES)
    assert quest["status"] == "done"
    assert state.player().stats["gold"] - before == quest["pays"]


def test_only_merchants_gossip_about_goods_and_never_about_their_own() -> None:
    state, _ = _world()
    trader = next(m for _, m, _ in quests._merchants(state))
    cook = _person(state, "Zed the Cook")
    heard: dict[int, set[bool]] = {trader.id: set(), cook.id: set()}
    for npc in (trader, cook):
        for _ in range(12):
            quest = rumors.hear(state, npc.name, npc.id, RDEF)
            if quest is None:
                break
            heard[npc.id].add(quest["trades"])
            holder = state.entities.require(quest["item_id"]).state.get("holder")
            assert holder != trader.id
            quest["status"] = "done"
    assert heard == {trader.id: {True, False}, cook.id: {False}}


def test_a_priest_refuses_to_talk_about_enemies_but_tells_of_their_own_god() -> None:
    state, priest = _world()
    state.offline_mode = True
    state.piety = {"war": 40, "sun": 12}
    assert [g["id"] for g in shunned_gods(state, priest)] == ["war"]
    assert "I will not speak" in _say(state, priest, "Tell me about Brakk")
    assert "Cyra is the god of storm" in _say(state, priest, "Tell me about Cyra")
    assert "I serve Auris, the god of" in _say(state, priest, "Which god do you serve?")
    assert "Brakk" not in " ".join(requests.gods_of_hero(state, priest))
    assert "Brakk" in " ".join(requests.gods_of_hero(state))
    cook = _person(state, "Zed the Cook")
    assert "Brakk is the god of war" in _say(state, cook, "Tell me about Brakk")


def test_opposed_gods_are_the_named_rivals_or_those_of_opposite_alignment() -> None:
    assert opposed_gods(GODS, "sun") == ["war"] and opposed_gods(GODS, "sea") == []
    assert opposed_gods([{**GODS[0], "rivals": ["sea"]}, *GODS[1:]], "sun") == ["sea"]


def test_a_world_without_gods_has_priests_who_still_talk_and_give_work() -> None:
    state, _ = _in_town()
    state.pantheon = []
    quests.explore_around(state, RDEF)
    priest = _priests(state)[0]
    assert god_of(state, priest) is None
    assert _say(state, priest, "Which god do you serve?")
    quest = quests.offer(state, priest, RDEF)
    assert quest is None or quest["kind"] == "rescue"


def test_a_delivery_is_offered_while_a_rumor_is_open() -> None:
    state, _ = _world()
    cook = _person(state, "Zed the Cook")
    assert rumors.hear(state, cook.name, cook.id, RDEF) is not None
    assert quests.offer(state, cook, RDEF, kind="deliver") is not None


def test_wrong_merchant_numbers_from_old_copies_of_a_universe_are_repaired() -> None:
    state = new_game(RULES, seed=5, offline_mode=True)
    level = state.current_level()
    doors = [ex for ex in level.exits if "merchant" in ex]
    right = [ex["merchant"] for ex in doors]
    assert len(right) > 1
    for ex in doors:
        ex["merchant"] += 100_000
    GameEngine(state, RULES, BufferScreen(80, 25))
    assert [ex["merchant"] for ex in doors] == right

    # A dead one has no successor.
    state.entities.remove(right[0])
    trade.ensure_merchants(state, level, RDEF)
    assert [ex["merchant"] for ex in doors] == right
