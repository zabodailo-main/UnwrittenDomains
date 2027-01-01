"""Tests for ADOM-style two-slot ranged/ammo mechanics, stacking, economy, and tech eras."""

from __future__ import annotations

import pytest

from udom.engine.actions import (
    ActionResult,
    equip,
    move_or_bump,
    pickup,
    swap_weapon,
    throw_or_shoot,
)
from udom.engine.entities import Entity
from udom.engine.game import GameEngine, GameState, new_game, update_fov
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
from udom.engine.trade import buy, buy_price, restock
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.api import Ctx
from udom.rules.api import Rng as ApiRng
from udom.rules.client import InProcessRules, snapshot_entity
from udom.rules.content import _item_role, infer_tech_era
from udom.ui.screen import TILE_CURSOR, BufferScreen


def _tpl(rdef: dict, tid: str) -> dict:
    return next(t for t in rdef["item_templates"] if t["id"] == tid)


def test_entity_qty_serialization_and_legacy_slot_migration() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=11, class_id="archer")
    player = state.player()

    # Archer starts with the bow in hand and the arrows and the dagger in the pack.
    eq_r = state.entities.get(player.equipment.get("ranged", -1))
    eq_m = find_matching_ammo(player, eq_r, state.entities, rdef)
    assert not {"missile", "main_hand"} & set(player.equipment)
    assert eq_r is not None and eq_r.template_id == "short_bow"
    assert eq_m is not None and eq_m.template_id == "iron_arrow"
    assert item_qty(eq_m) == 24

    # Default qty=1 omits 'qty' from to_dict(); qty>1 preserves across save/load.
    single = Entity(id=999, kind="item", name="Dagger", glyph="/", color="white")
    assert "qty" not in single.to_dict()
    assert Entity.from_dict(single.to_dict()).qty == 1

    restored = deserialize_state(serialize_state(state))
    rm = restored.entities.get(eq_m.id)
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

    # Switching to crossbow auto-draws bolts and puts the bow away.
    assert equip(state, player.id, xbow.id, rdef, rules=rules).ok
    assert find_matching_ammo(player, xbow, state.entities, rdef).id == bolts.id

    # Spawn target in clear LOS and fire crossbow: combined wpn+ammo math logged.
    foe = spawn_entity_from_template(
        state.entities, "actor", rdef["monster_templates"][0], lid, px + 2, py
    )
    foe.stats["hp"] = foe.stats["hp_max"] = 200.0
    foe.ai = None
    update_fov(state, rdef)

    res = _fire_ready(state, (px + 2, py), rules)
    assert res.ok
    assert total_matching_ammo(player, "bolt_ammo", state.entities, rdef) == 1
    assert any("wpn+ammo" in m.text for m in state.messages if m.importance == "math")

    # Spend the last bolt, then verify dry-fire is blocked with clear message.
    res2 = throw_or_shoot(state, player.id, xbow.id, (px + 2, py), rules)
    assert res2.ok
    assert total_matching_ammo(player, "bolt_ammo", state.entities, rdef) == 0

    res3 = _fire_ready(state, (px + 2, py), rules)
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

    assert _fire_ready(state, (px + 1, py), rules).ok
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
    restock(state, merchant, 2, rdef)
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


def _fire_ready(state: GameState, pos: tuple[int, int], rules: InProcessRules) -> ActionResult:
    worn = state.player().equipment
    return throw_or_shoot(state, state.player_id, worn.get("ranged") or worn["missile"], pos, rules)


def _give(state: GameState, rdef: dict, tid: str, qty: int = 1) -> Entity:
    item = spawn_entity_from_template(state.entities, "item", _tpl(rdef, tid), "x", 0, 0)
    item.pos, item.qty = None, qty
    state.player().inventory.append(item.id)
    return item


def _foe(state: GameState, rdef: dict, dx: int) -> Entity:
    lid, px, py = state.player().pos
    foe = spawn_entity_from_template(
        state.entities, "actor", rdef["monster_templates"][0], lid, px + dx, py
    )
    foe.stats["hp"] = foe.stats["hp_max"] = 500.0
    return foe


def _worn(state: GameState) -> dict[str, str]:
    worn = state.player().equipment
    return {s: state.entities.require(i).template_id for s, i in worn.items() if s != "body"}


def test_one_weapon_in_hand_and_swap_brings_the_shield_back() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=33, class_id="fighter")
    pid = state.player_id
    sword_set = {"main_hand": "short_sword", "off_hand": "wooden_shield"}
    assert _worn(state) == sword_set

    # Without a ranged weapon there is nothing to swap to, and no time passes.
    assert swap_weapon(state, pid, rdef, rules=rules).cost == 0
    assert "no ranged weapon" in state.messages[-1].text

    _give(state, rdef, "hand_cannon")
    bow = _give(state, rdef, "short_bow")
    arrows = _give(state, rdef, "iron_arrow", 9)
    # The first swap prefers a weapon that has ammo.
    assert swap_weapon(state, pid, rdef, rules=rules).cost == 100
    assert _worn(state) == {"ranged": "short_bow"}
    assert swap_weapon(state, pid, rdef, rules=rules).cost == 100
    assert _worn(state) == sword_set

    # A two-handed weapon takes the shield off, and a shield takes that weapon away again.
    axe = _give(state, rdef, "battle_axe")
    equip(state, pid, axe.id, rdef, rules=rules)
    assert _worn(state) == {"main_hand": "battle_axe"}
    shield = next(
        i
        for i in state.player().inventory
        if state.entities.require(i).template_id == "wooden_shield"
    )
    equip(state, pid, shield, rdef, rules=rules)
    assert _worn(state) == {"off_hand": "wooden_shield"}
    assert "put away the Battle Axe" in state.messages[-1].text

    # A sling needs one hand, so the shield can stay.
    equip(state, pid, _give(state, rdef, "sling").id, rdef, rules=rules)
    assert _worn(state) == {"ranged": "sling", "off_hand": "wooden_shield"}

    # Ammo can be neither worn nor thrown, and a bow in the pack doesn't shoot.
    assert not equip(state, pid, arrows.id, rdef, rules=rules).ok
    lid, px, py = state.player().pos
    for item in (arrows, bow):
        assert not throw_or_shoot(state, pid, item.id, (px + 1, py), rules).ok
    assert arrows.qty == 9


def test_old_save_with_two_weapons_and_shield_is_put_in_order() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=33, class_id="fighter")
    player = state.player()
    bow = _give(state, rdef, "short_bow")
    player.equipment["ranged"] = bow.id
    player.equipment["missile"] = _give(state, rdef, "iron_arrow", 9).id
    assert migrate_ranged_slots(player, state.entities, rdef) == [bow]
    assert _worn(state) == {"main_hand": "short_sword", "off_hand": "wooden_shield"}
    # The bow is the one a swap takes up.
    swap_weapon(state, player.id, rdef, rules=rules)
    assert player.equipment["ranged"] == bow.id
    assert migrate_ranged_slots(player, state.entities, rdef) == []

    # Ammo that was ready picks the weapon if none was in hand.
    state = new_game(rules, seed=33, class_id="fighter")
    player = state.player()
    _give(state, rdef, "hand_cannon")
    _give(state, rdef, "heavy_shot", 9)
    _give(state, rdef, "short_bow")
    player.equipment["missile"] = _give(state, rdef, "iron_arrow", 9).id
    migrate_ranged_slots(player, state.entities, rdef)
    swap_weapon(state, player.id, rdef, rules=rules)
    assert _worn(state) == {"ranged": "short_bow"}


def test_clubbing_is_weak_and_shooting_up_close_is_hard() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=33, class_id="fighter")
    player = state.player()

    def _damage() -> tuple[float, float]:
        d = rules.derive(snapshot_entity(player, state.entities))
        return d["dmg_min"], d["dmg_max"]

    armed = _damage()
    player.equipment.pop("main_hand")
    fists = _damage()
    equip(state, player.id, _give(state, rdef, "short_bow").id, rdef, rules=rules)
    club = _damage()
    assert fists[0] <= club[0] < armed[0] and fists[1] < club[1] < armed[1]

    _give(state, rdef, "iron_arrow", 9)
    near, far = _foe(state, rdef, 1), _foe(state, rdef, 3)
    actor = snapshot_entity(player, state.entities)

    def _math(hook: str, foe: Entity) -> str:
        ctx = Ctx(
            rng=ApiRng(5),
            turn=1,
            actor=actor,
            target=snapshot_entity(foe, state.entities),
            weapon=actor.equipment["ranged"] if hook == "ranged" else None,
            item={"stats": {"dmg_min": 1, "dmg_max": 2}, "tags": ["ammo"]},
        )
        return " ".join(str(op) for op in getattr(rules, hook)(ctx))

    assert "-2 clubbing" in _math("melee", near)
    assert "-4 too close" in _math("ranged", near)
    assert "too close" not in _math("ranged", far)


def test_walking_into_an_enemy_draws_the_melee_set_for_a_turn() -> None:
    rules, rdef, state = _arena()
    pid = state.player_id
    foe = _foe(state, rdef, 1)
    foe.stats["hp"] = foe.stats["hp_max"] = 500
    sword_set = _worn(state)
    equip(state, pid, _give(state, rdef, "short_bow").id, rdef, rules=rules)

    res = move_or_bump(state, pid, 1, 0, rules)
    assert (res.ok, res.cost, _worn(state)) == (True, 100, sword_set)
    assert foe.stats["hp"] == 500, "Drawing the weapon is the whole turn"
    for _ in range(20):
        move_or_bump(state, pid, 1, 0, rules)
    assert foe.stats["hp"] < 500

    # Without a melee weapon the bow is the club.
    swap_weapon(state, pid, rdef, rules=rules)
    player = state.player()
    player.inventory = [
        i for i in player.inventory if state.entities.require(i).template_id != "short_sword"
    ]
    before = foe.stats["hp"]
    for _ in range(40):
        move_or_bump(state, pid, 1, 0, rules)
    assert _worn(state) == {"ranged": "short_bow"} and foe.stats["hp"] < before


class _Shots(BufferScreen):
    def __init__(self, keys: list[str], width: int = 100, height: int = 30) -> None:
        super().__init__(width, height, keys=keys)
        self.seen: list[str] = []

    def get_key(self) -> str:
        self.seen.append(self.render_text())
        return super().get_key()


def _arena() -> tuple[InProcessRules, dict, GameState]:
    """A fighter with a sword in hand, in an empty hall."""
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=33, class_id="fighter")
    level = state.current_level()
    for actor in list(state.entities.actors_on(level.id)):
        if actor.id != state.player_id:
            state.entities.remove(actor.id)
    floor = level.tile_at(*state.player().pos[1:])
    for y in range(1, level.height - 1):
        for x in range(1, level.width - 1):
            level.set_tile(x, y, floor)
    state.player().pos = (level.id, level.width // 2, level.height // 2)
    return rules, rdef, state


def test_t_swaps_to_the_bow_for_a_turn_and_enter_hits_the_closest_enemy() -> None:
    rules, rdef, state = _arena()
    _give(state, rdef, "short_bow")
    arrows = _give(state, rdef, "iron_arrow", 9)
    far, near = _foe(state, rdef, -6), _foe(state, rdef, 5)
    update_fov(state, rdef)
    for pinned, width in ((False, 100), (True, 160)):
        scr = _Shots(["ESC"], width)
        engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": pinned})
        turn, was = state.turn, near.pos
        # The swap is paid at once: the enemies have moved when the aim opens.
        assert engine.handle_player_key("t") == 0
        assert _worn(state) == {"ranged": "short_bow"}
        assert (state.turn, near.pos != was) == ((turn + 1, True) if not pinned else (turn, False))
        assert f"Fire Short Bow (9 left) at {near.name}" in scr.seen[0]
        assert "[ENTER/j] fire" in scr.seen[0] and "[Tab] next enemy" in scr.seen[0]
        assert "Game Master" in scr.seen[0], "The chat stays while aiming"

    turn = state.turn
    engine = GameEngine(state, rules, _Shots(["ENTER"]), settings={"gm_chat_pinned": False})
    assert engine.handle_player_key("t") == 100
    assert (arrows.qty, state.turn) == (8, turn)
    log = " ".join(m.text for m in state.messages[-4:])
    assert near.name in log
    # Tab goes on to the next enemy.
    far.name = "Far Foe"
    scr = _Shots(["\t", "ENTER"])
    GameEngine(state, rules, scr, settings={"gm_chat_pinned": False}).handle_player_key("t")
    assert "at Far Foe" in scr.seen[1] and arrows.qty == 7


def test_t_refuses_a_bad_shot_and_wastes_nothing() -> None:
    rules, rdef, state = _arena()
    bow = _give(state, rdef, "short_bow")

    def _press(*keys: str) -> tuple[int, list[str]]:
        update_fov(state, rdef)
        scr = _Shots(list(keys))
        engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": False})
        return engine.handle_player_key("t"), scr.seen

    # An empty bow stays in the pack.
    turn = state.turn
    foe = _foe(state, rdef, 4)
    assert _press() == (0, []) and "main_hand" in _worn(state)
    assert "Out of" in state.messages[-2].text and "nothing to shoot" in state.messages[-1].text
    assert state.turn == turn

    arrows = _give(state, rdef, "iron_arrow", 5)
    equip(state, state.player_id, bow.id, rdef, rules=rules)
    bow.stats["range"] = 3
    assert _press() == (0, []) and arrows.qty == 5  # The aim doesn't open.
    log = f"Out of range: {foe.name} is 4 steps away, Short Bow reaches 3."
    assert state.messages[-1].text == log

    # Peaceful people are no targets.
    foe.faction = "peaceful"
    assert _press() == (0, []) and "No enemy in sight" in state.messages[-1].text


def _knows(state: GameState, *abilities: str) -> None:
    state.player().state["abilities"] = list(abilities)
    state.player().stats.update(pp=50.0, pp_max=50.0)


def test_abilities_aim_at_the_closest_enemy_in_reach() -> None:
    rules, rdef, state = _arena()
    _knows(state, "arcane_bolt", "power_strike")
    far, near = _foe(state, rdef, -6), _foe(state, rdef, 5)
    far.name, near.name = "Far Foe", "Near Foe"
    for foe in (far, near):
        foe.stats.update(hp=500.0, hp_max=500.0)
    update_fov(state, rdef)

    scr = _Shots(["a", "ENTER"])
    engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": False})
    assert engine.handle_player_key("z") == 100
    assert "Use Arcane Bolt at Near Foe (5 away)" in scr.seen[1]
    assert "Near Foe" in " ".join(m.text for m in state.messages[-3:])

    # The blow reaches neither of them, so there is nothing to aim at and nothing is spent.
    energy = state.player().stats["pp"]
    scr = _Shots(["b"])
    engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": False})
    assert engine.handle_player_key("z") == 0 and len(scr.seen) == 1
    log = "Out of range: Near Foe is 5 steps away, Power Strike reaches 1."
    assert state.messages[-1].text == log and state.player().stats["pp"] == energy


@pytest.mark.parametrize("pinned", [False, True])
@pytest.mark.parametrize("key", ["t", "z"])
def test_the_cross_turns_red_out_of_range_and_tab_skips_those_enemies(
    key: str, pinned: bool
) -> None:
    rules, rdef, state = _arena()
    _knows(state, "arcane_bolt")
    bow = _give(state, rdef, "short_bow")
    arrows = _give(state, rdef, "iron_arrow", 5)
    equip(state, state.player_id, bow.id, rdef, rules=rules)
    bow.stats["range"] = 7
    _foe(state, rdef, 7)
    _foe(state, rdef, -8).name = "Far Foe"
    update_fov(state, rdef)
    colors: list[set[str]] = []

    class _Colors(_Shots):
        def get_key(self) -> str:
            cells = (cell for row in self._cells[1:] for cell in row)
            colors.append({c.color for c in cells if c.ch == TILE_CURSOR and c.bold})
            return super().get_key()

    menu = ["a"] if key == "z" else []
    scr = _Colors([*menu, "\t", "RIGHT", "ENTER", "ESC"], 160 if pinned else 100)
    engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": pinned})
    assert engine.handle_player_key(key) == 0
    seen, shown = scr.seen[len(menu) :], colors[len(menu) :]
    assert "Far Foe (" not in seen[1]
    assert "out of range (reaches 7)" in seen[2] and "out of range" not in seen[1]
    assert "yellow" in shown[1] and "red" not in shown[1] and "red" in shown[2]
    assert state.messages[-1].text.startswith("Out of range: that spot is 8 steps away")
    assert arrows.qty == 5


def test_t_throws_readied_knives_without_a_swap() -> None:
    rules, rdef, state = _arena()
    tid = next(
        t["id"]
        for t in rdef["item_templates"]
        if "throwable" in t.get("tags", ()) and not t.get("stats", {}).get("ammo_type")
        and "ammo" in t.get("tags", ())
    )
    knives = _give(state, rdef, tid, 6)
    _give(state, rdef, "short_bow")
    _give(state, rdef, "iron_arrow", 9)
    assert equip(state, state.player_id, knives.id, rdef, rules=rules).ok
    _foe(state, rdef, 3)
    update_fov(state, rdef)
    scr = _Shots(["ENTER"])
    engine = GameEngine(state, rules, scr, settings={"gm_chat_pinned": False})
    assert engine.handle_player_key("t") == 100
    assert f"Throw {knives.name}" in scr.seen[0] and knives.qty == 5
    assert "main_hand" in _worn(state)
    # Without another ranged weapon, a change names what is ready.
    state.player().inventory = [
        i for i in state.player().inventory if state.entities.require(i).template_id != "short_bow"
    ]
    assert not swap_weapon(state, state.player_id, rdef, rules=rules).ok
    assert f"{knives.name} is ready" in state.messages[-1].text


def test_an_old_melee_sling_shoots_after_loading() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=33, class_id="fighter")
    hero = state.player()
    stats = {"dmg_min": 7, "dmg_max": 12, "to_hit": 4, "value": 194}
    state.world_concept = {
        "extra_items": [
            {
                "id": "relic_lv11_2",
                "name": "Whistling Sling",
                "glyph": "/",
                "color": "yellow",
                "category": "weapon",
                "slot": "main_hand",
                "tags": ["weapon"],
                "stats": stats,
            }
        ]
    }
    sling = _give(state, rules.define(), "short_sword")
    sling.template_id, sling.name, sling.stats = "relic_lv11_2", "Whistling Sling", dict(stats)
    sling.tags, sling.glyph = ["weapon"], "/"
    hero.equipment["main_hand"] = sling.id
    stones = _give(state, rules.define(), "sling_stone", 9)
    GameEngine(state, rules, _Shots([]), settings={})
    rdef = rules.define()
    assert hero.equipment["ranged"] == sling.id and "main_hand" not in hero.equipment
    assert sling.stats["range"] == 7 and sling.glyph == "}"
    foe = _foe(state, rdef, 5)
    update_fov(state, rdef)
    assert throw_or_shoot(state, hero.id, sling.id, foe.pos[1:], rules).ok and stones.qty == 8
    assert swap_weapon(state, hero.id, rdef, rules=rules).ok and "main_hand" in hero.equipment
    assert swap_weapon(state, hero.id, rdef, rules=rules).ok
    assert hero.equipment["ranged"] == sling.id
