"""``g`` and ``G`` walk to the goal of the current quest, through gates, borders and stairs."""

from __future__ import annotations

from typing import Any

import pytest
from tests.engine.test_ranged_ammo import _arena, _foe
from tests.gm.test_quests import _give, _in_town, _texts

from udom.engine.game import GameEngine, GameState, update_fov
from udom.gm import quests
from udom.rules.client import InProcessRules
from udom.ui.keymap import Keymap
from udom.ui.screen import BufferScreen

RULES = InProcessRules()


def _engine(state: GameState, rules: Any = RULES, *keys: str) -> GameEngine:
    update_fov(state, rules.define())
    screen = BufferScreen(80, 25, keys=list(keys))
    return GameEngine(state, rules, screen, settings={"gm_chat_pinned": False})


def _no_enemies(state: GameState) -> None:
    for actor in list(state.entities.all()):
        if actor.kind == "actor" and actor.id != state.player_id and actor.faction != "peaceful":
            state.entities.remove(actor.id)


def _walk(state: GameState, key: str) -> None:
    """Press the key as often as a player would, resting in between."""
    engine = _engine(state)
    for _ in range(25):
        _no_enemies(state)
        hero = state.player()
        hero.stats.update(hp=999.0, hp_max=999.0)
        hero.state["needs"] = {"food": 100.0, "water": 100.0, "sleep": 100.0}
        engine.handle_player_key(key)
        if "Here we are." in state.messages[-1].text:
            return
    raise AssertionError(_texts(state)[-1500:])


@pytest.mark.parametrize("key", ["g", "G"])
def test_it_walks_to_the_item_in_the_dungeon_and_then_to_the_person(key: str) -> None:
    state, giver = _in_town()
    quest = quests.offer(state, giver, RULES.define(), kind="deliver")
    assert quest is not None
    _walk(state, key)
    assert state.current_level().kind == "dungeon"
    lying = [
        e.pos
        for e in state.entities.items_on(state.current_level_id)
        if e.template_id == quest["template"]
    ]
    assert state.player().pos in lying
    assert "press j to take it" in state.messages[-1].text

    _give(state, quest)
    _walk(state, key)
    target, hero = state.entities.require(quest["to_id"]), state.player()
    assert target.pos is not None and hero.pos is not None and target.pos[0] == hero.pos[0]
    assert max(abs(target.pos[1] - hero.pos[1]), abs(target.pos[2] - hero.pos[2])) == 1
    assert quest["status"] == "open"  # Handing it over is up to the player.


def _to_altar(steps: int = 12) -> tuple[Any, GameState, int]:
    """Return a hall with an altar ``steps`` to the east, which the only quest leads to."""
    rules, _, state = _arena()
    level = state.current_level()
    assert state.player().pos is not None
    lid, x, y = state.player().pos
    goal = min(x + steps, level.width - 2)
    level.set_tile(goal, y, "altar")
    state.pantheon = [{"id": "g1", "name": "Oru", "domain": "war"}]
    state.quests.append(
        {
            "id": 1, "kind": "consecrate", "status": "open", "from": "Ada", "from_id": 0,
            "god_id": "g1", "god_name": "Oru", "altar_level": lid, "altar_pos": [goal, y],
            "altar_place": level.name, "place": level.name,
        }
    )
    assert quests.current_quest(state) is not None
    return rules, state, goal


def _x(state: GameState) -> int:
    assert state.player().pos is not None
    return state.player().pos[1]


def test_only_the_capital_letter_ignores_an_enemy_that_comes_into_view() -> None:
    for key, arrives in (("g", False), ("G", True)):
        rules, state, goal = _to_altar()
        level = state.current_level()
        _, x, y = state.player().pos
        for row in range(level.height):
            if row != y:
                level.set_tile(x + 2, row, "wall")
        level.set_tile(x + 2, y, "door_closed")
        foe = _foe(state, rules.define(), 6)
        foe.pos = (level.id, x + 6, y + 2)
        foe.stats.update(speed=1.0)
        level.memory.update(range(level.width * level.height))
        _engine(state, rules).handle_player_key(key)
        assert (_x(state) == goal) is arrives, _texts(state)
        assert ("Danger!" in _texts(state)) is not arrives


@pytest.mark.parametrize("trouble", ["water", "blow", "poison", "life"])
def test_even_the_capital_letter_stops_when_the_hero_needs_care(
    trouble: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules, state, goal = _to_altar()
    hero, start = state.player(), _x(state)
    hero.stats.update(hp=100.0, hp_max=100.0)
    if trouble == "life":
        hero.stats["hp"] = 34.0
    engine = _engine(state, rules)
    spend = engine._spend_turn

    def _turn(cost: int, *, asleep: bool = False) -> None:
        spend(cost, asleep=asleep)
        if _x(state) == start + 1:
            hero.stats["hp"] -= 5  # An ordinary wound is no reason.
            if trouble == "life":
                hero.stats["hp"] += 5
        if _x(state) == start + 3:
            if trouble == "water":
                hero.state["needs"] = {"food": 100.0, "water": 20.0, "sleep": 100.0}
            elif trouble == "poison":
                hero.statuses["poisoned"] = {"turns_left": 5}
            else:
                hero.stats["hp"] -= 30 if trouble == "blow" else 4

    monkeypatch.setattr(engine, "_spend_turn", _turn)
    engine.handle_player_key("G")
    assert _x(state) == start + 3, _texts(state)
    engine.handle_player_key("G")  # The player knows now, and may go on.
    assert _x(state) == goal


def test_it_says_so_without_a_quest_and_can_start_from_the_quest_list() -> None:
    rules, state, goal = _to_altar()
    _engine(state, rules, "g").handle_player_key("J")
    assert _x(state) == goal
    state.quests.clear()
    _engine(state, rules).handle_player_key("g")
    assert "no open quest" in state.messages[-1].text


def test_a_key_given_back_to_an_old_action_beats_the_new_default(tmp_path: Any) -> None:
    path = tmp_path / "keymap.json"
    path.write_text('{"pickup": ["g"]}')
    keys = Keymap.load(path)
    assert keys.resolve("g") == "pickup" and keys.resolve("G") == "quest_run"


def _drop_arrow(state: GameState, rdef: dict[str, Any], dx: int, dy: int = 0) -> int:
    template = next(t for t in rdef["item_templates"] if t["id"] == "iron_arrow")
    assert state.player().pos is not None
    level, x, y = state.player().pos
    return state.entities.create(
        "item", template["name"], "-", "white", pos=(level, x + dx, y + dy),
        template_id="iron_arrow", stats=dict(template.get("stats", {})),
    ).id


def _lies(state: GameState, item_id: int) -> bool:
    item = state.entities.get(item_id)
    return item is not None and item.pos is not None


@pytest.mark.parametrize("key", ["l", "L"])
def test_l_picks_up_everything_in_sight_and_says_so_when_nothing_is_left(key: str) -> None:
    rules, rdef, state = _arena()
    items = [_drop_arrow(state, rdef, 3), _drop_arrow(state, rdef, -2, 2)]
    engine = _engine(state, rules)
    assert engine.handle_player_key(key) == 0
    assert not any(_lies(state, i) for i in items)
    assert "Picked up" in state.messages[-1].text
    turn = state.turn
    engine.handle_player_key(key)
    assert state.turn == turn and "Picked up" not in state.messages[-1].text


@pytest.mark.parametrize("key", ["l", "L"])
@pytest.mark.parametrize("trouble", ["enemy", "water", "poison", "blow", "wound"])
def test_only_the_capital_letter_loots_on_past_enemies_but_not_past_harm(
    key: str, trouble: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules, rdef, state = _arena()
    hero, start = state.player(), _x(state)
    hero.stats.update(hp=100.0, hp_max=100.0)
    item = _drop_arrow(state, rdef, 8)
    engine = _engine(state, rules)
    spend = engine._spend_turn

    if trouble == "water":  # Thirsty from the third turn on.
        hero.state["needs"] = {"food": 100.0, "water": 30.25, "sleep": 100.0}

    def _turn(cost: int, *, asleep: bool = False) -> None:
        spend(cost, asleep=asleep)
        if _x(state) != start + 3:
            return
        if trouble == "enemy":
            _foe(state, rdef, -6).stats.update(speed=1.0)
            update_fov(state, rdef)
        elif trouble == "poison":
            hero.statuses["poisoned"] = {"turns_left": 5}
        elif trouble in ("blow", "wound"):
            hero.stats["hp"] -= 30 if trouble == "blow" else 5

    monkeypatch.setattr(engine, "_spend_turn", _turn)
    engine.handle_player_key(key)
    goes_on = key == "L" and trouble in ("enemy", "wound")
    assert _lies(state, item) is not goes_on, _texts(state)
    if not goes_on:
        assert _x(state) == start + 3
