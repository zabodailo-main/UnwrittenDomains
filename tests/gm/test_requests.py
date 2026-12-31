"""What the hero asks for in a conversation happens: trade, directions, facts about the gods."""

from __future__ import annotations

from typing import Any

import pytest
from tests.gm.test_quest_walk import _engine, _no_enemies
from tests.gm.test_quests import _in_town

from udom.ai.provider import AIRequest, AIResponse
from udom.engine.entities import Entity
from udom.engine.game import GameState
from udom.engine.save import deserialize_state, serialize_state
from udom.gm import directions, quests, requests
from udom.gm.dialogue import DialogueResponse, run_dialogue_turn
from udom.rules.client import InProcessRules

RULES = InProcessRules()
GODS = [
    {"id": "sun", "name": "Auris", "domain": "healing light"},
    {"id": "war", "name": "Brakk", "domain": "war"},
    {"id": "sea", "name": "Cyra", "domain": "storm"},
]


class _Speaker:
    def __init__(self, **data: Any) -> None:
        self.data = {"reply": "As you wish.", "topics": [], **data}
        self.prompts: list[str] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.prompts.append(req.prompt)
        return AIResponse(data=self.data, raw="", model="m", latency_s=0.0)


def _say(state: GameState, npc: Entity, text: str, ai: Any = None) -> DialogueResponse:
    state.offline_mode = ai is None
    return run_dialogue_turn(state, f"e:{npc.id}", npc.name, text, RULES, provider=ai)


def _merchant(state: GameState, npc: Entity) -> Entity:
    npc.tags = {*npc.tags, "merchant"}
    return npc


@pytest.mark.parametrize(
    ("text", "trades"),
    [
        ("What do you sell?", True),
        ("Show me your wares", True),
        ("I'd like to buy something", True),
        ("Let's trade.", True),
        ("I don't want to buy anything", False),
        ("What did you sell to the thief?", False),
        ("How is business?", False),
    ],
)
def test_a_wish_to_trade_opens_the_trade_without_ai(text: str, trades: bool) -> None:
    state, npc = _in_town()
    ai = _Speaker()
    said = _say(state, _merchant(state, npc), text, ai)
    assert (said.action == "trade") is trades
    assert bool(ai.prompts) is not trades


def test_the_trade_starts_with_what_the_hero_wants() -> None:
    selling = ["I want to sell my sword", "Do you buy old boots?", "Sell"]
    buying = ["What do you sell?", "I'd like to buy bread", "Show me your wares"]
    assert all(map(requests.asks_to_sell, selling))
    assert not any(map(requests.asks_to_sell, buying))


def test_who_sells_nothing_names_a_trader_instead() -> None:
    state, npc = _in_town()
    npc.tags = npc.tags - {"merchant"}
    said = _say(state, npc, "What do you sell?")
    assert said.action == "" and "nothing to sell" in said.reply


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Where is the nearest altar?", "altar"),
        ("I could use a place to pray, somewhere close", "altar"),
        ("Where can I find a trader?", "trader"),
        ("I am so thirsty", "water"),
        ("Take me to the next dungeon", "dungeon"),
        ("What is the way out?", "up"),
        ("Where are you from?", None),
        ("The altar was cold this morning.", None),
        ("How are you?", None),
    ],
)
def test_a_question_for_the_way_is_understood(text: str, kind: str | None) -> None:
    state, npc = _in_town()
    asked = directions.asked_for(state, text, RULES.define(), but=npc.id)
    assert (asked[1] if asked else None) == kind


def test_a_place_is_one_quest_without_reward_that_ends_on_arrival() -> None:
    state, npc = _in_town()
    errand = quests.offer(state, npc, RULES.define(), kind="deliver")
    assert errand is not None
    quests.choose(state, errand)
    said = _say(state, npc, "Where is the nearest dungeon?")
    place = quests.current_quest(state)
    assert place is not None and place["kind"] == "place"
    assert place["name"] in said.reply and any("Quest: go to" in n for n in said.notes)
    _say(state, npc, "Where is the nearest dungeon?")
    assert len(quests.open_quests(state)) == 2

    state = deserialize_state(serialize_state(state))
    xp = state.player().stats.get("xp", 0)
    hero = state.player()
    state.current_level_id = place["spot"][0]
    hero.pos = (place["spot"][0], place["spot"][1], place["spot"][2])
    quests.settle(state, RULES)
    assert [q["status"] for q in state.quests] == ["open", "reached"]
    assert state.player().stats.get("xp", 0) == xp
    current = quests.current_quest(state)
    assert current is not None and current["id"] == errand["id"]


def test_g_walks_to_the_place() -> None:
    state, npc = _in_town()
    _say(state, npc, "Where is the nearest dungeon?")
    quest = state.quests[0]
    engine = _engine(state)
    for _ in range(25):
        state.player().stats.update(hp=999.0, hp_max=999.0)
        _no_enemies(state)
        state.player().state["needs"] = {"food": 100.0, "water": 100.0, "sleep": 100.0}
        engine.handle_player_key("g")
        if quest["status"] == "reached":
            break
    assert quest["status"] == "reached"
    assert f"You have reached {quest['name']}." in [m.text for m in state.messages]


def test_the_gods_answer_names_the_best_one_its_gifts_and_an_angry_one() -> None:
    state, npc = _in_town()
    state.pantheon = GODS
    assert "No god watches over you yet" in _say(state, npc, "Who is watching me?").reply

    state.piety = {"sun": 25, "war": 60, "sea": -40}
    said = " ".join(requests.gods_of_hero(state))
    assert said.startswith("Brakk watches over you, your strongest ally")
    assert "gives you: +" in said and "Auris (+25)" in said
    assert "Beware, Cyra is angry" in said
    state.patron_god_id = "war"
    assert "your patron" in requests.gods_of_hero(state)[0]


def test_the_ai_catches_wishes_in_other_words_and_gets_the_facts() -> None:
    state, npc = _in_town()
    state.pantheon, state.piety = GODS, {"sun": 30}
    ai = _Speaker(wish="directions", destination="dungeon")
    said = _say(state, npc, "Wo ist die nächste Höhle?", ai)
    assert "Places nearby: " in ai.prompts[0]
    assert "Auris watches over you" in ai.prompts[0]
    assert [q["kind"] for q in state.quests] == ["place"] and said.notes

    # An invented place is no quest.
    _say(state, npc, "Und das Schloss?", _Speaker(wish="directions", destination="Moon Castle"))
    assert len(state.quests) == 1
    trade = _Speaker(wish="trade")
    assert _say(state, _merchant(state, npc), "Zeig her!", trade).action == "trade"


def test_d_pressed_twice_gives_up_the_selected_quest() -> None:
    state, npc = _in_town()
    _say(state, npc, "Where is the nearest dungeon?")
    _engine(state, RULES, "d", "ESC", "ESC").handle_player_key("J")
    assert len(quests.open_quests(state)) == 1
    _engine(state, RULES, "d", "d", "ESC", "ESC").handle_player_key("J")
    assert quests.open_quests(state) == []
