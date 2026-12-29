"""Tests for ADOM-style two-slot ranged/ammo mechanics, stacking, economy, and tech eras."""

from __future__ import annotations

from udom.engine.actions import equip, fire_equipped_ranged, pickup, throw_or_shoot
from udom.engine.entities import Entity
from udom.engine.game import new_game, update_fov
from udom.engine.items import (
    ammo_type_label,
    find_matching_ammo,
    is_expended_ammo,
    is_launcher,
    item_ammo_type,
    item_qty,
    migrate_ranged_slots,
    player_carried_ammo_types,
    total_matching_ammo,
)
from udom.engine.loot import ammo_bundle_qty, roll_ammo_template
from udom.engine.rng import Rng
from udom.engine.save import deserialize_state, serialize_state
from udom.engine.trade import _restock, buy, buy_price
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.client import InProcessRules
from udom.rules.content import _item_role, infer_tech_era


def _tpl(rdef: dict, tid: str) -> dict:
    return next(t for t in rdef["item_templates"] if t["id"] == tid)


def test_entity_qty_serialization_and_legacy_slot_migration() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=11, class_id="archer")
    player = state.player()

    # Archer starts with both ranged bow and a full stack of 24 arrows equipped.
    eq_r = state.entities.get(player.equipment.get("ranged", -1))
    eq_m = state.entities.get(player.equipment.get("missile", -1))
    assert eq_r is not None and eq_r.template_id == "short_bow"
    assert eq_m is not None and eq_m.template_id == "iron_arrow"
    assert item_qty(eq_m) == 24

    # Default qty=1 omits 'qty' from to_dict(); qty>1 preserves across save/load.
    single = Entity(id=999, kind="item", name="Dagger", glyph="/", color="white")
    assert "qty" not in single.to_dict()
    assert Entity.from_dict(single.to_dict()).qty == 1

    restored = deserialize_state(serialize_state(state))
    rm = restored.entities.get(restored.player().equipment["missile"])
    assert rm is not None and rm.qty == 24

    # Legacy save with bow stored in 'missile' migrates to 'ranged'.
    player.equipment.pop("ranged", None)
    player.equipment["missile"] = eq_r.id
    migrate_ranged_slots(player, state.entities, rdef)
    assert player.equipment["ranged"] == eq_r.id
    assert "missile" not in player.equipment


def test_pickup_merge_two_slot_fire_combined_math_and_dry_fire() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=21, class_id="archer")
    player = state.player()
    assert player.pos is not None
    lid, px, py = player.pos

    # Clear ground and spawn 12 matching arrows; pickup merges into the 24-stack -> 36.
    arrow_tpl = _tpl(rdef, "iron_arrow")
    extra = spawn_entity_from_template(state.entities, "item", arrow_tpl, lid, px, py)
    extra.qty = 12
    assert pickup(state, player.id, extra.id, rules_def=rdef).ok
    assert total_matching_ammo(player, "arrow_ammo", state.entities, rdef) == 36

    # Equip a second launcher (heavy crossbow) + bolts; verify multi-ammo tracking.
    xbow = spawn_entity_from_template(
        state.entities, "item", _tpl(rdef, "heavy_crossbow"), lid, 0, 0
    )
    xbow.pos = None
    bolts = spawn_entity_from_template(state.entities, "item", _tpl(rdef, "steel_bolt"), lid, 0, 0)
    bolts.pos = None
    bolts.qty = 2
    player.inventory.extend([xbow.id, bolts.id])

    assert set(player_carried_ammo_types(state, rdef)) == {"arrow_ammo", "bolt_ammo"}

    # Switching to crossbow auto-draws bolts even though arrows sit in 'missile'.
    assert equip(state, player.id, xbow.id, rdef, rules=rules).ok
    assert find_matching_ammo(player, xbow, state.entities, rdef).id == bolts.id

    # Spawn target in clear LOS and fire crossbow: combined wpn+ammo math logged.
    foe = spawn_entity_from_template(
        state.entities, "actor", rdef["monster_templates"][0], lid, px + 1, py
    )
    foe.stats["hp"] = foe.stats["hp_max"] = 200.0
    foe.ai = None
    update_fov(state, rdef)

    res = fire_equipped_ranged(state, player.id, (px + 1, py), rules)
    assert res.ok
    assert total_matching_ammo(player, "bolt_ammo", state.entities, rdef) == 1
    assert any("wpn+ammo" in m.text for m in state.messages if m.importance == "math")

    # Spend the last bolt, then verify dry-fire is blocked with clear message.
    res2 = throw_or_shoot(state, player.id, xbow.id, (px + 1, py), rules)
    assert res2.ok
    assert total_matching_ammo(player, "bolt_ammo", state.entities, rdef) == 0

    res3 = fire_equipped_ranged(state, player.id, (px + 1, py), rules)
    assert not res3.ok and res3.reason == "no ammo"
    assert any("Out of" in m.text and "Heavy Crossbow" in m.text for m in state.messages)


def test_expended_ammo_has_zero_recovery_in_modern_scifi_and_guns() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    shot_tpl = _tpl(rdef, "heavy_shot")
    assert is_expended_ammo(shot_tpl, rdef) is True

    scifi_def = {**rdef, "tech_era": "scifi"}
    arrow_tpl = _tpl(rdef, "iron_arrow")
    knife_tpl = _tpl(rdef, "throwing_knife")
    assert is_expended_ammo(arrow_tpl, scifi_def) is True
    assert is_expended_ammo(knife_tpl, scifi_def) is False

    # Shooting expended ammo at empty ground never drops a recoverable copy.
    state = new_game(rules, seed=33, class_id="fighter")
    player = state.player()
    lid, px, py = player.pos
    cannon = spawn_entity_from_template(
        state.entities, "item", _tpl(rdef, "hand_cannon"), lid, 0, 0
    )
    cannon.pos = None
    shot = spawn_entity_from_template(state.entities, "item", shot_tpl, lid, 0, 0)
    shot.pos = None
    shot.qty = 3
    player.inventory.extend([cannon.id, shot.id])
    equip(state, player.id, cannon.id, rdef, rules=rules)

    assert fire_equipped_ranged(state, player.id, (px + 1, py), rules).ok
    assert shot.qty == 2
    assert not [
        e for e in state.entities.at(lid, px + 1, py, kind="item") if e.template_id == "heavy_shot"
    ]


def test_multi_weapon_biased_loot_and_guaranteed_merchant_bundles() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=44, class_id="archer")
    player = state.player()
    lid, px, py = player.pos
    xbow = spawn_entity_from_template(
        state.entities, "item", _tpl(rdef, "heavy_crossbow"), lid, 0, 0
    )
    xbow.pos = None
    player.inventory.append(xbow.id)

    rng = Rng(123)
    seen_types = {
        item_ammo_type(
            roll_ammo_template(rdef, rng, 5, ["arrow_ammo", "bolt_ammo"]), rdef
        )
        for _ in range(40)
    }
    assert "arrow_ammo" in seen_types and "bolt_ammo" in seen_types
    assert ammo_bundle_qty(_tpl(rdef, "heavy_shot"), Rng(7), "modern") >= 10

    merchant = state.entities.create(
        "actor", "Merchant", "t", "magenta", pos=(lid, px + 1, py), tags={"merchant", "peaceful"}
    )
    _restock(state, merchant, 2, rdef)
    m_types = {
        item_ammo_type(state.entities.get(iid), rdef)
        for iid in merchant.inventory
        if state.entities.get(iid) is not None
    }
    assert "arrow_ammo" in m_types and "bolt_ammo" in m_types

    # Buying an ammo bundle scales price by qty and merges into player's stack.
    arrow_stock = next(
        state.entities.get(iid)
        for iid in merchant.inventory
        if state.entities.get(iid) is not None
        and state.entities.get(iid).template_id == "iron_arrow"
    )
    assert arrow_stock.qty >= 12
    before_qty = total_matching_ammo(player, "arrow_ammo", state.entities, rdef)
    player.stats["gold"] = 5000.0
    cost = buy_price(state, arrow_stock, rules)
    assert cost >= arrow_stock.qty
    bought_qty = arrow_stock.qty
    buy(state, merchant, arrow_stock.id, rules)
    assert total_matching_ammo(player, "arrow_ammo", state.entities, rdef) == (
        before_qty + bought_qty
    )


def test_tech_era_inference_and_era_appropriate_item_roles() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    assert infer_tech_era({"name": "Voyage of Odysseus"}, "Ancient Greece") == "ancient"
    assert infer_tech_era({"name": "Gilgamesh Gates"}, "Bronze Age") == "ancient"
    assert infer_tech_era({"name": "Soot & Steel"}, "1920s gangster city") == "modern"
    assert infer_tech_era({"name": "The Radium Frontier"}, "sci-fi bunker") == "scifi"
    assert infer_tech_era({"name": "Iron Crown"}, "knights and dragons") == "medieval"
    assert infer_tech_era({"tech_era": "blackpowder"}, "anything") == "blackpowder"

    bow = _tpl(rdef, "short_bow")
    sling = _tpl(rdef, "sling")
    cannon = _tpl(rdef, "hand_cannon")
    assert is_launcher(bow, rdef)
    assert ammo_type_label("arrow_ammo", rdef) == "Iron Arrows"

    assert "recurve bow" in _item_role(bow, "ancient").lower()
    assert "sling" in _item_role(sling, "ancient").lower()
    assert "pistol" in _item_role(bow, "modern").lower()
    assert "shotgun" in _item_role(cannon, "modern").lower()
    assert "rail" in _item_role(_tpl(rdef, "heavy_crossbow"), "scifi").lower()
    assert "flintlock" in _item_role(bow, "blackpowder").lower()
