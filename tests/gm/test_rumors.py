"""Rumors: true gossip about a unique item and who has it, followed as a side quest."""

from __future__ import annotations

from typing import Any

import pytest

from udom.ai.provider import AIRequest, AIResponse
from udom.engine.actions import descend_or_enter
from udom.engine.bosses import boss_of, drop_unique
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.level import provide_location_level
from udom.engine.save import deserialize_state, serialize_state
from udom.engine.trade import buy, buy_price
from udom.gm import quests, rumors
from udom.gm.dialogue import run_dialogue_turn
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
RDEF = RULES.define()


def _hear(state: GameState, trades: bool | None = None) -> dict[str, Any]:
    """Ask strangers until one knows a rumor of the wanted kind."""
    tags = {"npc", "merchant"} if trades else {"npc"}
    for _ in range(40):
        teller = state.entities.create("actor", "Orin", "@", "white", tags=tags)
        quest = rumors.hear(state, "Orin", teller.id, RDEF)
        assert quest is not None
        if trades is None or quest["trades"] == trades:
            return quest
    raise AssertionError("no such rumor")


def _go(state: GameState, level_id: str, x: int, y: int) -> None:
    state.player().pos = (level_id, x, y)
    state.current_level_id = level_id


def _to_the_bottom(state: GameState, quest: dict[str, Any]) -> None:
    _go(state, quest["dungeon_map"], *quest["dungeon_pos"])
    for _ in range(12):
        assert descend_or_enter(
            state, state.player_id, RULES, level_provider=provide_location_level
        ).transitioned
        down = [e for e in state.current_level().exits if e.get("kind") == "down"]
        if not down:
            return
        _go(state, state.current_level_id, *down[0]["pos"])
    raise AssertionError("no last floor")


def test_the_boss_of_a_rumor_is_there_with_its_item() -> None:
    state = new_game(RULES, seed=5, offline_mode=True)
    quest = _hear(state, trades=False)
    for fact in ("item", "holder", "place"):
        assert quest[fact] in quest["story"]
    state = deserialize_state(serialize_state(state))
    quest = next(q for q in state.quests if q["id"] == quest["id"])
    quests.choose(state, quest)
    assert quests._goal_tile(state, quest) == (quest["dungeon_map"], *quest["dungeon_pos"])

    _to_the_bottom(state, quest)
    boss = boss_of(state, state.current_level_id)
    assert boss is not None and boss.name == quest["holder"]
    assert quests._goal_tile(state, quest) == boss.pos

    item = drop_unique(state, boss, RDEF)
    state.entities.remove(boss.id)
    assert item is not None and item.id == quest["item_id"] and item.name == quest["item"]
    assert "lies on the ground" in quests.next_step(state, quest)
    assert quest in quests.open_quests(state)

    item.pos = None
    state.player().inventory.append(item.id)
    xp = state.player().stats["xp"]
    GameEngine(state, RULES, BufferScreen(), settings={})._spend_turn(100)
    assert quest["status"] == "done" and state.player().stats["xp"] != xp


def test_buying_the_item_settles_a_rumor_about_a_trader() -> None:
    state = new_game(RULES, seed=5, offline_mode=True)
    quest = _hear(state, trades=True)
    item = state.entities.get(quest["item_id"])
    assert item is not None
    trader = state.entities.get(item.state["holder"])
    assert trader is not None and trader.name == quest["holder"]
    assert quests._goal_tile(state, quest) == trader.pos
    state.player().stats["gold"] = float(buy_price(state, item, RULES))
    buy(state, trader, item.id, RULES)
    assert quest["status"] == "done"


def test_all_quests_share_one_list_and_the_oldest_goes_but_not_the_followed_one() -> None:
    state = new_game(RULES, seed=5, offline_mode=True)
    first = _hear(state)
    quests.choose(state, first)
    giver = state.entities.create(
        "actor", "Zed", "@", "white", pos=state.player().pos, tags={"npc"}, faction="peaceful"
    )
    errand = quests.offer(state, giver, RDEF, kind="hunt")
    assert errand is not None and quests.current_quest(state) is first
    for teller in range(quests.MAX_OPEN - 2):
        assert rumors.hear(state, "Orin", 910_000 + teller, RDEF) is not None
    assert errand["status"] == "open"  # The list is just full.
    last = rumors.hear(state, "Orin", 920_000, RDEF)
    assert last is not None and errand["status"] == "faded"
    mine = quests.open_quests(state)
    assert len(mine) == quests.MAX_OPEN and mine[0] is first and mine[-1] is last
    assert rumors.hear(state, "Orin", 920_000, RDEF) is last
    # A full list is no reason to refuse work.
    assert quests.offer(state, giver, RDEF, kind="hunt") in quests.open_quests(state)
    assert len(quests.open_quests(state)) == quests.MAX_OPEN

    # Without a choice the map follows the newest quest of any kind.
    first.pop("chosen")
    newer = rumors.hear(state, "Orin", 930_000, RDEF)
    assert quests.current_quest(state) is newer


class _Gossip:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompt = ""

    async def generate(self, req: AIRequest) -> AIResponse:
        self.prompt = req.prompt
        assert "Tell this true rumor" in req.prompt
        return AIResponse(
            data={"reply": self.reply, "topics": []}, raw="", model="x", latency_s=0.0
        )


@pytest.mark.parametrize("right", [True, False])
def test_the_ai_words_the_gossip_but_cannot_change_the_names(right: bool) -> None:
    # The teller is a freed prisoner, who has left the map already.
    state = new_game(RULES, seed=5, offline_mode=False)
    quest = rumors.hear(state, "Nibani", 900_000, RDEF)
    assert quest is not None
    told = quest["story"]
    owner, thing = quest["item"].split("'s ", 1)
    holder = quest["holder"].split(" the ", 1)[0]
    text = f"Poor {owner}! Now {holder} of {quest['place']} has that {thing}. Sigh."
    ai = _Gossip(text if right else "Clara stole the Seaborne Helmet!")
    said = run_dialogue_turn(
        state, "e:900000", "Nibani", "Heard any rumors?", RULES, provider=ai, model="ollama:x"
    )
    assert said.used_ai and said.reply == quest["story"] == (text if right else told)
    assert len(ai.prompt) < 4000  # A local model must be able to read it in time.
