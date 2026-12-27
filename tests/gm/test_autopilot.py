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
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.autopilot import Order, order_from_ai, parse_order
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
    assert _say(engine, "go to the stairs") == "Here we are. What next?"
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
    assert len(provider.requests) == 1
    assert f'"id": {axe.id}' in provider.requests[0].prompt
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
