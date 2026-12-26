"""Tests for AI entity template validation and power-band tuning."""

from __future__ import annotations

from udom.gen.validators.entity import accept_or_tune_entity, validate_entity_template
from udom.rules.client import STOCK_DIR, InProcessRules


def test_entity_template_validation() -> None:
    rdef = InProcessRules().define()
    ok_item, errs = validate_entity_template(
        {
            "id": "salt_blade",
            "name": "Salt Blade",
            "glyph": "/",
            "color": "cyan",
            "slot": "main_hand",
        },
        "item",
        rdef,
    )
    assert ok_item and not errs

    bad_item, errs2 = validate_entity_template(
        {"id": "x", "name": "Bad", "glyph": "//", "color": "red", "slot": "tentacle"},
        "item",
        rdef,
    )
    assert not bad_item
    assert any("glyph" in e for e in errs2)
    assert any("slot" in e for e in errs2)

    bad_mon, errs3 = validate_entity_template(
        {"id": "m", "name": "Dead", "glyph": "z", "color": "green", "stats": {"hp": 0}},
        "monster",
        rdef,
    )
    assert not bad_mon and any("hp" in e for e in errs3)


def test_accept_or_tune_custom_and_stock_entities() -> None:
    rdef = InProcessRules().define()
    res_item = accept_or_tune_entity(
        {"id": "ash_ring", "name": "Ash Ring", "glyph": "=", "color": "grey", "slot": "ring_l"},
        "item",
        STOCK_DIR,
        rdef,
        allow_stock_inprocess=True,
    )
    assert res_item.ok

    res_custom_mon = accept_or_tune_entity(
        {
            "id": "new_bog",
            "name": "Bog Stalker",
            "glyph": "b",
            "color": "green",
            "stats": {"hp": 12},
        },
        "monster",
        STOCK_DIR,
        rdef,
        allow_stock_inprocess=True,
    )
    assert res_custom_mon.ok
