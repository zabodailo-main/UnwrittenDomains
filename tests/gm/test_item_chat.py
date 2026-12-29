"""Tests for the GM chat on an item's page."""

from __future__ import annotations

import contextlib
from typing import Any

import pytest

from udom.ai.provider import AIRequest, AIResponse
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, new_game
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.autopilot import parse_item_order
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.inventory import pack_ids

RULES = InProcessRules()
RDEF = RULES.define()


class _Provider:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.requests: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.requests.append(req)
        return AIResponse(data=self.data, raw="{}", model="m", latency_s=0.1, usage={})


def _engine(width: int = 200, provider: _Provider | None = None) -> GameEngine:
    state = new_game(RULES, seed=3, offline_mode=provider is None)
    for ent in list(state.entities.actors_on(state.current_level_id)):
        if ent.id != state.player().id:
            state.entities.remove(ent.id)
    settings = {"auto_illustrate_mentions": False}
    screen = BufferScreen(width, 45)
    return GameEngine(state, RULES, screen, settings=settings, ai_provider=provider)


def _give(engine: GameEngine, template: str) -> Entity:
    tpl = next(t for t in RDEF["item_templates"] if t["id"] == template)
    item = engine.state.entities.create(
        "item", tpl["name"], tpl["glyph"], "white", template_id=template,
        tags=set(tpl.get("tags", ())), stats=dict(tpl.get("stats", {})),
    )
    engine.state.player().inventory.append(item.id)
    return item


def _open(engine: GameEngine, item: Entity, *keys: str) -> str:
    """Open the item's page, press ``keys`` and return what is on the screen then."""
    row = pack_ids(engine.state, RDEF).index(item.id)
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    screen.push_keys(*["DOWN"] * row, "ENTER", *keys)
    with contextlib.suppress(EOFError):  # no more keys to read
        engine._run_inventory()
    return screen.render_text()


@pytest.mark.parametrize("width", [80, 154, 200])
def test_letters_and_digits_are_text_while_the_chat_is_focused(width: int) -> None:
    engine = _engine(width)
    potion = _give(engine, "healing_potion")
    page = _open(engine, potion, "/", *"quote 5")
    assert "> quote 5" in page and potion.name in page
    assert potion.id in engine.state.player().inventory
    # ESC clears the line, then leaves the chat, and the keys act on the item again.
    engine.screen = BufferScreen(width, 45)
    _open(engine, potion, "/", "x", "ESC", "ESC", "d")
    assert potion.id not in engine.state.player().inventory


def test_the_gm_is_told_which_item_is_open_and_draws_nothing() -> None:
    provider = _Provider({"reply": "Keep it.", "illustration": "a potion"})
    engine = _engine(provider=provider)
    potion = _give(engine, "healing_potion")
    asked: list[Any] = []
    engine.illustrator.request = lambda *a, **k: asked.append(a)  # type: ignore[method-assign]
    page = _open(engine, potion, "/", *"should I keep it?", "ENTER")
    prompt = next(r.prompt for r in provider.requests if r.kind == "gm_chat")
    assert f"item_id {potion.id}" in prompt and '"open_item"' in prompt
    assert "GM: Keep it." in page and "[ESC] back to the item" in page
    assert not asked


def test_typed_orders_mean_the_open_item() -> None:
    engine = _engine()
    state = engine.state
    sword, potion = _give(engine, "short_sword"), _give(engine, "healing_potion")

    def parse(text: str, item: Entity) -> tuple[str, int | None] | None:
        order = parse_item_order(state, RDEF, text, item)
        return (order.kind, order.item_id) if order else None

    for text in ("equip it", "put it on", "wield this", "equip the short sword"):
        assert parse(text, sword) == ("equip", sword.id), text
    for text in ("drop it", "put it down", "drop"):
        assert parse(text, sword) == ("drop", sword.id), text
    for text in ("use it", "drink it", "use"):
        assert parse(text, potion) == ("use", potion.id), text
    for text in ("equip it", "should I use it?", "drop the rope", "use it and sleep"):
        assert parse(text, potion) is None, text
    assert parse("take it off", sword) is None
    state.player().equipment["main_hand"] = sword.id
    assert parse("take it off", sword) == ("unequip", sword.id)


def test_the_page_goes_on_with_a_twin_and_closes_after_the_last_one() -> None:
    engine = _engine()
    engine.state.player().inventory.clear()
    first, second = _give(engine, "healing_potion"), _give(engine, "healing_potion")
    turn = engine.state.turn
    page = _open(engine, first, "/", *"use it", "ENTER")
    left = {first.id, second.id} & set(engine.state.player().inventory)
    assert len(left) == 1 and engine.state.turn == turn + 1
    assert "[ESC] back to the item" in page
    engine.screen = BufferScreen(200, 45)
    page = _open(engine, engine.state.entities.require(left.pop()), "/", *"use it", "ENTER")
    assert "[ESC] back to the item" not in page and "[ENTER] send" in page


def test_an_order_that_walks_shows_the_map() -> None:
    engine = _engine()
    potion = _give(engine, "healing_potion")
    page = _open(engine, potion, "/", *"explore", "ENTER")
    assert "[ESC] back to the item" not in page and "@" in page


def test_a_new_enemy_closes_the_page() -> None:
    engine = _engine()
    first = _give(engine, "healing_potion")
    _give(engine, "healing_potion")
    state = engine.state
    run = engine._run_autopilot

    def _ambush(order: Any, draw: Any) -> str:
        words = run(order, draw)
        tpl = next(t for t in RDEF["monster_templates"] if t["id"] == "cave_rat")
        pos = state.player().pos
        assert pos is not None
        spawn_entity_from_template(
            state.entities, "actor", tpl, state.current_level_id, pos[1] + 1, pos[2]
        )
        state.current_level().visible.add((pos[1] + 1, pos[2]))
        return words

    engine._run_autopilot = _ambush  # type: ignore[method-assign]
    assert "[ESC] back to the item" not in _open(engine, first, "/", *"use it", "ENTER")
