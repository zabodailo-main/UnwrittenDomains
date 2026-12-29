"""Tests for one-handed and two-handed weapons as decided by the model."""

from __future__ import annotations

from typing import Any

from udom.ai.provider import AIResponse
from udom.engine.actions import equip
from udom.engine.game import GameEngine, new_game
from udom.engine.items import item_hands
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.weapon_hands import WeaponHands
from udom.rules.client import InProcessRules
from udom.rules.content import clean_content
from udom.ui.screen import BufferScreen


class _Provider:
    def __init__(self, data: Any) -> None:
        self.data = data
        self.prompts: list[str] = []

    async def generate(self, req: Any) -> AIResponse:
        self.prompts.append(req.prompt)
        return AIResponse(data=self.data, raw="", model="m", latency_s=0.0)


def _themed_rules(items: dict[str, Any]) -> InProcessRules:
    rules = InProcessRules()
    rules.content = {"tech_era": "scifi", "items": items}
    rules._define_cache = None
    return rules


def _hands(rules: InProcessRules, tid: str) -> int:
    rdef = rules.define()
    return item_hands(next(t for t in rdef["item_templates"] if t["id"] == tid), rdef)


def test_content_pack_keeps_only_valid_hands() -> None:
    base = InProcessRules().define()

    def _look(name: str, hands: Any) -> dict[str, Any]:
        return {"name": name, "desc": "A thing.", "color": "red", "glyph": "/", "hands": hands}

    raw = {
        "items": {
            "short_sword": _look("Arc Blade", 2),
            "sling": _look("Dart Rifle", 2),
            "dagger": _look("Shiv", True),
            "ration": _look("Paste", 1),
        }
    }
    items = clean_content(raw, base)["items"]
    # Fighters start with this sword beside a shield, so it has to fit in one hand.
    assert {i: e.get("hands") for i, e in items.items()} == {
        "short_sword": 1,
        "sling": 2,
        "dagger": None,
        "ration": None,
    }


def test_older_world_asks_once_and_saves_the_answer() -> None:
    rules = _themed_rules({"sling": {"name": "Dart Rifle", "hands": 2}})
    state = new_game(rules, seed=3, class_id="fighter")
    player = state.player()
    reply = {"weapons": [{"id": "short_bow", "hands": 1}, {"id": "dagger", "hands": 7}]}
    provider = _Provider(reply)
    asker = WeaponHands(provider)

    state.offline_mode = True
    asker.ensure_started(state, rules)
    assert asker.thread is None
    state.offline_mode = False
    asker.ensure_started(state, rules)
    assert asker.thread is not None
    asker.thread.join()
    assert "short_bow: " in provider.prompts[0] and "sling: " not in provider.prompts[0]
    assert asker.collect(state) and not asker.collect(state)

    # The next session uses the saved answer, with stock values for what it left out or got wrong.
    again = _themed_rules(rules.content["items"])
    engine = GameEngine(state, again, BufferScreen(120, 40))
    ids = ("short_bow", "dagger", "battle_axe", "sling")
    assert [_hands(again, t) for t in ids] == [1, 1, 2, 2]
    later = WeaponHands(provider)
    later.ensure_started(state, again)
    assert later.thread is None and len(provider.prompts) == 1

    # A weapon that turns out to need both hands takes the shield off, and the hero is told.
    dagger = next(t for t in again.define()["item_templates"] if t["id"] == "dagger")
    item = spawn_entity_from_template(state.entities, "item", dagger, "x", 0, 0)
    item.pos = None
    player.inventory.append(item.id)
    equip(state, player.id, item.id, again.define(), rules=again)
    assert "off_hand" in player.equipment
    state.world_concept["weapon_hands"]["dagger"] = 2
    engine._settle_hands()
    assert "off_hand" not in player.equipment
    assert "leaves no hand free" in state.messages[-1].text


def test_failed_answer_is_not_saved() -> None:
    rules = _themed_rules({})
    state = new_game(rules, seed=3, class_id="fighter")
    state.offline_mode = False
    asker = WeaponHands(_Provider({"weapons": "none"}))
    asker.ensure_started(state, rules)
    assert asker.thread is not None
    asker.thread.join()
    assert not asker.collect(state)
    assert "weapon_hands" not in state.world_concept
