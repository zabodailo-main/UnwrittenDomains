"""Contract tests for the stock ruleset 'The Old Law' and broken-ruleset detection."""

from __future__ import annotations

from typing import Any

from udom.rules.client import InProcessRules
from udom.rules.contract import run_contract_suite


def test_stock_ruleset_contents_and_contract() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    display_stats = [
        s
        for s in rdef["stats"]
        if s["display"] == "value" and s["id"] not in ("level", "xp", "gold")
    ]
    assert len(display_stats) == 6
    assert len(rdef["races"]) == 4
    assert len(rdef["classes"]) == 4
    assert len(rdef["monster_templates"]) >= 25
    assert len(rdef["item_templates"]) >= 40
    assert len(rdef["statuses"]) == 8
    assert len(rules.laws_metadata()) == 6

    report = run_contract_suite(rules, fuzz_iters=150)
    assert report.ok, "Stock ruleset failed contract:\n" + "\n".join(report.failures)


def test_broken_ruleset_fails_contract() -> None:
    class BrokenRules:
        def define(self) -> dict[str, Any]:
            return {
                "stats": [{"id": "hp", "min": 0, "max": 100}],
                "life_stat": "missing_hp",
                "terrain": [],
                "damage_kinds": [],
                "statuses": [],
                "slots": [],
                "races": [{"id": "human"}],
                "classes": [{"id": "bad", "starting_kit": ["no_such_item"], "abilities": []}],
                "abilities": [],
                "skills": [],
                "item_templates": [],
                "monster_templates": [],
                "xp_table": [10, 5],
                "piety": {"min": -10, "max": 10},
            }

        def laws_metadata(self) -> list[dict[str, Any]]:
            return [{"id": "bad_law", "hooks": {"no_such_hook": 10}}]

        def create_character(self, race_id: str, class_id: str, rng: Any) -> dict[str, Any]:
            return {"stats": {"hp": 0}, "inventory": [], "state": {}, "abilities": []}

        def derive(self, e: Any) -> dict[str, Any]:
            return {}

        def speed(self, e: Any) -> int:
            return 0

        def melee(self, ctx: Any) -> list[dict[str, Any]]:
            return [{"op": "bogus"}]

        def ranged(self, ctx: Any) -> list[dict[str, Any]]:
            return []

        def ability(self, ctx: Any) -> list[dict[str, Any]]:
            return []

        def use_item(self, ctx: Any) -> list[dict[str, Any]]:
            return []

        def on_turn(self, ctx: Any) -> list[dict[str, Any]]:
            return []

        def on_kill(self, ctx: Any) -> list[dict[str, Any]]:
            return []

        def level_up(self, ctx: Any) -> list[dict[str, Any]]:
            return []

        def is_dead(self, e: Any) -> bool:
            return True

        def skill_check(self, ctx: Any) -> dict[str, Any]:
            return {"success": True, "margin": 0}

        def terrain_enter(self, ctx: Any) -> list[dict[str, Any]]:
            return []

        def price(self, ctx: Any) -> int:
            return 1

    report = run_contract_suite(BrokenRules(), fuzz_iters=5)
    assert not report.ok
    joined = "\n".join(report.failures)
    assert "life_stat" in joined
    assert "no_such_item" in joined
    assert "xp_table" in joined
    assert "no_such_hook" in joined
