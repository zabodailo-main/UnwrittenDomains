"""The quest screen, and the glitter on the map that leads to the current quest."""

from __future__ import annotations

from typing import Any

import pytest
from tests.gm.test_quests import _beside, _give, _in_town, _stand_at

from udom.engine.entities import Entity
from udom.engine.game import GameEngine, GameState
from udom.engine.save import deserialize_state, serialize_state
from udom.gm import quests
from udom.rules.client import InProcessRules
from udom.ui import quest_marker
from udom.ui.quest_marker import marker_tile
from udom.ui.screen import BufferScreen
from udom.ui.views.map import render_map
from udom.ui.views.quest_log import render_quest_log

RULES = InProcessRules()


def _on_quest() -> tuple[GameState, Entity, dict[str, Any]]:
    state, npc = _in_town()
    _beside(state, npc)
    quest = quests.offer(state, npc, RULES.define(), kind="deliver")
    assert quest is not None and quest["source"] is not None
    return state, npc, quest


def _draw(state: GameState, width: int = 80, height: int = 25) -> tuple[BufferScreen, Any]:
    screen = BufferScreen(width, height)
    render_map(screen, state, RULES.define(), top=0, view_height=height, view_width=width)
    return screen, screen.quest_marker


@pytest.mark.parametrize(
    ("goal", "away", "tile"),
    [
        ((7, 3), False, (7, 3)),
        ((7, 3), True, (9, 1)),
        ((105, 5), True, (9, 5)),
        ((-95, 105), True, (0, 9)),
        ((5, -40), False, (5, 0)),
    ],
)
def test_the_glitter_stands_on_the_goal_or_where_the_way_leaves_the_map(
    goal: tuple[int, int], away: bool, tile: tuple[int, int]
) -> None:
    x, y = marker_tile((5, 5), goal, away, (0, 0, 10, 10))
    assert abs(x - tile[0]) <= 1 and abs(y - tile[1]) <= 1
    if away or not (0 <= goal[0] < 10 and 0 <= goal[1] < 10):
        assert x in (0, 9) or y in (0, 9)


def test_the_glitter_leads_to_the_dungeon_then_to_the_person() -> None:
    state, _, quest = _on_quest()
    source = quest["source"]
    # In a town, the goal is outside: some tile of the border.
    town = state.current_level()
    screen, marker = _draw(state)
    assert quests.pointer(state)[1]
    assert marker.x in (0, town.width - 1) or marker.y in (0, town.height - 1)

    # On the map with the dungeon, its exact place, although nobody has seen it yet.
    outside = state.levels[source["map"]]
    dungeon = tuple(source["pos"])
    outside.visible = set()
    _stand_at(state, outside.id, 1, 1)
    assert quests.pointer(state) == (dungeon, False)
    screen, marker = _draw(state, 100, 40)
    cell = screen._cells[marker.y][marker.x]
    assert (marker.x, marker.y) == dungeon and cell.bold and cell.ch.strip()
    assert marker.under is None

    # With the item: the person, also in the dark.
    _give(state, quest)
    person = state.entities.require(quest["to_id"])
    lid, x, y = person.pos or ("", 0, 0)
    _beside(state, person)
    assert quests.pointer(state) == ((x, y), False)

    quests.drop(state, str(quest["id"]))
    assert quests.pointer(state) is None and _draw(state)[1] is None


def test_in_a_dungeon_it_shows_the_item_and_then_the_way_up() -> None:
    from udom.engine.level import provide_location_level

    state, _, quest = _on_quest()
    source = quest["source"]
    outside = state.levels[source["map"]]
    ex = outside.exit_at(*source["pos"])
    assert ex is not None
    entered = provide_location_level(state, outside, ex, RULES.define())
    assert entered is not None
    # From outside, the entrance leads to the item.
    _stand_at(state, outside.id, 1, 1)
    assert quests.pointer(state) == (tuple(source["pos"]), False)
    _stand_at(state, *entered)
    item = next(
        e
        for e in state.entities.items_on(entered[0])
        if e.template_id == quest["template"]
    )
    assert item.pos is not None
    assert quests.pointer(state) == (item.pos[1:], False)

    state.entities.remove(item.id)
    _give(state, quest)
    up = next(e for e in state.current_level().exits if e["kind"] == "up")
    assert quests.pointer(state) == (tuple(up["pos"]), False)


def test_the_glitter_takes_turns_with_what_it_covers(monkeypatch: pytest.MonkeyPatch) -> None:
    state, _, quest = _on_quest()
    _give(state, quest)
    person = state.entities.require(quest["to_id"])
    _beside(state, person)
    assert person.pos is not None
    state.current_level().visible = {person.pos[1:]}
    shown = []
    for tick in range(4):
        monkeypatch.setattr(quest_marker, "glitter_frame_index", lambda _s, t=tick: t)
        screen, marker = _draw(state)
        shown.append(screen._cells[marker.y][marker.x].ch)
    assert shown[3] == person.glyph and shown[0] != person.glyph


def test_the_key_shows_quests_and_chooses_the_current_one() -> None:
    state, npc, first = _on_quest()
    second = dict(first, id=2, item="Second Thing", template="second")
    state.quests.append(second)
    assert quests.current_quest(state) is second
    screen = BufferScreen(100, 30, keys=["1", "ESC"])
    turn = state.turn
    engine = GameEngine(state, RULES, screen)
    assert engine.handle_player_key("J") == 0 and state.turn == turn
    text = screen.render_text()
    assert ">1. Bring" in text and first["to"] in text and "Second Thing" in text
    assert "north" in text or "south" in text or "east" in text or "west" in text
    assert quests.current_quest(state) is first
    again = deserialize_state(serialize_state(state))
    assert quests.current_quest(again)["id"] == 1  # type: ignore[index]

    for quest in (first, second):
        quest["status"] = "dropped"
    render_quest_log(screen, state)
    assert "No open quests" in screen.render_text()


def test_the_glitter_moves_while_the_game_waits_without_redrawing_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, _, _ = _on_quest()
    state.offline_mode = True
    frames = iter(range(1000))
    monkeypatch.setattr(quest_marker, "glitter_frame_index", lambda _s: next(frames))

    class _Live(BufferScreen):
        supports_animation = True

        def __init__(self) -> None:
            super().__init__(120, 40)
            self.seen: list[tuple[str, str]] = []

        def poll_key(self, timeout_ms: int = 0) -> str | None:
            assert self.quest_marker is not None
            cell = self._cells[self.quest_marker.y][self.quest_marker.x]
            self.seen.append((cell.ch, cell.color))
            return "x" if len(self.seen) > 5 else None

    screen = _Live()
    engine = GameEngine(state, RULES, screen)
    engine.settings["gm_chat_pinned"] = False
    engine.settings["theme"] = "classic"
    engine.render()
    ticks = engine._hud_tick
    assert engine._next_key() == "x"
    assert len(set(screen.seen)) > 1 and engine._hud_tick == ticks


def test_marker_finds_deeper_floors_pulses_on_hero_and_falls_back_to_merchants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from udom.engine.level import provide_location_level
    from udom.engine.loot import _drop

    state, _, quest = _on_quest()
    quest["source"] = None
    # Enter every dungeon entrance on the overworld so no unentered D1 remains.
    entrances = list(quests._entrances(state, "dungeon"))
    assert entrances
    for ow_lvl, ex, _ in entrances:
        entered = provide_location_level(state, ow_lvl, ex, RULES.define())
        assert entered is not None
        # Remove any planted quest item so fallback logic is exercised.
        for e in list(state.entities.items_on(entered[0])):
            if e.template_id == quest["template"]:
                state.entities.remove(e.id)

    # Also generate D2 for the first dungeon so the hero on D1 must point to D1's down stairs.
    ow_lvl, first_ex, _ = entrances[0]
    d1_id = str(first_ex["to_level"])
    d1 = state.levels[d1_id]
    down_d1 = next(e for e in d1.exits if e.get("kind") == "down")
    d2_entered = provide_location_level(state, d1, down_d1, RULES.define())
    assert d2_entered is not None
    for e in list(state.entities.items_on(d2_entered[0])):
        if e.template_id == quest["template"]:
            state.entities.remove(e.id)

    # Pick first dungeon's entrance by standing right on it on the overworld.
    first_pos = (int(first_ex["pos"][0]), int(first_ex["pos"][1]))
    _stand_at(state, ow_lvl.id, *first_pos)
    assert quests.pointer(state) == (first_pos, False)

    # Standing directly on the goal tile creates an on_hero marker that shows '@' on tick 0
    # and pulses a glitter glyph on tick 2.
    monkeypatch.setattr(quest_marker, "glitter_frame_index", lambda _s: 0)
    scr0, marker0 = _draw(state, 100, 40)
    assert marker0 is not None and marker0.on_hero is True
    hero_cell = scr0._cells[marker0.y][marker0.x]
    assert (hero_cell.ch, hero_cell.color) == ("@", "cursor:white")  # Unlike any wall.

    monkeypatch.setattr(quest_marker, "glitter_frame_index", lambda _s: 2)
    scr2, marker2 = _draw(state, 100, 40)
    assert marker2 is not None and marker2.on_hero is True
    assert scr2._cells[marker2.y][marker2.x].ch != "@"

    # On D1 with D2 already generated, pointer leads to D1's stairs down to D2.
    _stand_at(state, d1_id, 1, 1)
    assert quests.pointer(state) == ((int(down_d1["pos"][0]), int(down_d1["pos"][1])), False)

    # Remove all unentered down exits and any existing merchant copies first.
    for lvl in state.levels.values():
        if lvl.kind == "dungeon":
            lvl.exits = [
                e
                for e in lvl.exits
                if not (e.get("kind") == "down" and e.get("to_level") not in state.levels)
            ]
    for actor in state.entities.all():
        if actor.kind == "actor" and "merchant" in actor.tags:
            actor.inventory = [
                iid
                for iid in actor.inventory
                if (inv := state.entities.get(iid)) is None
                or inv.template_id != quest["template"]
            ]
    assert quests.pointer(state) is None

    merchant = Entity(
        id=99999,
        kind="actor",
        template_id="merchant",
        name="Test Trader",
        glyph="t",
        color="magenta",
        pos=(ow_lvl.id, first_pos[0], first_pos[1]),
        faction="peaceful",
        tags={"npc", "peaceful", "merchant"},
    )
    state.entities.add(merchant)
    tpl = next(t for t in RULES.define()["item_templates"] if t["id"] == quest["template"])
    item = _drop(state, tpl, (ow_lvl.id, first_pos[0], first_pos[1]))
    item.pos = None
    merchant.inventory.append(item.id)
    _stand_at(state, ow_lvl.id, 1, 1)
    assert quests.pointer(state) == (first_pos, False)
