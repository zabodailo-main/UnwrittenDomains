"""Tests for luck: tricks that turn bad rolls around, lucky creatures and what they carry."""

from __future__ import annotations

from udom.ai.provider import AIResponse
from udom.engine.game import GameEngine, new_game
from udom.engine.loot import drop_loot
from udom.engine.luck import (
    LUCK_ITEMS,
    LUCKY_BONUS,
    LUCKY_PCT,
    STOCK_TRICKS,
    TRICKS_KEY,
    bend_roll,
    clean_tricks,
    luck_of,
    scatter_luck,
    settle_luck,
)
from udom.engine.rng import Rng
from udom.engine.save import deserialize_state, serialize_state
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.tricks import FIRST_TURNS, PAUSE_TURNS, TrickMaker
from udom.rules.api import Ctx, Snapshot
from udom.rules.client import InProcessRules
from udom.sound.ai import SoundAI
from udom.ui.screen import BufferScreen

TRICK = {"name": "Foggy Die", "text": "Fog hides the die of {name}.", "effect": "best",
         "rolls": ["attack", "dodge"]}  # fmt: skip


def _bend(seed: int, luck: float, value: int, **more):
    return bend_roll(Rng(seed), luck, STOCK_TRICKS, "attack", value, 1, 20, "Bilbo", **more)


def test_tricks_only_turn_failures_into_successes() -> None:
    bent = [_bend(s, 50, 3, wins=lambda r: r >= 12) for s in range(400)]
    helped = [b for b in bent if b.text]
    assert 100 < len(helped) < 200
    assert all(12 <= b.value <= 20 and b.note for b in helped)
    assert all(b.value == 3 for b in bent if not b.text)
    assert not any(_bend(s, 50, 15, wins=lambda r: r >= 12).text for s in range(400))
    low = [_bend(s, 50, 18, wins=lambda r: r <= 5, low_is_good=True) for s in range(400)]
    assert any(b.text for b in low) and all(b.value <= 5 for b in low if b.text)


def test_more_luck_means_more_tricks_and_none_means_none() -> None:
    def count(luck: float) -> int:
        return sum(bool(_bend(s, luck, 3, wins=lambda r: r >= 12).text) for s in range(1000))

    assert count(0) == 0 < count(10) < count(25) < count(45)


def test_tricks_leave_the_other_dice_alone() -> None:
    one, two = Rng(5), Rng(5)
    for _ in range(50):
        bend_roll(one, 50, STOCK_TRICKS, "attack", 1, 1, 20, "Bilbo")
    assert one.randint(1, 10**6) == two.randint(1, 10**6)


def test_luck_helps_to_hit_and_to_dodge() -> None:
    rules = InProcessRules()
    hero = rules.create_character("human", "fighter", Rng(3))
    orc = next(t for t in rules.define()["monster_templates"] if t["id"] == "orc_raider")

    def hits(luck: float, attacking: bool) -> int:
        stats = {**hero["stats"], "luck": luck}
        me = Snapshot(id=1, kind="actor", name="Bilbo", tags=("player",), stats=stats,
                      state=hero["state"])  # fmt: skip
        foe = Snapshot(id=2, kind="actor", name="Orc", tags=("hostile",), stats=orc["stats"])
        actor, target = (me, foe) if attacking else (foe, me)
        blows = (rules.melee(Ctx(rng=Rng(s), turn=s, actor=actor, target=target))
                 for s in range(400))  # fmt: skip
        return sum(any(op["op"] == "damage" for op in ops) for ops in blows)

    assert hits(50, True) > hits(0, True)
    assert hits(50, False) < hits(0, False)


def test_an_older_hero_gets_luck_and_the_tonic_and_scroll_add_to_it() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=7)
    del state.player().stats["luck"]
    state = deserialize_state(serialize_state(state))
    settle_luck(state)
    hero = state.player()
    assert luck_of(hero, state) == 10

    engine = GameEngine(state, rules, BufferScreen(106, 30))
    for key, luck in (("luck_potion", 11), ("luck_scroll", 11 + LUCKY_BONUS)):
        item = spawn_entity_from_template(state.entities, "item", LUCK_ITEMS[key], *hero.pos)
        item.pos = None
        hero.inventory.append(item.id)
        engine._act_on_item("use", item.id)
        assert luck_of(hero, state) == luck
        assert item.id not in hero.inventory


def test_lucky_creatures_are_rare_and_drop_their_luck() -> None:
    rules = InProcessRules()
    state, rdef = new_game(rules, seed=7), rules.define()
    orc = next(t for t in rdef["monster_templates"] if t["id"] == "orc_raider")
    lid, x, y = state.player().pos
    crowd = [
        spawn_entity_from_template(state.entities, "actor", orc, lid, x, y) for _ in range(600)
    ]
    crowd[0].name = "Gruk the Named"
    scatter_luck(state, crowd, rdef)
    lucky = [a for a in crowd if "lucky" in a.tags]
    assert abs(len(lucky) / 6 - LUCKY_PCT) < 4
    assert crowd[0] not in lucky
    scatter_luck(state, crowd, rdef)
    assert lucky == [a for a in crowd if "lucky" in a.tags]
    found = set()
    for actor in lucky:
        assert actor.name == f"Lucky {orc['name']}" and actor.stats["luck"] >= 20
        names = {e.name for e in drop_loot(state, actor, rdef)}
        found |= names & {t["name"] for t in LUCK_ITEMS.values()}
    assert len(found) == 2
    assert not {t["id"] for t in rdef["item_templates"]} & set(LUCK_ITEMS)


def test_bad_tricks_of_the_ai_are_left_out() -> None:
    bad = [
        {**TRICK, "effect": "win_game"}, {**TRICK, "rolls": ["gold"]}, {**TRICK, "text": "x"},
        {**TRICK, "text": "The die of {hero} falls."}, {**TRICK, "name": "Loaded Die"}, "no", TRICK,
        TRICK,
    ]  # fmt: skip
    assert clean_tricks(bad) == [TRICK]
    assert clean_tricks("no") == [] == clean_tricks([TRICK], ["foggy die"])


class _Provider:
    def __init__(self) -> None:
        self.asked: list[str] = []
        self.tricks: list = [TRICK, {**TRICK, "name": "Broken", "effect": "none"}]

    async def generate(self, req):
        self.asked.append(req.prompt)
        return AIResponse(data={"tricks": self.tricks}, raw="", model="fake", latency_s=0.0)


def test_the_ai_adds_tricks_to_the_world_while_the_hero_plays() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=7)
    state.offline_mode = False
    provider = _Provider()
    maker = TrickMaker(SoundAI(provider, None, "flavor"))
    assert not maker.ensure_started(state)
    state.turn += FIRST_TURNS
    assert maker.ensure_started(state)
    maker.ai.thread.join()
    assert maker.collect(state) == 1
    assert state.world_concept[TRICKS_KEY] == [TRICK]
    assert "stored as: Foggy Die" in state.messages[-1].text
    assert not maker.ensure_started(state)

    state = deserialize_state(serialize_state(state))
    state.turn += PAUSE_TURNS
    assert maker.ensure_started(state)
    maker.ai.thread.join()
    assert "Foggy Die" in provider.asked[-1]
    assert maker.collect(state) == 0

    GameEngine(state, rules, BufferScreen(106, 30))
    assert TRICK in rules.define()[TRICKS_KEY]
