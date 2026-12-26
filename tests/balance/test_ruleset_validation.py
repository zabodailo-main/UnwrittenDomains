"""Tests for ruleset balance validation and overpowered/lethal declarative law detection."""

from __future__ import annotations

import shutil
from pathlib import Path

from udom.balance.metrics import validate_ruleset_balance
from udom.rules.laws import write_law_json

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"


def _copy_stock_laws(dest: Path) -> Path:
    (dest / "laws").mkdir(parents=True)
    for jf in (STOCK_DIR / "laws").glob("law_*.json"):
        shutil.copy2(jf, dest / "laws" / jf.name)
    return dest


def test_lethal_overpowered_law_is_flagged_by_validator(tmp_path: Path) -> None:
    patched = _copy_stock_laws(tmp_path / "lethal_rules")
    write_law_json(
        patched / "laws",
        {
            "id": "doom",
            "title": "Law of Instant Doom",
            "text": "Every foe strikes with lethal finality.",
            "mechanics": "Hostiles deal +500 damage on melee hits.",
            "god": None,
            "great": False,
            "rules": [
                {
                    "hook": "melee",
                    "priority": 90,
                    "when": {"actor_lacks_tag": "player"},
                    "effect": {
                        "type": "damage",
                        "who": "target",
                        "amount": 500,
                        "kind": "physical",
                    },
                }
            ],
        },
    )
    report = validate_ruleset_balance(patched, samples_per_pair=2, target_danger=5)
    assert not report.ok
    assert any("survival" in f for f in report.failures)


def test_godmode_law_is_flagged_by_validator(tmp_path: Path) -> None:
    patched = _copy_stock_laws(tmp_path / "godmode_rules")
    write_law_json(
        patched / "laws",
        {
            "id": "godmode",
            "title": "Law of Invincibility",
            "text": "The hero cannot fall.",
            "mechanics": "Player deals +500 damage and heals 100 each turn.",
            "god": None,
            "great": False,
            "rules": [
                {
                    "hook": "melee",
                    "priority": 90,
                    "when": {"actor_has_tag": "player"},
                    "effect": {
                        "type": "damage",
                        "who": "target",
                        "amount": 500,
                        "kind": "physical",
                    },
                },
                {
                    "hook": "on_turn",
                    "priority": 90,
                    "when": {"actor_has_tag": "player"},
                    "effect": {"type": "heal", "who": "actor", "amount": 100, "stat": "hp"},
                },
            ],
        },
    )
    report = validate_ruleset_balance(patched, samples_per_pair=2, target_danger=5)
    assert not report.ok
    assert any("survival" in f for f in report.failures)
