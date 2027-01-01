"""Tests for the autopilot that walks the hero on request in the GM chat."""

from __future__ import annotations

import contextlib
from itertools import pairwise
from typing import Any

import pytest

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, new_game, update_fov
from udom.engine.items import is_ammo_item, other_set
from udom.engine.loot import drop_gold
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.autopilot import (
    Order,
    in_sight,
    order_context,
    order_from_ai,
    parse_order,
    parse_order_from_ai,
    spree_order,
)
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
RDEF = RULES.define()


class _LiveScreen(BufferScreen):
    """A screen that animates, and reports a key press after some frames."""

    supports_animation = True

    def __init__(self, press_after: int = 10_000, keys: list[str] | None = None) -> None:
        super().__init__(100, 30, keys=keys)
        self.press_after = press_after
        self.delays: list[int] = []

    def poll_key(self, timeout_ms: int = 0) -> str | None:
        self.delays.append(timeout_ms)
        return "x" if len(self.delays) > self.press_after else None


class _Provider:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.requests: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.requests.append(req)
        return AIResponse(data=self.data, raw="{}", model="m", latency_s=0.1, usage={})


def _engine(rows: list[str], screen: BufferScreen | None = None, **kwargs: Any) -> GameEngine:
    """Build a game on a small map: ``@`` hero, ``#`` wall, ``~`` lava, ``+`` closed door."""
    state = new_game(RULES, seed=3, offline_mode="ai_provider" not in kwargs)
    level = state.current_level()
    player = state.player()
    for ent in list(state.entities.on_level(level.id)):
        if ent.id != player.id:
            state.entities.remove(ent.id)
    names = {"#": "wall", "~": "lava", "+": "door_closed", ">": "stairs_down"}
    level.terrain = ["wall"] * (level.width * level.height)
    level.memory.clear()
    level.visible.clear()
    for y, row in enumerate(rows, start=1):
        for x, ch in enumerate(row, start=1):
            level.set_tile(x, y, names.get(ch, "floor"))
            if ch == "@":
                player.pos = (level.id, x, y)
    player.stats["hp"] = player.stats["hp_max"] = 200
    engine = GameEngine(state, RULES, screen or BufferScreen(100, 30), settings={}, **kwargs)
    update_fov(engine.state, RDEF)
    return engine


def _add(engine: GameEngine, kind: str, template: str, x: int, y: int) -> Entity:
    """Place a template without letting the hero notice it yet."""
    tpl = next(
        t
        for t in RDEF["monster_templates" if kind == "actor" else "item_templates"]
        if t["id"] == template
    )
    state = engine.state
    return spawn_entity_from_template(state.entities, kind, tpl, state.current_level_id, x, y)


def _tile(engine: GameEngine) -> tuple[int, int]:
    pos = engine.state.player().pos
    return pos[1], pos[2]


def _say(engine: GameEngine, text: str) -> str:
    """Type ``text`` in the GM chat and return the last line."""
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    screen.push_keys(*text, "ENTER")
    with contextlib.suppress(EOFError):  # no more keys to read
        engine._run_gm_chat()
    return str(engine.state.gm_chat_history[-1]["text"])


ROOM = ["." * 11 for _ in range(4)] + [".....@....."] + ["." * 11 for _ in range(4)]


def test_plain_orders_are_understood_without_ai() -> None:
    engine = _engine(ROOM)
    state = engine.state
    near = _add(engine, "item", "battle_axe", 8, 6)
    axe = _add(engine, "item", "hand_axe", 3, 2)

    def parse(text: str) -> Order | None:
        return parse_order(state, RDEF, text)

    # The direction picks between two axes, although the other one is nearer.
    for text in ("lets pick that axe nord-west", "Pick the axe to the north west!", "grab nw axe"):
        order = parse(text)
        assert order is not None and (order.kind, order.entity_id) == ("pickup", axe.id), text
    nearest = parse("take the axe")
    assert nearest is not None and nearest.entity_id == near.id

    explore = parse("explore the dark areas")
    assert explore is not None and (explore.kind, explore.direction) == ("explore", "")
    explore = parse("please explore the unexplored rooms to the south")
    assert explore is not None and explore.direction == "s"
    east = parse("go east 3 steps")
    assert east is not None and east.pos == (9, 5)

    for text in (
        "what lies to the north?",
        "take a look at the axe",
        "explore my backstory",
        "go to the moon",
        "don't go north",
        "pick the sword",
    ):
        assert parse(text) is None, text


def test_item_is_fetched_turn_by_turn_in_a_few_seconds() -> None:
    screen = _LiveScreen()
    engine = _engine(ROOM, screen)
    axe = _add(engine, "item", "hand_axe", 1, 1)
    turn = engine.state.turn
    frames: list[tuple[int, int]] = []
    order = parse_order(engine.state, RDEF, "pick the axe")
    assert order is not None
    words = engine._run_autopilot(order, lambda _status: frames.append(_tile(engine)))

    assert words == "I picked up Hand Axe. What next?"
    assert axe.id in engine.state.player().inventory
    assert engine.state.turn == turn + 6  # five steps and the pickup
    assert frames[0] == (6, 5) and frames[-1] == (1, 1)
    assert all(max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 1 for a, b in pairwise(frames))
    assert 1500 <= sum(screen.delays) <= 4000


def test_any_key_stops_the_walk_and_continue_resumes_it() -> None:
    screen = _LiveScreen(press_after=2)
    engine = _engine(["@" + "." * 30], screen)
    order = parse_order(engine.state, RDEF, "go east 8")
    assert order is not None
    assert engine._run_autopilot(order, lambda _s: None) == "Stopped. What next?"
    assert _tile(engine) == (3, 1)

    screen.press_after = 10_000
    again = engine.autopilot.parse(engine.state, RDEF, "ok, keep going")
    assert again is not None
    engine._run_autopilot(again, lambda _s: None)
    assert _tile(engine) == (9, 1)


def test_exploring_stops_for_finds_then_reveals_everything_reachable() -> None:
    engine = _engine(["@" + "." * 30 + "+..."])
    _add(engine, "item", "hand_axe", 25, 1)
    assert "Hand Axe" in _say(engine, "explore the dark areas")
    assert _tile(engine)[0] < 25
    assert "picked up Hand Axe" in _say(engine, "pick it up")
    # After the detour "continue" means exploring again; the door gets opened on the way.
    assert "no more dark places" in _say(engine, "continue")
    level = engine.state.current_level()
    assert level.tile_at(32, 1) == "door_open"
    assert level.is_remembered(35, 1)


def test_new_enemy_stops_the_walk_and_is_never_attacked() -> None:
    engine = _engine(["@" + "." * 30])
    foe = _add(engine, "actor", "cave_rat", 25, 1)
    foe.ai = None
    words = _say(engine, "explore")
    assert words.startswith("Danger! Cave Rat,") and "to the east" in words
    assert _tile(engine)[0] < 24

    # Going on is the player's decision, but reaching the enemy stops it again.
    hp = foe.stats["hp"]
    for _ in range(6):
        words = _say(engine, "continue")
    assert "Cave Rat blocks our way" in words
    assert foe.stats["hp"] == hp


def test_lost_life_stops_the_walk() -> None:
    engine = _engine(["@" + "." * 30])
    order = parse_order(engine.state, RDEF, "go east")
    assert order is not None

    def hurt(_status: str) -> None:
        if _tile(engine)[0] == 3:
            engine.state.player().stats["hp"] = 150

    assert "We are hurt (150/200)" in engine._run_autopilot(order, hurt)
    assert _tile(engine)[0] == 4


def test_hazards_are_walked_around_or_refused() -> None:
    engine = _engine([".......", "@..~..>", "...~..."])
    assert _say(engine, "go to the stairs") == "Here we are. What next? [6 turns]"
    assert _tile(engine) == (7, 2)
    assert engine.state.player().stats["hp"] == 200

    walled = _engine(["...~...", "@..~..>", "...~..."])
    assert "no safe way" in _say(walled, "go to the stairs")
    assert _tile(walled) == (1, 2)


@pytest.mark.parametrize("walks", [True, False])
def test_model_can_start_a_walk_only_to_what_the_hero_sees(walks: bool) -> None:
    provider = _Provider({"reply": "Off we go.", "autopilot": {"action": "pickup", "target": 0}})
    engine = _engine(
        ROOM, ai_provider=provider, budget=BudgetManager(caps={"gm": 5}, offline=False)
    )
    axe = _add(engine, "item", "hand_axe", 2, 2)
    unseen = _add(engine, "item", "hand_axe", 60, 25)
    provider.data["autopilot"]["target"] = axe.id if walks else unseen.id

    words = _say(engine, "I would love to own that chopping tool")
    assert len(provider.requests) == (1 if walks else 2)  # a refused order is asked again once
    assert f'"id":{axe.id}' in provider.requests[0].prompt
    assert str(unseen.id) not in provider.requests[0].prompt.split("in_sight")[1][:300]
    assert (axe.id in engine.state.player().inventory) is walks
    assert ("picked up" in words) is walks
    if not walks:
        assert _tile(engine) == (6, 5)


def test_unusable_model_orders_are_refused() -> None:
    engine = _engine(ROOM)
    unseen = {"action": "go", "pos": [60, 25]}
    for raw in ("go", {}, {"action": "attack"}, unseen, {"action": "go"}):
        assert order_from_ai(engine.state, RDEF, raw) is None


def _give(engine: GameEngine, template: str) -> Entity:
    item = _add(engine, "item", template, 1, 1)
    item.pos = None
    engine.state.player().inventory.append(item.id)
    return item


@pytest.mark.parametrize("by_ai", [False, True])
def test_the_best_gear_is_put_on_in_one_order(by_ai: bool) -> None:
    engine = _engine(ROOM)
    state, hero = engine.state, engine.state.player()
    hero.inventory.clear()
    hero.equipment.clear()
    weak, good, best = (_give(engine, "ring_might") for _ in range(3))
    for ring, armor in ((weak, 1.0), (good, 5.0), (best, 9.0)):
        ring.stats = {"armor": armor}
    hero.equipment |= {"ring_l": weak.id, "ring_r": good.id}
    mail, spear = _give(engine, "chain_mail"), _give(engine, "spear")
    if by_ai:
        order = order_from_ai(state, RDEF, {"action": "equip_best"})
    else:
        order = parse_order(state, RDEF, "equip the best gear available in the inventory")
    assert order is not None
    turn = state.turn
    said = engine._run_autopilot(order, lambda *_: None)
    assert set(hero.equipment.values()) == {good.id, best.id, mail.id, spear.id}
    assert state.turn == turn + 4  # One ring off, three things on.
    assert "Stats:" in said
    assert "already wear the best" in engine._run_autopilot(order, lambda *_: None)


@pytest.mark.parametrize(
    ("text", "part"),
    [
        ("put on the best clothes I have with me", "apparel"),
        ("wield my best weapon", "weapon"),
        ("equip me properly with the clothes I have", "apparel"),
        ("what is the best gear in my pack", None),
        ("equip the best gear for stealth", None),
    ],
)
def test_plain_words_for_the_best_gear(text: str, part: str | None) -> None:
    order = parse_order(_engine(ROOM).state, RDEF, text)
    assert (order.part if order is not None and order.kind == "outfit" else None) == part


def test_equip_sequence_via_ai_reports_before_after_stats_and_spends_turns() -> None:
    engine = _engine(
        ROOM, ai_provider=_Provider({}), budget=BudgetManager(caps={"gm": 5}, offline=False)
    )
    player = engine.state.player()
    # Equip starting dagger and cloth robe first so swaps recalculate derived stats.
    old_wpn = _give(engine, "dagger")
    old_arm = _give(engine, "cloth_robe")
    player.equipment["main_hand"] = old_wpn.id
    player.equipment["body"] = old_arm.id

    boots = _give(engine, "travel_boots")
    ring = _give(engine, "ring_might")
    armor = _give(engine, "chain_mail")
    spear = _give(engine, "spear")

    provider = engine.ai_provider
    assert isinstance(provider, _Provider)
    provider.data = {
        "reply": "Equipping your four upgrades now.",
        "autopilot": {
            "action": "sequence",
            "actions": [
                {"action": "equip", "item_id": boots.id},
                {"action": "equip", "item_id": ring.id},
                {"action": "equip", "item_id": armor.id},
                {"action": "equip", "item_id": spear.id},
            ],
        },
    }
    turn_before = engine.state.turn
    prompt = "could you help equipping all this and showing me the before -> after stats?"
    assert parse_order(engine.state, RDEF, prompt) is None

    words = _say(engine, prompt)
    assert engine.state.turn == turn_before + 4
    assert player.equipment["feet"] == boots.id
    assert player.equipment["ring_l"] == ring.id
    assert player.equipment["body"] == armor.id
    assert player.equipment["main_hand"] == spear.id
    assert "Equipped Travel Boots" in words
    assert "Equipped Ash Spear" in words
    assert "Stats:" in words
    assert "STR:" in words and "Arm:" in words
    assert "Now: Dmg " in words and "Def " in words and "Spd " in words


def test_unequip_drop_use_and_drink_actions() -> None:
    engine = _engine(["....w..", "...@..."])
    level = engine.state.current_level()
    level.set_tile(5, 1, "water")
    update_fov(engine.state, RDEF)
    player = engine.state.player()
    player.stats["hp"] = 100
    player.stats["hp_max"] = 200
    player.state["needs"] = {"food": 80.0, "water": 40.0, "sleep": 100.0}
    player.state["waterskin"] = 2

    axe = _give(engine, "hand_axe")
    potion = _give(engine, "healing_potion")
    potions_before = sum(
        1
        for iid in player.inventory
        if engine.state.entities.get(iid).template_id == "healing_potion"
    )

    assert "Equipped Hand Axe" in _say(engine, "equip hand axe")
    assert player.equipment["main_hand"] == axe.id

    # Unequip by slot via AI, and drop by item_id.
    un_order = order_from_ai(engine.state, RDEF, {"action": "unequip", "slot": "main_hand"})
    assert un_order is not None
    assert "Unequipped Hand Axe" in engine._run_autopilot(un_order, lambda _s: None)
    assert "main_hand" not in player.equipment

    assert "Dropped Hand Axe" in _say(engine, "drop hand axe")
    assert axe.id not in player.inventory and axe.pos is not None

    assert "Used Healing Potion" in _say(engine, "use healing potion")
    potions_after = sum(
        1
        for iid in player.inventory
        if engine.state.entities.get(iid).template_id == "healing_potion"
    )
    assert potions_after == potions_before - 1
    assert potion.template_id == "healing_potion"
    assert player.stats["hp"] > 100

    assert "Drank" in _say(engine, "drink water")
    assert player.state["needs"]["water"] > 99.0
    assert player.state["waterskin"] == 3


def test_wait_and_sleep_with_interruptions() -> None:
    engine = _engine(["@" + "." * 10])
    turn = engine.state.turn
    assert "Waited 3 turns" in _say(engine, "wait 3 turns")
    assert engine.state.turn == turn + 3

    # Wait stops early if hurt.
    order = parse_order(engine.state, RDEF, "wait 5")
    assert order is not None
    steps = 0

    def hurt_on_second(_status: str) -> None:
        nonlocal steps
        steps += 1
        if steps == 2:
            engine.state.player().stats["hp"] = 180

    assert "We are hurt" in engine._run_autopilot(order, hurt_on_second)
    assert engine.state.turn < turn + 8

    # Sleep rests until full and heals periodically.
    player = engine.state.player()
    player.stats["hp"] = 150
    player.state["needs"] = {"food": 90.0, "water": 90.0, "sleep": 88.0}
    res = _say(engine, "sleep")
    assert "Woke up rested" in res
    assert player.state["needs"]["sleep"] == 100.0
    assert player.stats["hp"] > 150

    # Sleep wakes on hostile appearing.
    player.state["needs"]["sleep"] = 50.0
    sl = parse_order(engine.state, RDEF, "sleep")
    assert sl is not None
    ticks = 0

    def spawn_foe(_status: str) -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 2:
            rat = _add(engine, "actor", "cave_rat", 5, 1)
            rat.ai = None

    assert "You wake with a start: Cave Rat" in engine._run_autopilot(sl, spawn_foe)


def test_descend_and_ascend_sequence_and_refusal() -> None:
    engine = _engine(["@..>"])
    assert _say(engine, "ascend").startswith("There is no way up")

    level_id = engine.state.current_level_id
    res = _say(engine, "descend")
    assert "Entered" in res
    assert engine.state.current_level_id != level_id

    back = _say(engine, "ascend")
    assert "Returned to" in back
    assert engine.state.current_level_id == level_id


def test_attack_shoot_and_ability_actions() -> None:
    engine = _engine(ROOM)
    player = engine.state.player()
    player.state["abilities"] = ["second_wind", "arcane_bolt"]
    player.stats["pp"] = 30
    foe = _add(engine, "actor", "cave_rat", 9, 5)
    foe.ai = None
    foe.stats["hp"] = foe.stats["hp_max"] = 50
    bow = _give(engine, "short_bow")
    _give(engine, "iron_arrow")
    sword = _give(engine, "short_sword")
    update_fov(engine.state, RDEF)

    # Non-ranged item cannot be shot.
    assert order_from_ai(
        engine.state, RDEF, {"action": "shoot", "item_id": sword.id, "target": foe.id}
    ) is None
    # Unknown ability is rejected.
    assert order_from_ai(
        engine.state, RDEF, {"action": "ability", "ability_id": "meteor_swarm", "target": foe.id}
    ) is None

    shoot_order = order_from_ai(
        engine.state, RDEF, {"action": "shoot", "item_id": bow.id, "target": foe.id}
    )
    assert shoot_order is not None
    assert "Shot Short Bow" in engine._run_autopilot(shoot_order, lambda _s: None)

    bolt_order = order_from_ai(
        engine.state, RDEF, {"action": "ability", "ability_id": "arcane_bolt", "target": foe.id}
    )
    assert bolt_order is not None
    assert "Used Arcane Bolt" in engine._run_autopilot(bolt_order, lambda _s: None)

    heal_order = order_from_ai(
        engine.state, RDEF, {"action": "ability", "ability_id": "second_wind"}
    )
    assert heal_order is not None
    assert "Used Second Wind" in engine._run_autopilot(heal_order, lambda _s: None)

    if engine.state.entities.get(foe.id) is not None:
        atk_order = order_from_ai(engine.state, RDEF, {"action": "attack", "target": foe.id})
        assert atk_order is not None
        foe.ai = "peaceful"  # A bite while the blade is drawn would stop the order.
        assert "Attacked Cave Rat" in engine._run_autopilot(atk_order, lambda _s: None)


def test_an_attack_with_a_bow_in_hand_draws_the_blade_and_still_strikes() -> None:
    engine = _engine(ROOM)
    state, player = engine.state, engine.state.player()
    blade, bow = _give(engine, "short_sword"), _give(engine, "short_bow")
    player.equipment = {"ranged": bow.id}
    _, x, y = player.pos
    foe = _add(engine, "actor", "cave_rat", x + 1, y)
    foe.stats["hp"] = foe.stats["hp_max"] = 500.0
    foe.ai = "peaceful"  # A bite while the blade is drawn would stop the order.
    update_fov(state, RDEF)
    order = order_from_ai(state, RDEF, {"action": "attack", "target": foe.id})
    assert order is not None
    turn = state.turn
    assert "Attacked Cave Rat" in engine._run_autopilot(order, lambda _s: None)
    assert "ranged" not in player.equipment and "main_hand" in player.equipment
    assert blade.id in player.inventory
    assert state.turn == turn + 2, "One turn to draw, one to strike"


def test_buy_then_equip_and_sell_with_visible_merchant() -> None:
    engine = _engine(ROOM)
    player = engine.state.player()
    player.stats["gold"] = 500
    merch = engine.state.entities.create(
        "actor",
        "Otis the Merchant",
        "t",
        "magenta",
        pos=(engine.state.current_level_id, 9, 5),
        template_id="npc_merchant",
        tags={"npc", "peaceful", "merchant"},
        stats={"hp": 30.0, "hp_max": 30.0, "cha": 10.0, "level": 1.0},
        faction="peaceful",
        ai="peaceful",
    )
    boots = _add(engine, "item", "travel_boots", 1, 1)
    boots.pos = None
    merch.inventory.append(boots.id)
    spare = _give(engine, "dagger")
    update_fov(engine.state, RDEF)

    seq = order_from_ai(
        engine.state,
        RDEF,
        {
            "action": "sequence",
            "actions": [
                {"action": "buy", "target": merch.id, "item_id": boots.id},
                {"action": "equip", "item_id": boots.id},
                {"action": "sell", "target": merch.id, "item_id": spare.id},
            ],
        },
    )
    assert seq is not None
    words = engine._run_autopilot(seq, lambda _s: None)
    assert boots.id in player.inventory and player.equipment["feet"] == boots.id
    assert spare.id not in player.inventory and spare.id in merch.inventory
    assert "You buy Travel Boots" in words
    assert "Equipped Travel Boots" in words
    assert "You sell Rusty Dagger" in words
    assert "Stats:" in words


def test_gm_can_sell_in_bulk() -> None:
    engine = _engine(ROOM)
    state = engine.state
    player = state.player()
    player.inventory.clear()
    player.equipment.clear()
    merch = state.entities.create(
        "actor",
        "Otis the Merchant",
        "t",
        "magenta",
        pos=(state.current_level_id, 10, 5),
        template_id="npc_merchant",
        tags={"npc", "peaceful", "merchant"},
        stats={"hp": 30.0, "hp_max": 30.0, "cha": 10.0, "level": 1.0},
        faction="peaceful",
        ai="peaceful",
    )
    axe, spare, worn = (_give(engine, "hand_axe") for _ in range(3))
    boots, food, potion = (_give(engine, t) for t in ("travel_boots", "ration", "healing_potion"))
    relic = _give(engine, "iron_helm")
    relic.state["unique"] = True
    player.equipment["main_hand"] = worn.id
    update_fov(state, RDEF)

    def goods(**raw: Any) -> set[int] | None:
        order = order_from_ai(state, RDEF, {"action": "sell_all", **raw})
        return None if order is None else set(order.items)

    loose = {axe.id, spare.id, boots.id, food.id, potion.id}
    gear = {axe.id, spare.id, boots.id}
    assert goods(only=["everything"]) == loose
    # A forgotten limit must not empty the pack.
    assert goods() is None
    # Local models say it this way too.
    assert goods(only=["unequipped"]) == goods(**{"except": ["equipped_item"]}) == loose
    assert goods(only=["weapon", "armor"]) == gear
    slip = order_from_ai(state, RDEF, {"action": "go_to_exit", "only": ["weapon", "armor"]})
    assert slip is not None and slip.kind == "sell_many" and set(slip.items) == gear
    assert goods(**{"except": ["food", "potions"]}) == gear
    assert goods(only=["axes"]) == {axe.id, spare.id}
    assert goods(only=["iron helm"]) == {relic.id}
    # Naming worn things or the other weapon set as exceptions changes nothing.
    bow, ring = _give(engine, "short_bow"), _give(engine, "hand_axe")
    ring.name, ring.template_id, ring.tags = "Plain Band", "", set()
    ring.state["slot"] = "ring"
    player.state["weapon_sets"] = {"ranged": {"ranged": bow.id}}
    assert other_set(player) == [bow.id]
    worn.name = "Trusty Cleaver"
    assert goods(only=["weapon", "armor"], **{"except": ["Trusty Cleaver", bow.name]}) == gear
    assert goods(only=["apparel"]) == {boots.id, ring.id}
    assert goods(only=["jewelry"]) == {ring.id}
    boots.template_id = "gone"  # Without a known slot, the tags decide.
    assert goods(only=["apparel"]) == {boots.id, ring.id}
    for names, code, told in (
        (["Trusty Cleaver"], "in_use", "Trusty Cleaver"),
        (["weapon", "moon"], "unknown_goods", "Not in your pack: moon."),
    ):
        problem = parse_order_from_ai(state, RDEF, {"action": "sell_all", "only": names})[1]
        assert problem is not None and problem.code == code and told in problem.reason
    for extra in (bow, ring):
        player.inventory.remove(extra.id)
    # Nothing is sold when it isn't clear what to keep.
    assert goods(**{"except": ["moon"]}) is None
    assert goods(only=["equipped"]) is None

    before = player.stats["gold"]
    order = order_from_ai(state, RDEF, {"action": "sell_all", "only": ["everything"]})
    assert order is not None
    said = engine._run_autopilot(order, lambda _s: None)
    assert set(player.inventory) == {worn.id, relic.id}
    assert loose <= set(merch.inventory)
    assert f"Sold 5 items to Otis the Merchant for {int(player.stats['gold'] - before)}" in said
    assert relic.name in said


@pytest.mark.parametrize(
    ("keys", "sells"),
    [
        (["ENTER"], True),
        ([*"yes", "ENTER"], True),
        (["ESC"], False),
        (["ESC", "ENTER"], False),
        ([*"no", "ENTER"], False),
    ],
)
def test_a_bulk_sale_waits_for_a_yes(keys: list[str], sells: bool) -> None:
    order = {"action": "sell_all", "only": ["everything"]}
    provider = _Provider({"reply": "Selling.", "autopilot": order})
    engine = _engine(ROOM, ai_provider=provider)
    state = engine.state
    state.player().inventory.clear()
    state.player().equipment.clear()
    state.entities.create(
        "actor",
        "Otis the Merchant",
        "t",
        "magenta",
        pos=(state.current_level_id, 10, 5),
        template_id="npc_merchant",
        tags={"npc", "peaceful", "merchant"},
        stats={"hp": 30.0, "hp_max": 30.0, "cha": 10.0, "level": 1.0},
        faction="peaceful",
        ai="peaceful",
    )
    goods = [_give(engine, t).id for t in ("hand_axe", "hand_axe", "travel_boots")]
    update_fov(state, RDEF)
    asked: list[str] = []

    class _Screen(BufferScreen):
        def get_key(self) -> str:
            last = str(state.gm_chat_history[-1]["text"]) if state.gm_chat_history else ""
            if last.startswith("Sell 3 items") and not asked:
                asked.append(last)
                assert state.player().inventory == goods
                provider.data = {"reply": "All right."}
                self.push_keys(*keys)
            return super().get_key()

    engine.screen = _Screen(100, 30)
    _say(engine, "Otis may have my things")
    assert "to Otis the Merchant for about " in asked[0] and " x2, " in asked[0]
    assert (state.player().inventory == []) is sells


@pytest.mark.parametrize(
    ("answer", "local_calls"),
    [
        ({"reply": "Selling.", "autopilot": {"action": "sell", "item_id": 9999}}, 3),
        ({"reply": "Up.", "autopilot": {"action": "train_stat", "stat": "str"}}, 2),
        ({"reply": "You walk to the east."}, 2),
    ],
)
def test_agy_takes_over_what_the_local_model_cannot_do(
    answer: dict[str, Any], local_calls: int
) -> None:
    class _Hybrid(_Provider):
        def handover_model(self, role: str) -> str:
            return "gemini-test"

        async def generate(self, req: AIRequest) -> AIResponse:
            local = str(req.model).startswith("ollama:")
            self.data = (
                answer
                if local
                else {"reply": "Going.", "autopilot": {"action": "go", "direction": "e"}}
            )
            return await super().generate(req)

    provider = _Hybrid({})
    engine = _engine(ROOM, ai_provider=provider)
    engine._gm_model = lambda: "ollama:phi4-mini:latest"  # type: ignore[method-assign]
    text = "wander over there, would you"
    _say(engine, text)

    # The action-only call comes first. A badly worded order also gets a second try.
    models = [r.model for r in provider.requests]
    assert models == ["ollama:phi4-mini:latest"] * local_calls + ["gemini-test"]
    assert text in provider.requests[-1].prompt
    chat = [str(m["text"]) for m in engine.state.gm_chat_history]
    assert chat.count(text) == 1
    assert any("Asking gemini-test" in line for line in chat)
    assert _tile(engine) == (11, 5)


def test_train_stat_and_skill_cost_zero_turns_and_enforce_points() -> None:
    engine = _engine(ROOM)
    player = engine.state.player()
    player.state["pending_stat_pts"] = 0
    player.state["pending_skill_pts"] = 0
    assert order_from_ai(engine.state, RDEF, {"action": "train_stat", "stat": "str"}) is None
    assert (
        order_from_ai(engine.state, RDEF, {"action": "train_skill", "skill": "athletics"}) is None
    )

    player.state["pending_stat_pts"] = 1
    player.state["pending_skill_pts"] = 1
    # Asking for 2 stat points when only 1 is pending rejects the 2nd step.
    one_only = order_from_ai(
        engine.state,
        RDEF,
        {
            "action": "sequence",
            "actions": [
                {"action": "train_stat", "stat": "str"},
                {"action": "train_stat", "stat": "dex"},
                {"action": "train_skill", "skill": "athletics"},
            ],
        },
    )
    assert one_only is not None and len(one_only.queue) == 2
    turn_before = engine.state.turn
    str_before = player.stats["str"]
    words = engine._run_autopilot(one_only, lambda _s: None)
    assert engine.state.turn == turn_before
    assert player.stats["str"] == str_before + 1
    assert player.state["skills"]["athletics"] >= 1
    assert "Stats:" in words


def test_mid_sequence_danger_interrupt_resumes_with_continue() -> None:
    engine = _engine(["@" + "." * 15])
    boots = _give(engine, "travel_boots")
    rat_holder: list[Entity] = []
    seq = order_from_ai(
        engine.state,
        RDEF,
        {
            "action": "sequence",
            "actions": [
                {"action": "go", "direction": "e", "steps": 6},
                {"action": "equip", "item_id": boots.id},
            ],
        },
    )
    assert seq is not None

    def ambush(_status: str) -> None:
        if not rat_holder and _tile(engine)[0] >= 3:
            rat = _add(engine, "actor", "cave_rat", 12, 1)
            rat.ai = None
            rat_holder.append(rat)

    words = engine._run_autopilot(seq, ambush)
    assert "Danger! Cave Rat" in words
    assert "feet" not in engine.state.player().equipment

    again = engine.autopilot.parse(engine.state, RDEF, "continue")
    assert again is not None
    done = engine._run_autopilot(again, lambda _s: None)
    assert "Equipped Travel Boots" in done
    assert engine.state.player().equipment["feet"] == boots.id


def test_anti_cheat_rejects_unseen_and_invalid_actions() -> None:
    engine = _engine(ROOM)
    unseen_item = _add(engine, "item", "hand_axe", 60, 25)
    unseen_foe = _add(engine, "actor", "cave_rat", 60, 25)
    potion = _give(engine, "healing_potion")
    axe = _give(engine, "hand_axe")
    assert order_from_ai(engine.state, RDEF, {"action": "equip", "item_id": potion.id}) is None
    assert order_from_ai(engine.state, RDEF, {"action": "equip", "item_id": unseen_item.id}) is None
    assert order_from_ai(engine.state, RDEF, {"action": "use", "item_id": axe.id}) is None
    assert order_from_ai(engine.state, RDEF, {"action": "attack", "target": unseen_foe.id}) is None
    assert order_from_ai(engine.state, RDEF, {"action": "sequence", "actions": []}) is None


def _tower(floors: int) -> GameEngine:
    """Dig down ``floors`` times. Each floor is one room, and the hero ends on the deepest."""
    engine = _engine(["@..>"])
    state = engine.state
    for _ in range(floors):
        assert "Entered" in _say(engine, "descend")
        level = state.current_level()
        for ent in list(state.entities.on_level(level.id)):
            if ent.id != state.player_id:
                state.entities.remove(ent.id)
        _, x, y = state.player().pos
        for tx in range(1, level.width - 1):
            for ty in range(1, level.height - 1):
                if level.exit_at(tx, ty) is None:
                    level.set_tile(tx, ty, "floor")
        x += 6 if x < level.width // 2 else -6
        level.set_tile(x, y, "stairs_down")
        update_fov(state, RDEF)
    return engine


def test_gm_can_send_the_hero_to_the_exit() -> None:
    engine = _tower(1)
    state = engine.state
    exits = state.current_level().exits
    (up,) = [tuple(e["pos"]) for e in exits if e["kind"] in ("up", "leave")]
    level_id, x, y = state.player().pos
    state.player().pos = (level_id, x, y + 2 if y < 10 else y - 2)
    update_fov(state, RDEF)

    def order(**raw: Any) -> Order:
        built = order_from_ai(state, RDEF, raw)
        assert built is not None
        return built

    walk = order(action="go_to_exit", ignore_enemies=True)
    assert (walk.kind, walk.pos, walk.bold) == ("go", up, True)
    assert [o.kind for o in order(action="ascend").queue] == ["go", "ascend"]
    one_floor = order(action="ascend", ignore_enemies=True)
    assert one_floor.kind == "climb" and one_floor.bold and not one_floor.surface
    assert order(action="climb_to_surface").surface
    assert not order(action="climb_to_surface").bold
    # A model that means the merchant must not send the hero away.
    assert order_from_ai(state, RDEF, {"action": "go_to_exit", "target": 1}) is None


@pytest.mark.parametrize("bold", [False, True])
def test_climbing_to_the_surface_passes_every_floor(bold: bool) -> None:
    engine = _tower(3)
    state = engine.state
    start = state.current_level_id
    assert state.current_level().kind == "dungeon"
    way_up = next(e for e in state.current_level().exits if e["kind"] in ("up", "leave"))
    upper, (x, y) = way_up["to_level"], way_up["to_pos"]
    foe = _add(engine, "actor", "cave_rat", 1, 1)
    foe.pos = (upper, x + (4 if x < 30 else -4), y)

    def climb(bold: bool) -> str:
        raw = {"action": "climb_to_surface", "ignore_enemies": bold}
        order = order_from_ai(state, RDEF, raw)
        assert order is not None
        return engine._run_autopilot(order, lambda _s: None)

    said = climb(bold)
    if not bold:
        assert "Danger!" in said and state.current_level_id == upper != start
        said = climb(True)
    assert "We are in" in said
    assert state.current_level().kind != "dungeon"


def test_surface_as_plain_words_climbs_out_of_a_dungeon() -> None:
    state = _tower(3).state
    for text in ("go to surface", "surface", "climb to the surface", "go back to the surface"):
        order = parse_order(state, RDEF, text)
        assert order is not None and order.kind == "climb" and order.surface, text
    for text in ("surface?", "where is the surface", "go to surface and sell all"):
        assert parse_order(state, RDEF, text) is None


def test_parse_order_handles_new_direct_commands_and_skips_questions() -> None:
    engine = _engine(ROOM)
    _give(engine, "travel_boots")
    _give(engine, "healing_potion")
    assert parse_order(engine.state, RDEF, "equip boots") is not None
    assert parse_order(engine.state, RDEF, "use healing potion") is not None
    assert parse_order(engine.state, RDEF, "wait 4 turns") is not None
    assert parse_order(engine.state, RDEF, "sleep") is not None
    assert parse_order(engine.state, RDEF, "drink") is not None
    assert parse_order(engine.state, RDEF, "should I equip boots?") is None
    assert parse_order(engine.state, RDEF, "equip boots and wait 2") is None
    assert parse_order(engine.state, RDEF, "don't drop boots") is None


def test_parse_order_and_ai_descend_dungeon_exits() -> None:
    engine = _engine(
        [
            "...>...",
            "...@...",
            ".......",
            ".......",
            "......>",
        ]
    )
    update_fov(engine.state, RDEF)

    o_near = parse_order(engine.state, RDEF, "dive into the dungeon nearby")
    assert o_near is not None and o_near.kind == "sequence"
    assert o_near.queue[0].pos == (4, 1)
    assert o_near.queue[1].kind == "descend"

    o_dir = parse_order(engine.state, RDEF, "enter the dungeon north from you")
    assert o_dir is not None and o_dir.kind == "sequence"
    assert o_dir.queue[0].pos == (4, 1)

    o_go = parse_order(engine.state, RDEF, "go into the dungeon")
    assert o_go is not None and o_go.kind == "sequence"
    assert o_go.queue[0].pos == (4, 1)

    # AI descend works even with multiple down exits (picks nearest / directional).
    o_ai = order_from_ai(engine.state, RDEF, {"action": "descend"})
    assert o_ai is not None and o_ai.kind == "sequence"
    assert o_ai.queue[0].pos == (4, 1)

    o_ai_s = order_from_ai(engine.state, RDEF, {"action": "descend", "direction": "se"})
    assert o_ai_s is not None and o_ai_s.kind == "sequence"
    assert o_ai_s.queue[0].pos == (7, 5)



# Two rooms joined by a doorway; the hero stands in the lower one.
TWO_ROOMS = [
    "...........",
    "...........",
    "#####.#####",
    "...........",
    ".....@.....",
]


def _box(engine: GameEngine, x: int, y: int, *, main: bool = False) -> Entity:
    state = engine.state
    return state.entities.create(
        "item",
        "Old Crate",
        "&",
        "brown",
        pos=(state.current_level_id, x, y),
        tags={"container"},
        state={"danger": 2, "main": main},
    )


def _look_into_the_upper_room(engine: GameEngine) -> None:
    player = engine.state.player()
    home = player.pos
    player.pos = (engine.state.current_level_id, 6, 2)
    update_fov(engine.state, RDEF)
    player.pos = home
    update_fov(engine.state, RDEF)


def _floor(engine: GameEngine) -> list[str]:
    state = engine.state
    return [e.name for e in state.entities.items_on(state.current_level_id)]


def _answer(engine: GameEngine, order: dict[str, Any]) -> str:
    """Let the GM model answer with ``order`` and return the last line of the chat."""
    engine.ai_provider = _Provider({"reply": "Very well.", "autopilot": order})
    engine.state.offline_mode = False
    return _say(engine, "you know what I would like, so see to it")


def test_everything_in_view_is_picked_up_without_ai() -> None:
    provider = _Provider({"reply": "No."})
    engine = _engine(TWO_ROOMS, ai_provider=provider)
    state = engine.state
    axe = _add(engine, "item", "hand_axe", 6, 1)  # in the next room, seen through the doorway
    drop_gold(state, 42, (state.current_level_id, 9, 4), RDEF)
    _box(engine, 2, 5, main=True)  # Its three items spill onto the floor.
    purse = state.player().stats.get("gold", 0)
    words = _say(engine, "pick up everything here")

    assert provider.requests == []
    assert _floor(engine) == []
    assert axe.id in state.player().inventory and len(state.player().inventory) >= 2
    gained = int(state.player().stats["gold"] - purse)
    assert gained > 42 and f"{gained} " in words
    assert "Opened Old Crate" in words and "Hand Axe" in words


def test_sweep_phrases() -> None:
    engine = _engine(ROOM)
    _add(engine, "item", "hand_axe", 3, 2)

    def parse(text: str) -> Order | None:
        return parse_order(engine.state, RDEF, text)

    for text in ("pick up everything", "loot all", "loot visible", "loot here", "grab all items"):
        order = parse(text)
        assert order is not None and (order.kind, order.whole_floor) == ("loot", False), text
    whole = parse("pick up everything on this floor")
    assert whole is not None and whole.whole_floor
    one = parse("take the item")
    assert one is not None and one.kind == "pickup"
    for text in ("don't pick up everything", "take everything off", "pick up everything but gold"):
        assert parse(text) is None, text


@pytest.mark.parametrize(
    ("text", "understood"),
    [
        ("loot don't stop", True),
        ("loot, don't stop until whole level is explored", True),
        ("loot and explore", True),
        ("explore the floor and pick up everything", True),
        ("don't loot, explore", False),
        ("explore without looting", False),
        ("stop looting and explore", False),
        ("should I loot and explore?", False),
        ("loot the crate and explore", False),
    ],
)
def test_phrases_to_loot_and_explore(text: str, understood: bool) -> None:
    order = parse_order(_engine(ROOM).state, RDEF, text)
    assert (order is not None and order.explore) == understood


def test_loot_without_stopping_searches_the_unexplored_floor() -> None:
    provider = _Provider({"reply": "No."})
    engine = _engine(TWO_ROOMS, ai_provider=provider)
    axe = _add(engine, "item", "battle_axe", 1, 1)
    assert (1, 1) not in engine.state.current_level().visible
    assert 'Say "loot and explore"' in _say(engine, "loot")
    assert axe.id not in engine.state.player().inventory

    words = _say(engine, "loot don't stop")
    assert provider.requests == []
    assert axe.id in engine.state.player().inventory
    assert "Battle Axe" in words and "no more dark places" in words


def test_the_model_can_order_to_loot_and_explore_for_one_kind() -> None:
    engine = _engine(TWO_ROOMS)
    axe = _add(engine, "item", "battle_axe", 1, 1)
    drop_gold(engine.state, 5, (engine.state.current_level_id, 3, 1), RDEF)
    _answer(engine, {"action": "loot", "scope": "explore", "filter": "weapon"})
    assert axe.id in engine.state.player().inventory
    assert len(_floor(engine)) == 1


def test_loot_and_explore_stops_for_an_enemy_and_continues() -> None:
    engine = _engine(TWO_ROOMS)
    axe = _add(engine, "item", "battle_axe", 1, 1)
    foe = _add(engine, "actor", "cave_rat", 9, 1)
    assert "Danger!" in _say(engine, "loot and explore")
    engine.state.entities.remove(foe.id)
    _say(engine, "continue")
    assert axe.id in engine.state.player().inventory


def test_sweep_can_be_limited_and_says_when_nothing_fits() -> None:
    engine = _engine(ROOM)
    state = engine.state
    _add(engine, "item", "hand_axe", 3, 2)
    drop_gold(state, 5, (state.current_level_id, 9, 2), RDEF)
    words = _answer(engine, {"action": "loot", "filter": "gold"})
    assert _floor(engine) == ["Hand Axe"] and "Picked up 5 " in words
    assert "I see no potion to pick up" in _answer(engine, {"action": "loot", "filter": "potion"})
    _answer(engine, {"action": "pickup_all", "filter": "weapons"})
    assert _floor(engine) == []


def test_sweep_goes_back_for_things_seen_earlier() -> None:
    engine = _engine(TWO_ROOMS)
    state = engine.state
    near = _add(engine, "item", "hand_axe", 2, 4)
    far = _add(engine, "item", "battle_axe", 1, 1)
    _look_into_the_upper_room(engine)
    assert (1, 1) not in state.current_level().visible

    # What is in view comes first, and only a wish for the whole floor adds the rest.
    in_view = parse_order(state, RDEF, "pick up everything here")
    assert in_view is not None
    engine._run_autopilot(in_view, lambda _status: None)
    assert near.id in state.player().inventory and far.id not in state.player().inventory
    _answer(engine, {"action": "loot", "scope": "floor"})
    assert far.id in state.player().inventory


def test_sweep_stops_for_an_enemy_and_continue_resumes_it() -> None:
    engine = _engine(ROOM)
    state = engine.state
    first = _add(engine, "item", "hand_axe", 5, 5)
    last = _add(engine, "item", "battle_axe", 1, 1)
    foe: list[Entity] = []

    def ambush(_status: str) -> None:
        if first.id in state.player().inventory and not foe:
            foe.append(_add(engine, "actor", "cave_rat", 5, 8))

    order = parse_order(state, RDEF, "pick up everything")
    assert order is not None
    words = engine._run_autopilot(order, ambush)
    assert foe and foe[0].name in words and "Picked up Hand Axe" in words
    assert last.id not in state.player().inventory
    state.entities.remove(foe[0].id)
    assert "Battle Axe" in _say(engine, "continue")
    assert last.id in state.player().inventory


def test_unreachable_things_are_named() -> None:
    engine = _engine(["..~.", "@.~.", "..~."])
    _add(engine, "item", "hand_axe", 2, 1)
    _add(engine, "item", "battle_axe", 4, 2)
    words = _say(engine, "pick up everything here")
    assert "Picked up Hand Axe" in words and "can't safely reach Battle Axe" in words


@pytest.mark.parametrize("field", ["item_id", "target", "name", "pos"])
@pytest.mark.parametrize("in_view", [True, False])
def test_model_can_name_the_item_in_any_way(field: str, in_view: bool) -> None:
    engine = _engine(TWO_ROOMS)
    x, y = (2, 4) if in_view else (1, 1)
    axe = _add(engine, "item", "hand_axe", x, y)
    order = {
        "action": "pickup",
        field: {"name": "hand axe", "pos": [x, y]}.get(field, axe.id),
    }
    if not in_view:
        assert order_from_ai(engine.state, RDEF, order) is None  # never seen
        _look_into_the_upper_room(engine)
    _answer(engine, order)
    assert axe.id in engine.state.player().inventory


@pytest.mark.parametrize(
    ("order", "code", "words"),
    [
        ({"action": "pickup", "item_id": 9999}, "item_not_found", "In sight: Hand Axe"),
        ({"action": "pickup", "name": "axe"}, "ambiguous_name", "Battle Axe"),
        ({"action": "equip", "item_id": 9999}, "not_in_pack", "isn't in your pack"),
        ({"action": "descend"}, "no_exit", "Explore first"),
        ({"action": "loot", "except": ["gold"]}, "bad_filter", "Name what to pick up"),
    ],
)
def test_chat_says_why_an_order_cannot_be_done(
    order: dict[str, Any], code: str, words: str
) -> None:
    engine = _engine(ROOM)
    _add(engine, "item", "hand_axe", 3, 2)
    _add(engine, "item", "battle_axe", 8, 6)
    parsed, error = parse_order_from_ai(engine.state, RDEF, order)
    assert parsed is None and error is not None and error.code == code
    last = _answer(engine, order)
    assert last.startswith("Autopilot can't do that: ") and words in last
    assert _tile(engine) == (6, 5)


def test_fetched_ammo_that_joins_a_stack_counts_as_picked_up() -> None:
    engine = _engine(ROOM)
    ammo = next(t["id"] for t in RDEF["item_templates"] if is_ammo_item(t, RDEF))
    _give(engine, ammo)
    pile = _add(engine, "item", ammo, 3, 2)
    order = order_from_ai(engine.state, RDEF, {"action": "pickup", "item_id": pile.id})
    assert order is not None
    words = engine._run_autopilot(order, lambda _status: None)
    assert engine.state.entities.get(pile.id) is None
    assert words.startswith("I picked up") and pile.name in words


def test_model_corrects_its_refused_order_once() -> None:
    class _Learner(_Provider):
        def handover_model(self, role: str) -> str:
            return "gemini-test"

        async def generate(self, req: AIRequest) -> AIResponse:
            if req.kind == "gm_order":
                self.requests.append(req)
                # The first call only looks for actions, and finds none.
                repairs = "9999" in req.prompt
                step = {"action": "pickup", "item": "Hand Axe"}
                return AIResponse({"steps": [step] if repairs else []}, "{}", "m", 0.1, {})
            return await super().generate(req)

    provider = _Learner({"reply": "Yours.", "autopilot": {"action": "pickup", "item_id": 9999}})
    engine = _engine(ROOM, ai_provider=provider)
    engine._gm_model = lambda: "ollama:phi4-mini:latest"  # type: ignore[method-assign]
    _add(engine, "item", "hand_axe", 7, 5)

    assert "picked up Hand Axe" in _say(engine, "I would love to own that chopping tool")
    assert [r.kind for r in provider.requests] == ["gm_order", "gm_chat", "gm_order"]
    assert "9999" in provider.requests[2].prompt and "Hand Axe" in provider.requests[2].prompt
    chat = [str(m["text"]) for m in engine.state.gm_chat_history]
    assert not any("Asking" in line or "can't do" in line for line in chat)


def test_items_seen_earlier_are_listed_after_those_in_view() -> None:
    engine = _engine(TWO_ROOMS)
    state = engine.state
    far = _add(engine, "item", "hand_axe", 1, 1)
    _look_into_the_upper_room(engine)
    near = _add(engine, "item", "battle_axe", 7, 5)
    items = [e for e in in_sight(state, RDEF) if e["id"] in (far.id, near.id)]
    assert [(e["id"], e["visible"], e["reachable"]) for e in items] == [
        (near.id, True, True),
        (far.id, False, True),
    ]

    state.current_level().set_tile(6, 3, "wall")
    assert [e["reachable"] for e in in_sight(state, RDEF) if e["id"] == far.id] == [False]


def test_the_report_tells_what_a_run_did() -> None:
    engine = _engine(ROOM)
    _add(engine, "item", "hand_axe", 9, 5)
    assert _say(engine, "pick up the axe").endswith("[4 turns]")
    report = engine.autopilot.last_report
    assert (report["status"], report["turns"], report["hp_delta"]) == ("done", 4, 0)
    assert report["gained_items"] == ["Hand Axe"]

    _answer(engine, {"action": "wait", "steps": 1})
    prompt = engine.ai_provider.requests[0].prompt  # type: ignore[union-attr]
    assert '"last_autopilot_run"' in prompt and '"gained_items":["Hand Axe"]' in prompt

    engine = _engine(["@.........."])
    state, spend_turn = engine.state, engine._spend_turn

    def _ambush(cost: int, *, asleep: bool = False) -> None:
        spend_turn(cost, asleep=asleep)
        if _tile(engine) == (3, 1):
            state.player().stats["hp"] -= 7
            _add(engine, "actor", "cave_rat", 5, 1)

    engine._spend_turn = _ambush  # type: ignore[method-assign]
    assert _say(engine, "walk east 9").endswith("[2 turns, Vitality -7]")
    report = engine.autopilot.last_report
    assert (report["status"], report["reason"]) == ("stopped", "took_damage")
    assert report["hp_delta"] <= -7 and len(report["spotted"]) == 1


def test_compact_commands_mean_the_same_as_the_old_actions() -> None:
    engine = _engine(["#####", "#@..#", "#..>#", "#####"])
    state = engine.state
    state.player().state["pending_stat_pts"] = 1
    rat = _add(engine, "actor", "cave_rat", 4, 3)
    helm = _give(engine, "iron_helm")
    pairs: list[tuple[Any, Any]] = [
        ({"action": "move", "to": "south-east"}, {"action": "go", "direction": "se"}),
        ({"action": "move", "to": [4, 2]}, {"action": "go", "pos": [4, 2]}),
        (
            {"action": "item", "op": "equip", "ref": "Iron Helm"},
            {"action": "equip", "item_id": helm.id},
        ),
        (
            {"action": "combat", "op": "attack", "target": rat.name},
            {"action": "attack", "target": rat.id},
        ),
        ({"action": "travel", "op": "descend"}, {"action": "descend"}),
        ({"action": "rest", "op": "wait", "turns": 5}, {"action": "wait", "steps": 5}),
        (
            {"action": "train", "op": "stat", "ref": "Strength"},
            {"action": "train_stat", "stat": "str"},
        ),
        (
            [{"action": "item", "op": "equip", "ref": f"#{helm.id}"}, {"action": "explore"}],
            {
                "action": "sequence",
                "actions": [{"action": "equip", "item_id": helm.id}, {"action": "explore"}],
            },
        ),
    ]
    for compact, plain in pairs:
        order = order_from_ai(state, RDEF, compact)
        assert order is not None, compact
        assert order == order_from_ai(state, RDEF, plain), compact

    order, error = parse_order_from_ai(state, RDEF, {"action": "item", "op": "polish"})
    assert order is None and error is not None
    assert error.code == "unknown_op" and error.repairable


def test_a_local_model_is_first_asked_for_actions_only() -> None:
    provider = _Provider({"steps": [{"action": "pickup", "item": "Hand Axe"}]})
    engine = _engine(ROOM, ai_provider=provider)
    engine._gm_model = lambda: "ollama:phi4-mini:latest"  # type: ignore[method-assign]
    _add(engine, "item", "hand_axe", 7, 5)
    assert "picked up Hand Axe" in _say(engine, "that chopping tool should be mine")
    assert [r.schema_id for r in provider.requests] == ["gm_order"]
    assert "Hand Axe" in provider.requests[0].prompt

    # Questions, and the online models, get the full chat at once.
    provider.data = {"reply": "It is sharp."}
    provider.requests.clear()
    assert _say(engine, "should I buy an axe") == "It is sharp."
    engine._gm_model = lambda: "gemini-test"  # type: ignore[method-assign]
    assert _say(engine, "that chopping tool should be mine") == "It is sharp."
    assert [r.schema_id for r in provider.requests] == ["gm_chat", "gm_chat"]


def test_asking_a_local_model_something_never_moves_the_hero() -> None:
    go = {"action": "go", "direction": "e", "steps": 3}
    provider = _Provider({"reply": "It is solid.", "autopilot": go, "steps": [go]})
    engine = _engine(ROOM, ai_provider=provider)
    engine._gm_model = lambda: "ollama:gemma4:12b"  # type: ignore[method-assign]
    start = _tile(engine)
    for question in ("Is my armor good?", "do you think my armor is good"):
        assert _say(engine, question) == "It is solid."
        assert _tile(engine) == start
    assert "Omit `autopilot`" in provider.requests[0].prompt
    for order in ("do a little dance eastward", "why don't you dance eastward?"):
        provider.requests.clear()
        before = _tile(engine)
        _say(engine, order)
        assert _tile(engine) != before
        assert [r.schema_id for r in provider.requests] == ["gm_order"]


def test_the_wheel_scrolls_during_a_walk_without_stopping_it() -> None:
    class _Wheel(_LiveScreen):
        def poll_key(self, timeout_ms: int = 0) -> str | None:
            super().poll_key(timeout_ms)
            return "SCROLL_UP" if len(self.delays) == 2 else None

    engine = _engine(ROOM, screen=_Wheel())
    for i in range(60):
        engine.state.gm_chat_history.append({"role": "gm", "kind": "chat", "text": f"Line {i}"})
    engine.chat_view.limit = 9
    order = order_from_ai(engine.state, RDEF, {"action": "go", "direction": "e", "steps": 3})
    assert order is not None
    assert "press" not in engine._run_autopilot(order, lambda _status: None)
    assert _tile(engine) == (9, 5)
    assert engine.chat_view.offset == 3


def test_the_gm_is_told_what_lies_under_the_hero() -> None:
    engine = _engine(ROOM)
    _add(engine, "item", RDEF["item_templates"][0]["id"], *_tile(engine))
    floor = order_context(engine.state, RULES).splitlines()[0]
    assert floor.startswith("On the floor: ")
    assert floor.endswith("here)")


def _foe(engine: GameEngine, x: int, y: int, hp: float = 1.0) -> Entity:
    foe = _add(engine, "actor", "cave_rat", x, y)
    foe.stats["hp"] = foe.stats["hp_max"] = hp
    return foe


def _sturdy(engine: GameEngine) -> Entity:
    hero = engine.state.player()
    hero.stats["hp"] = hero.stats["hp_max"] = 5000.0
    return hero


def test_killemall_slays_all_enemies_and_stops_for_nothing_else() -> None:
    engine = _engine(ROOM)
    state = engine.state
    hero = _sturdy(engine)
    foes = [_foe(engine, x, y) for x, y in ((7, 5), (1, 1), (11, 9))]
    friend = state.entities.create(
        "actor",
        "Otis",
        "t",
        "white",
        pos=(state.current_level_id, 3, 8),
        stats={"hp": 9.0, "hp_max": 9.0},
        faction="peaceful",
        ai="peaceful",
    )
    _add(engine, "item", "dagger", 9, 2)
    assert engine.keymap.resolve("K") == "killemall"
    engine.handle_player_key("K")
    assert all(state.entities.get(f.id) is None for f in foes)
    assert state.entities.get(friend.id) is not None and hero.stats["hp"] > 0
    assert any("The killing spree is over. Slain: " in m.text for m in state.messages)


@pytest.mark.parametrize(
    ("rows", "x", "ammo", "shoots"),
    [
        (ROOM, 9, True, True),
        (ROOM, 9, False, False),
        (ROOM, 8, True, False),  # It would be here before the first shot.
        (["@~~......", ".~~......", ".~~......"], 5, True, True),
        (["@~......", ".~......", ".~......"], 3, True, True),  # Near, but only a shot gets there.
    ],
)
def test_killemall_changes_to_the_bow_for_distant_enemies(
    rows: list[str], x: int, ammo: bool, shoots: bool
) -> None:
    engine = _engine(rows)
    state, hero = engine.state, _sturdy(engine)
    hero.inventory.clear()
    blade, bow = _give(engine, "short_sword"), _give(engine, "short_bow")
    if ammo:
        _give(engine, "iron_arrow").qty = 50
    hero.equipment = {"main_hand": blade.id}
    _, _, y = hero.pos
    foe = _foe(engine, x, y)
    foe.ai = "none"
    update_fov(state, RDEF)
    start = hero.pos
    assert "Slain: " in engine._run_autopilot(spree_order(), lambda _s: None)
    assert (hero.equipment.get("ranged") == bow.id) is shoots
    assert (hero.pos == start) is shoots


@pytest.mark.parametrize("ready", [True, False])
def test_killemall_throws_only_readied_knives(ready: bool) -> None:
    engine = _engine(ROOM)
    state, hero = engine.state, _sturdy(engine)
    hero.inventory.clear()
    blade, knives = _give(engine, "short_sword"), _give(engine, "throwing_knife")
    knives.qty = 90
    hero.equipment = {"main_hand": blade.id, **({"missile": knives.id} if ready else {})}
    start = hero.pos
    _foe(engine, start[1] + 5, start[2]).ai = "none"
    update_fov(state, RDEF)
    assert "Slain: " in engine._run_autopilot(spree_order(), lambda _s: None)
    assert (hero.pos == start) is ready and (knives.qty < 90) is ready
    assert hero.equipment["main_hand"] == blade.id


def test_killemall_needs_no_ai_in_the_chat() -> None:
    for text in ("killemall", "/killemall", "Kill 'em all!", "kill all enemies around"):
        engine = _engine(
            ROOM, ai_provider=_Provider({}), budget=BudgetManager(caps={"gm": 5}, offline=False)
        )
        _sturdy(engine)
        foe = _foe(engine, 9, 5)
        assert "Slain: " in _say(engine, text), text
        assert engine.state.entities.get(foe.id) is None
    state = engine.state
    for text in ("kill the rat", "should i kill all enemies?", "kill all but the rat"):
        assert parse_order(state, RDEF, text) is None, text


def test_killemall_stops_when_badly_hurt_or_out_of_reach() -> None:
    engine = _engine(["@.~~.....", "..~~.....", "..~~....."])
    _sturdy(engine)
    far = _foe(engine, 8, 1)
    far.ai = "none"
    update_fov(engine.state, RDEF)
    said = engine._run_autopilot(spree_order(), lambda _s: None)
    assert "can't safely reach" in said and engine.state.turn == 0

    engine = _engine(ROOM)
    hero = engine.state.player()
    hero.stats["hp_max"] = 5000.0
    hero.stats["hp"] = 1000.0
    foe = _foe(engine, 7, 5, hp=100_000.0)
    said = engine._run_autopilot(spree_order(), lambda _s: None)
    assert "badly hurt" in said and engine.state.entities.get(foe.id) is not None

    engine = _engine(ROOM)
    assert "no enemies" in engine._run_autopilot(spree_order(), lambda _s: None)
