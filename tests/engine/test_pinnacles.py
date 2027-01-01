"""Tests for the wild bonus that a skill gives at its pinnacle."""

from __future__ import annotations

from udom.engine.entities import Entity
from udom.engine.game import GameEngine, new_game
from udom.engine.needs import levels, tick_needs
from udom.engine.pinnacles import (
    BOONS,
    PINNACLE_KEY,
    draw_boons,
    settle_pinnacles,
    shuffle_pinnacles,
    sync_pinnacles,
    world_boons,
)
from udom.engine.save import deserialize_state, serialize_state
from udom.engine.skills import SKILLS, player_skill_rows, rank_tag, skill_ranks, spend_skill_point
from udom.rules.api import Ctx, Rng
from udom.rules.client import InProcessRules, snapshot_entity
from udom.ui.screen import BufferScreen
from udom.ui.views.altar import run_altar_menu
from udom.ui.views.levelup import render_character_sheet, render_levelup_skill_step

IDS = [s.id for s in SKILLS]


def _hero(boon: str = "", amount: int = 0, skill: str = "melee"):
    rules = InProcessRules()
    state = new_game(rules, seed=7)
    settle_pinnacles(state)
    if boon:
        state.world_concept[PINNACLE_KEY][skill] = {"key": boon, "amount": amount}
    state.player().state["skills"] = {skill: 10}
    state.player().state["pending_skill_pts"] = 2
    return rules, state


def test_every_skill_gets_a_bonus_that_suits_it_and_none_comes_twice() -> None:
    for seed in range(300):
        drawn = draw_boons(seed, IDS)
        assert set(drawn) == set(IDS)
        assert len({b["key"] for b in drawn.values()}) == len(IDS)
        for skill, boon in drawn.items():
            about = BOONS[boon["key"]]
            assert skill in about.kin
            assert about.low <= boon["amount"] <= about.high


def test_heroes_of_one_world_find_the_same_bonuses() -> None:
    one, two = (new_game(InProcessRules(), seed=n) for n in (1, 2))
    for state in (one, two):
        state.world_name = "Rustmere"
        state.world_concept.pop(PINNACLE_KEY, None)
        settle_pinnacles(state)
    assert world_boons(one.world_concept) == world_boons(two.world_concept)
    before = world_boons(one.world_concept)
    settle_pinnacles(one)
    assert world_boons(one.world_concept) == before


def test_worlds_with_odd_bonuses_get_new_ones_that_suit() -> None:
    _, state = _hero("dmg", 8, "first_aid")
    player = state.player()
    player.state["skills"] = {"first_aid": 11}
    sync_pinnacles(state)
    assert player.state[PINNACLE_KEY]["first_aid"]["key"] == "dmg"
    settle_pinnacles(state)
    boons = world_boons(state.world_concept)
    assert all(skill in BOONS[b["key"]].kin for skill, b in boons.items())
    assert player.state[PINNACLE_KEY] == {"first_aid": boons["first_aid"]}
    settle_pinnacles(state)
    assert world_boons(state.world_concept) == boons


def test_one_point_after_mastery_reaches_the_pinnacle_once() -> None:
    rules, state = _hero("hp_max", 80, "endurance")
    rdef, player = rules.define(), state.player()
    top, now = player.stats["hp_max"], player.stats["hp"]
    ok, msg = spend_skill_point(state, "endurance", rdef)
    assert ok and "PINNACLE of Toughness" in msg and "+80" in msg
    assert player.stats["hp_max"] == top + 80 and player.stats["hp"] == now + 80
    assert skill_ranks(player.state)["endurance"] == 11
    assert not spend_skill_point(state, "endurance", rdef)[0]
    assert player.state["pending_skill_pts"] == 1

    state = deserialize_state(serialize_state(state))
    settle_pinnacles(state)
    assert state.player().stats["hp_max"] == top + 80


def test_bonuses_reach_the_rules_and_the_engine() -> None:
    def numbers(boon: str, amount: int, rank: int):
        rules, state = _hero(boon, amount)
        state.player().state["skills"]["melee"] = rank
        sync_pinnacles(state)
        return rules, state, rules.derive(snapshot_entity(state.player(), state.entities))

    for boon, field in (
        ("armor", "armor"), ("defense", "defense"), ("to_hit", "to_hit"), ("dmg", "dmg_min"),
        ("spell_power", "spell_power"), ("speed", "speed"),
    ):  # fmt: skip
        base = numbers("insight", 40, 11)[2][field]
        assert numbers(boon, 10, 11)[2][field] >= base + 10, boon
    base = numbers("insight", 40, 11)[2]["crit_threshold"]
    assert numbers("crit", 4, 11)[2]["crit_threshold"] == base - 4

    def hungry(boon: str) -> float:
        rules, state, _ = numbers(boon, 60, 11)
        for _ in range(20):
            state.turn += 1
            tick_needs(state, rules)
        return 100 - levels(state.player())["food"]

    assert hungry("thrift") < hungry("insight")

    rules, state, _ = numbers("regen", 3, 11)
    state.player().stats["hp"] = 1.0
    snap = snapshot_entity(state.player(), state.entities)
    ops = rules.on_turn(Ctx(rng=Rng(1), turn=1, actor=snap))
    assert [op["amount"] for op in ops if op["op"] == "heal"] == [3]

    def asked(boon: str) -> int:
        rules, state, _ = numbers(boon, 40, 11)
        snap = snapshot_entity(state.player(), state.entities)
        return rules.price(Ctx(rng=Rng(1), turn=1, actor=snap, item={"stats": {"value": 100}}))

    assert asked("price_pct") <= asked("insight") - 30


def test_shuffling_takes_the_old_bonus_back() -> None:
    rules, state = _hero("str", 12)
    plain = dict(state.player().stats)
    spend_skill_point(state, "melee", rules.define())
    assert state.player().stats["str"] == plain["str"] + 12
    old = world_boons(state.world_concept)
    shuffle_pinnacles(state, rules.define())
    assert world_boons(state.world_concept) != old
    assert state.player().state[PINNACLE_KEY]["melee"] == world_boons(state.world_concept)["melee"]
    assert any("PINNACLE of Melee is now" in m.text for m in state.messages)
    state.player().state["skills"]["melee"] = 10
    sync_pinnacles(state)
    for stat in ("str", "dex", "con", "int", "wil", "cha", "hp_max", "pp_max"):
        assert state.player().stats[stat] == plain[stat]


def test_altar_takes_only_a_unique_item_for_new_bonuses() -> None:
    rules, state = _hero()
    player = state.player()
    lid, x, y = player.pos
    level = state.current_level()
    state.pantheon = [{"id": "korr", "name": "Korr the Pale Hound", "domain": "war"}]
    level.terrain[level.index(x, y)] = "altar"
    screen = BufferScreen(106, 30, keys=["r", "ESC", "ESC"])
    assert run_altar_menu(screen, state, rules.define(), state.pantheon[0]) == ("cancel", None)

    crown = state.entities.add(
        Entity(id=90001, kind="item", name="Crown of Ash", glyph="^", color="yellow",
               stats={"value": 400.0}, state={"unique": True})
    )  # fmt: skip
    player.inventory.append(crown.id)
    old = world_boons(state.world_concept)
    screen = BufferScreen(106, 30, keys=["r", "ENTER"])
    GameEngine(state, rules, screen)._run_pray()
    assert world_boons(state.world_concept) != old
    assert all(state.entities.get(i).name != "Crown of Ash" for i in player.inventory)


def test_pinnacle_is_listed_on_both_screens() -> None:
    rules, state = _hero("speed", 45, "athletics")
    spend_skill_point(state, "athletics", rules.define())
    row = player_skill_rows(state.player(), rules.define(), state.world_concept)[0]
    assert rank_tag({**row, "gear_bonus": 3}) == "[PINNACLE+3]"
    for w, h in ((80, 25), (106, 30), (149, 39)):
        screen = BufferScreen(w, h)
        render_levelup_skill_step(screen, state, rules.define())
        assert "[PINNACLE]" in screen.render_text()
        assert "+45 Speed" in screen.render_text()
        sheet = BufferScreen(w, h)
        render_character_sheet(sheet, state, rules)
        assert "[PINNACLE]" in sheet.render_text()


def test_the_longest_bonus_is_shown_to_its_last_word() -> None:
    for spent in (False, True):
        rules, state = _hero("scars", 30, "endurance")
        if spent:
            spend_skill_point(state, "endurance", rules.define())
        for w, h in ((80, 24), (80, 25), (106, 30), (149, 39)):
            screen = BufferScreen(w, h)
            if spent:
                render_character_sheet(screen, state, rules)
            else:
                render_levelup_skill_step(screen, state, rules.define())
            assert "enemy)" in screen.render_text(), (spent, w, h)
