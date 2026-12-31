"""The universal key: ``j`` or numpad 5 on the map, in look mode, and while aiming."""

from __future__ import annotations

import pytest
from tests.engine.test_ranged_ammo import _arena, _foe, _give, _Shots, _tpl

from udom.engine.entities import Entity
from udom.engine.game import GameEngine, GameState, update_fov
from udom.engine.interact import interactions
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.chat import pack_chat_context
from udom.gods.pantheon import gods_to_choose
from udom.ui.keymap import DEFAULT_KEYMAP, letter_row, menu_key, row_letter
from udom.ui.screen import BufferScreen
from udom.ui.views.altar import run_altar_menu


def _play(state: GameState, rules, *keys: str) -> tuple[GameEngine, _Shots]:
    screen = _Shots(list(keys))
    engine = GameEngine(state, rules, screen, settings={"gm_chat_pinned": False})
    update_fov(state, rules.define())
    return engine, screen


def _drop(state: GameState, rdef: dict, dx: int, tid: str = "short_sword") -> Entity:
    lid, x, y = state.player().pos
    return spawn_entity_from_template(state.entities, "item", _tpl(rdef, tid), lid, x + dx, y)


def _away(state: GameState, foe: Entity) -> int:
    _, x, y = state.player().pos
    return max(abs(foe.pos[1] - x), abs(foe.pos[2] - y))


@pytest.mark.parametrize("key", ["j", "5"])
def test_it_picks_up_and_waits_when_there_is_nothing(key: str) -> None:
    rules, rdef, state = _arena()
    sword = _drop(state, rdef, 0)
    engine, screen = _play(state, rules)
    assert engine.handle_player_key(key) > 0
    assert sword.id in state.player().inventory
    where = state.player().pos
    assert engine.handle_player_key(key) == 100
    assert state.player().pos == where and not screen.seen


def test_it_asks_when_there_are_several_things() -> None:
    rules, rdef, state = _arena()
    sword = _drop(state, rdef, 0)
    lid, x, y = state.player().pos
    state.current_level().set_tile(x, y, "altar")
    engine, screen = _play(state, rules, "ESC", "a")
    assert engine.handle_player_key("j") == 0 and sword.pos is not None
    assert "What do you do?" in screen.seen[0] and "Turn to the altar" in screen.seen[0]
    assert engine.handle_player_key("j") > 0 and sword.id in state.player().inventory
    assert pack_chat_context(state, rules)["interact_key_now"] == ["Turn to the altar"]


def test_look_mode_walks_to_a_spot_and_fetches_an_item() -> None:
    rules, rdef, state = _arena()
    lid, x, y = state.player().pos
    engine, screen = _play(state, rules, "c", "RIGHT", "RIGHT", "RIGHT", "j", "ESC")
    engine.handle_player_key("x")
    assert state.player().pos == (lid, x + 3, y)
    assert "[j] Go there" in screen.seen[4]

    sword = _drop(state, rdef, -3)
    engine, screen = _play(state, rules, "c", "LEFT", "LEFT", "LEFT", "5", "ESC")
    engine.handle_player_key("x")
    assert sword.id in state.player().inventory


def test_look_mode_walks_to_an_unexplored_spot() -> None:
    rules, _, state = _arena()
    level = state.current_level()
    lid, x, y = state.player().pos
    engine, _ = _play(state, rules, "c", *["RIGHT"] * 4, "j", "ESC")
    level.memory.clear()
    level.visible.clear()
    level.mark_visible({(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)})
    assert not level.is_remembered(x + 4, y)
    engine.handle_player_key("x")
    assert state.player().pos == (lid, x + 4, y)


def test_look_mode_goes_for_an_enemy_with_what_is_in_hand() -> None:
    rules, rdef, state = _arena()
    foe = _foe(state, rdef, 5)
    engine, _ = _play(state, rules, "c", *["RIGHT"] * 5, "j", "ESC", "ESC")
    engine.handle_player_key("x")
    assert _away(state, foe) <= 1
    assert any(foe.name in m.text for m in state.messages[-6:])

    rules, rdef, state = _arena()
    foe = _foe(state, rdef, 5)
    bow = _give(state, rdef, "short_bow")
    arrows = _give(state, rdef, "iron_arrow", 9)
    state.player().equipment = {"ranged": bow.id}
    engine, screen = _play(state, rules, "c", *["RIGHT"] * 5, "j")
    assert engine.handle_player_key("x") > 0
    assert arrows.qty == 8 and "Shoot" in screen.seen[6]


def test_look_mode_comes_within_reach_and_opens_the_aim() -> None:
    rules, rdef, state = _arena()
    bow = _give(state, rdef, "short_bow")
    bow.stats["range"] = 4
    arrows = _give(state, rdef, "iron_arrow", 9)
    state.player().equipment = {"ranged": bow.id}
    foe = _foe(state, rdef, 7)
    foe.stats["speed"] = 1.0
    engine, screen = _play(state, rules, "c", *["RIGHT"] * 7, "j", "j")
    engine.handle_player_key("x")
    assert "Go within reach" in screen.seen[8]
    assert f"Fire Short Bow (9 left) at {foe.name}" in screen.seen[9]
    assert arrows.qty == 8 and 1 < _away(state, foe) <= 4


def test_a_walk_stops_when_an_enemy_comes_into_view() -> None:
    rules, rdef, state = _arena()
    lid, x, y = state.player().pos
    level = state.current_level()
    for row in range(level.height):
        if row != y:
            level.set_tile(x + 2, row, "wall")
    level.set_tile(x + 2, y, "door_closed")
    foe = _foe(state, rdef, 5)
    engine, _ = _play(state, rules, "c", *["RIGHT"] * 7, "j", "ESC", "ESC")
    assert (foe.pos[1], foe.pos[2]) not in level.visible
    level.memory.update(level.index(x + dx, y) for dx in range(8))
    engine.handle_player_key("x")
    assert state.player().pos[1] < x + 7


def test_the_altar_menu_has_a_cursor() -> None:
    rules, rdef, state = _arena()
    state.pantheon = [{"id": f"g{i}", "name": f"God {i}", "domain": "war"} for i in range(4)]
    god = state.pantheon[0]
    other = gods_to_choose(state.pantheon, god["id"])[1][1]["id"]
    menu = BufferScreen(80, 25, keys=["m", "m", "m", "j", "DOWN", "ENTER"])
    assert run_altar_menu(menu, state, rdef, god) == ("convert", other)


def test_menu_letters_never_stand_for_a_row() -> None:
    assert [menu_key(k) for k in "umhkj5"] == ["UP", "DOWN", "LEFT", "RIGHT", "ENTER", "ENTER"]
    assert all(letter_row(k) is None for k in "umhkj")
    assert letter_row(row_letter(7)) == 7
    gone = {"T", "P", "D", "f", "<", ">"}
    assert not gone & {key for keys in DEFAULT_KEYMAP.values() for key in keys}


def test_on_an_item_page_it_does_the_obvious_thing() -> None:
    rules, rdef, state = _arena()
    hero = state.player()
    for tid, used in (("short_sword", False), ("healing_potion", True), ("iron_arrow", False)):
        hero.inventory, hero.equipment = [], {}
        item = _give(state, rdef, tid)
        engine, screen = _play(state, rules, "ENTER", "j", "ESC", "ESC")
        cost = engine.handle_player_key("b")
        if tid == "iron_arrow" and not cost:
            continue
        assert cost > 0 and "/j]" in "".join(screen.seen)
        assert (item.id not in hero.inventory) if used else (item.id in hero.equipment.values())


def test_what_a_quest_needs_comes_first() -> None:
    rules, rdef, state = _arena()
    lid, x, y = state.player().pos
    ivor = state.entities.create("actor", "Ivor", "t", "magenta", pos=(lid, x + 1, y))
    ivor.faction = "peaceful"
    ivor.tags = ["merchant"]
    _drop(state, rdef, 0, "healing_potion")
    sword = _drop(state, rdef, 0)

    def labels() -> list[str]:
        return [what.label for what in interactions(state, rdef)]

    plain = labels()
    assert plain[0].startswith("Pick up") and plain[1:] == ["Trade with Ivor", "Talk to Ivor"]

    hunt = {"kind": "hunt", "status": "open", "to_id": ivor.id, "kills": 4, "target_count": 5}
    state.quests = [hunt]
    assert labels() == ["Talk to Ivor (about your quest)", *plain[:2]]
    hunt["kills"] = 5
    assert labels() == ["Talk to Ivor (finish your quest)", *plain[:2]]
    hunt["status"] = "done"
    assert labels() == plain

    gift = {"kind": "sacrifice", "status": "open", "to_id": ivor.id, "template": "short_sword"}
    gift.update(altar_level=lid, altar_pos=[x, y])
    state.player().inventory, state.player().equipment = [], {}
    state.quests = [gift]
    state.current_level().set_tile(x, y, "altar")
    found = interactions(state, rdef)
    assert [what.kind for what in found] == ["pickup", "pray", "trade", "talk"]
    assert found[0].target == sword.id
    assert all(what.label.endswith("(for your quest)") for what in found[:2])

    state.current_level().set_tile(x, y - 1, "door_locked")
    state.quests = [
        {"kind": "rescue", "status": "open", "cell_level": lid, "cell_door": [x, y - 1]}
    ]
    assert interactions(state, rdef)[0].kind in ("pick", "kick")
