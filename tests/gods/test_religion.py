"""Tests for deity tiers, domain odds, persistent altars, roll math, GM context, and autopilot."""

from __future__ import annotations

import pytest

from udom.engine.actions import look_at
from udom.engine.entities import Entity
from udom.engine.game import new_game
from udom.engine.loot import drop_loot
from udom.engine.save import deserialize_state, serialize_state
from udom.gm.adjudicator import apply_gm_ops
from udom.gm.autopilot import Autopilot, order_from_ai
from udom.gm.chat import pack_chat_context
from udom.gods.pantheon import (
    altar_god_for_pos,
    convert_altar,
    desecrate_altar,
    is_altar_shattered,
    swear_patron,
)
from udom.gods.piety import PietyTracker
from udom.gods.religion import (
    SHATTERED_ALTAR,
    altar_key,
    compute_divine_effects,
    offering_affinity,
    piety_tier,
    resolve_domain_profile,
    short_god_name,
    sync_player_divine_state,
)
from udom.rules.api import Ctx
from udom.rules.api import Rng as ApiRng
from udom.rules.client import InProcessRules, snapshot_entity


def _pantheon() -> list[dict]:
    return [
        {
            "id": "korr",
            "name": "Korr the Pale Hound",
            "domain": "hunt and war",
            "likes": ["kill", "beast"],
            "dislikes": ["spare"],
            "rivals": ["solen"],
        },
        {
            "id": "solen",
            "name": "Solen the Ash-Lantern",
            "domain": "mercy and light",
            "likes": ["spare", "heal"],
            "dislikes": ["theft", "betray"],
            "rivals": ["korr"],
        },
        {
            "id": "vael",
            "name": "Vael of the Red Ledger",
            "domain": "trade and shadow",
            "likes": ["gold", "trick"],
            "dislikes": ["pray"],
            "rivals": [],
        },
    ]


def test_piety_tiers_and_domain_profiles() -> None:
    assert piety_tier(-80).id == "anathema"
    assert piety_tier(-20).id == "disfavored"
    assert piety_tier(0).id == "neutral"
    assert piety_tier(20).id == "favored"
    assert piety_tier(55).id == "devoted"
    assert piety_tier(85).id == "champion"

    p = _pantheon()
    assert resolve_domain_profile(p[0]) == "war"
    assert resolve_domain_profile(p[1]) == "sanctuary"
    assert resolve_domain_profile(p[2]) == "shadow"
    assert resolve_domain_profile({"name": "Orin", "domain": "arcane lore"}) == "arcana"
    assert resolve_domain_profile({"name": "Marrow", "domain": "crypt bone"}) == "death"
    assert resolve_domain_profile({"name": "Gale", "domain": "storm tide"}) == "wild"


def test_compute_divine_effects_neutral_favor_patron_and_wrath() -> None:
    p = _pantheon()
    assert compute_divine_effects({"korr": 10, "solen": -10}, p) == {}

    eff = compute_divine_effects({"korr": 30, "solen": -65}, p)
    assert eff["favor_god_id"] == "korr"
    assert eff["favor_tier"] == "Favored"
    assert eff["wrath_god_id"] == "solen"
    assert eff["wrath_tier"] == "Anathema"
    assert eff["dmg"] == 1
    assert eff["crit_shift"] == 1
    assert eff["wrath_on_fumble"] is True
    assert eff["disadv_pct"] == 45
    assert "Korr:Favored" in eff["summary"]
    assert "Solen:Anathema" in eff["summary"]

    # Patron oath boosts effective rank by +1 (Favored -> Devoted).
    boosted = compute_divine_effects({"korr": 30, "solen": -65}, p, patron_god_id="korr")
    assert boosted["is_patron"] is True
    assert boosted["favor_tier"] == "Devoted"
    assert boosted["adv_pct"] == 35
    assert boosted["dmg"] == 2


def test_altar_overrides_patron_and_save_roundtrip() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=11, pantheon=_pantheon())
    pos = (state.current_level_id, 4, 4)

    res = convert_altar(state, "korr", previous_god_id="solen", altar_pos=pos)
    assert res.ok
    assert state.altar_overrides[altar_key(*pos)] == "korr"
    assert altar_god_for_pos(state.pantheon, *pos, overrides=state.altar_overrides)["id"] == "korr"
    assert any(m.importance == "math" and "Altar consecrated" in m.text for m in state.messages)

    # Patron oath requires >= 20 favor.
    fail_p = swear_patron(state, "korr")
    assert not fail_p.ok
    state.piety["korr"] = 25
    ok_p = swear_patron(state, "korr")
    assert ok_p.ok and state.patron_god_id == "korr"
    assert state.piety["korr"] == 30
    assert state.player().state["divine"]["is_patron"] is True

    # Switching patron angers former patron.
    state.piety["vael"] = 22
    sw = swear_patron(state, "vael")
    assert sw.ok and state.patron_god_id == "vael"
    assert state.piety["korr"] == 15

    # Desecration shatters altar and clears patron if matching.
    des = desecrate_altar(state, "vael", altar_pos=pos)
    assert des.ok
    assert state.patron_god_id is None
    assert state.altar_overrides[altar_key(*pos)] == SHATTERED_ALTAR
    assert is_altar_shattered(state.altar_overrides, *pos)
    assert altar_god_for_pos(state.pantheon, *pos, overrides=state.altar_overrides) is None

    # Save/load preserves religion fields; legacy saves without them default safely.
    raw = serialize_state(state)
    restored = deserialize_state(raw)
    assert restored.altar_overrides == state.altar_overrides
    assert restored.patron_god_id is None
    raw.pop("patron_god_id")
    raw.pop("altar_overrides")
    legacy = deserialize_state(raw)
    assert legacy.patron_god_id is None and legacy.altar_overrides == {}


def test_offering_affinity_and_sacrifice_math_log() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=13, pantheon=_pantheon())
    sword = Entity(
        id=900,
        kind="item",
        name="Iron Blade",
        glyph="/",
        color="white",
        tags={"weapon"},
        stats={"value": 40, "dmg_max": 6},
    )
    ration = Entity(
        id=901,
        kind="item",
        name="Trail Bread",
        glyph="%",
        color="brown",
        tags={"food"},
        stats={"value": 40},
    )
    war_god = _pantheon()[0]
    sanc_god = _pantheon()[1]

    wg, wnote = offering_affinity(sword, war_god)
    ng, nnote = offering_affinity(ration, war_god)
    sg, snote = offering_affinity(ration, sanc_god)
    assert wg > ng and "favored" in wnote
    assert nnote == "standard offering"
    assert sg > ng and "favored" in snote

    state.entities.add(sword)
    state.player().inventory.append(sword.id)
    ok, gain, _ = PietyTracker(rules.define()).sacrifice_item(state, "korr", sword.id)
    assert ok and gain == wg
    assert any(m.importance == "math" and "Offering Iron Blade" in m.text for m in state.messages)


def test_divine_odds_affect_derive_combat_skill_checks_price_and_loot() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=21, pantheon=_pantheon())
    player = state.player()

    base_drv = rules.derive(snapshot_entity(player, state.entities))
    base_price = rules.price(
        Ctx(
            rng=ApiRng(1),
            actor=snapshot_entity(player, state.entities),
            item={"stats": {"value": 100}},
        )
    )

    # War Champion + Shadow? Test Korr first (war)
    state.piety["korr"] = 85
    sync_player_divine_state(state)
    war_drv = rules.derive(snapshot_entity(player, state.entities))
    assert war_drv["to_hit"] > base_drv["to_hit"]
    assert war_drv["dmg_min"] > base_drv["dmg_min"]
    assert war_drv["crit_threshold"] < base_drv["crit_threshold"]

    # Shadow favor shifts prices and loot luck.
    state.piety["korr"] = 0
    state.piety["vael"] = 85
    sync_player_divine_state(state)
    vael_price = rules.price(
        Ctx(
            rng=ApiRng(1),
            actor=snapshot_entity(player, state.entities),
            item={"stats": {"value": 100}},
        )
    )
    assert vael_price < base_price

    # Melee/ranged emit divine roll math and advantage/ward annotations deterministically.
    foe = state.entities.create(
        "actor",
        "Cave Rat",
        "r",
        "brown",
        tags={"hostile"},
        stats={"hp": 50, "hp_max": 50, "armor": 2, "dex": 8},
    )
    a_snap = snapshot_entity(player, state.entities)
    t_snap = snapshot_entity(foe, state.entities)
    saw_adv = False
    saw_ward = False
    for seed in range(120):
        out = rules.melee(Ctx(rng=ApiRng(seed), actor=a_snap, target=t_snap))
        out2 = rules.melee(Ctx(rng=ApiRng(seed), actor=a_snap, target=t_snap))
        assert out == out2
        texts = [op.get("text", "") + " " + op.get("math", "") for op in out]
        joined = " ".join(texts)
        if "2d20(" in joined and "Vael:Champion" in joined:
            saw_adv = True
        if "warded:Vael" in joined:
            saw_ward = True
        if saw_adv and saw_ward:
            break
    assert saw_adv, "expected Champion advantage 2d20 math log"
    assert saw_ward, "expected Champion natural-1 ward math log"

    # Anathema wrath triggers disadvantage and wrath fumble damage+curse.
    state.piety["vael"] = 0
    state.piety["solen"] = -80
    sync_player_divine_state(state)
    wrath_snap = snapshot_entity(player, state.entities)
    saw_dis = False
    saw_fumble = False
    for seed in range(120):
        out = rules.melee(Ctx(rng=ApiRng(seed), actor=wrath_snap, target=t_snap))
        joined = " ".join(op.get("text", "") + " " + op.get("math", "") for op in out)
        if "2d20(" in joined and "Solen:Anathema" in joined:
            saw_dis = True
        if "Wrath fumble (Solen:Anathema)" in joined:
            saw_fumble = True
        if saw_dis and saw_fumble:
            break
    assert saw_dis and saw_fumble

    # Skill check returns full math string and adjudicator logs it to state.messages.
    chk = rules.skill_check(
        Ctx(rng=ApiRng(7), actor=wrath_snap, stat_or_skill="wil", difficulty=12)
    )
    assert "math" in chk and "Solen:Anathema" in chk["math"]
    apply_gm_ops(
        state,
        [{"op": "check", "stat_or_skill": "wil", "difficulty": 12}],
        rules,
    )
    assert any(m.importance == "math" and "Check wil:" in m.text for m in state.messages)

    # Loot roll emits math log including divine luck.
    foe.pos = (state.current_level_id, 2, 2)
    foe.stats["danger"] = 2
    state.messages.clear()
    drop_loot(state, foe, rules.define())
    assert any(
        m.importance == "math" and "Loot roll (Cave Rat):" in m.text and "Solen" in m.text
        for m in state.messages
    )


def test_gm_context_look_and_autopilot_altar_actions() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=18, pantheon=_pantheon())
    level = state.current_level()
    player = state.player()
    assert player.pos is not None
    lid, px, py = player.pos

    # Off altar: the hero first walks to the altar in view.
    walk = order_from_ai(state, rules.define(), {"action": "swear_patron"})
    assert walk is not None and walk.label.startswith("walking to the altar")

    # Place hero on an altar consecrated to korr.
    level.terrain[level.index(px, py)] = "altar"
    level.visible.add((px, py))
    level.memory.add(level.index(px, py))
    state.altar_overrides[altar_key(lid, px, py)] = "korr"
    state.piety["korr"] = 22
    sync_player_divine_state(state)

    info = look_at(state, px, py, rules.define())
    assert "Korr the Pale Hound" in info["summary"]
    assert "Favored" in info["summary"]

    ctx = pack_chat_context(state, rules, god_mode=False)
    assert ctx["current_altar"]["god_id"] == "korr"
    assert ctx["current_altar"]["can_swear_patron"] is True
    assert ctx["divine_effects"]["favor_god_id"] == "korr"
    assert len(ctx["pantheon_status"]) == 3

    item_id = player.inventory[0]
    order = order_from_ai(
        state,
        rules.define(),
        {
            "action": "sequence",
            "actions": [
                {"action": "sacrifice", "item_id": item_id},
                {"action": "swear_patron"},
                {"action": "convert_altar", "god_id": "vael"},
            ],
        },
    )
    assert order is not None and order.kind == "sequence"
    pilot = Autopilot()
    pilot.start(state, rules.define(), order)
    for _ in range(10):
        step = pilot.act(state, rules)
        if isinstance(step, str):
            break
        alert = pilot.notice(state, rules.define())
        if alert:
            break
    assert state.patron_god_id == "korr"
    assert state.altar_overrides[altar_key(lid, px, py)] == "vael"


@pytest.mark.parametrize(
    ("name", "short"),
    [
        ("Solen the Ash-Lantern", "Solen"),
        ("Bren Stone-Oath", "Bren"),
        ("The Codex of Steel", "Codex"),
        ("The Wise Mothman", "Wise Mothman"),
        ("The Mysterious Stranger", "Stranger"),
        ("John-Caleb Bradberton", "John-Caleb"),
        ("Vault Boy", "Vault Boy"),
        ("The", "The"),
        ("", "God"),
    ],
)
def test_the_short_name_of_a_god_tells_who_it_is(name: str, short: str) -> None:
    assert short_god_name({"name": name}) == short
