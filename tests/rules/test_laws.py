"""Tests for the declarative JSON World Law validator and in-process interpreter."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.rules.api import Ctx, Rng, Snapshot, ops
from udom.rules.laws import (
    law_metadata,
    load_json_laws,
    run_law_hooks,
    validate_law_dict,
    write_law_json,
)

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"


def test_stock_json_laws_load_and_behave_accurately() -> None:
    laws = load_json_laws(STOCK_DIR)
    by_id = {lw["id"]: lw for lw in laws}
    assert set(by_id) == {
        "arcane_echo",
        "blessed_vigor",
        "blood_tithe",
        "ember_ash",
        "iron_momentum",
        "pack_fury",
    }
    assert by_id["pack_fury"]["great"] is True
    assert law_metadata(by_id["ember_ash"])["hooks"] == {"melee": 60}

    # blessed_vigor: +10 speed when blessed, capped at 220.
    blessed = Snapshot(id=1, kind="actor", name="H", statuses={"blessed": {"turns": 3}})
    plain = Snapshot(id=2, kind="actor", name="P")
    assert run_law_hooks(laws, "speed", blessed, 100) == 110
    assert run_law_hooks(laws, "speed", blessed, 215) == 220
    assert run_law_hooks(laws, "speed", plain, 100) == 100

    # blood_tithe: player heals 2 HP on kill.
    hero = Snapshot(
        id=1, kind="actor", name="Hero", tags=("player",), stats={"hp": 10.0, "hp_max": 20.0}
    )
    foe = Snapshot(
        id=2, kind="actor", name="Rat", tags=("hostile",), stats={"hp": 5.0, "hp_max": 10.0}
    )
    k_ops = run_law_hooks(laws, "on_kill", Ctx(rng=Rng(1), actor=hero, target=foe), [])
    assert k_ops == [ops.heal(hero.id, 2.0, "hp")]
    assert run_law_hooks(laws, "on_kill", Ctx(rng=Rng(1), actor=foe, target=hero), []) == []

    # iron_momentum: +2 damage on melee when kills > 0 and kills % 3 == 0.
    hero_k3 = Snapshot(
        id=1,
        kind="actor",
        name="Hero",
        tags=("player",),
        stats={"hp": 10.0, "hp_max": 20.0},
        state={"kills": 3},
    )
    base_hit = [ops.damage(foe.id, 4.0, "physical", hero_k3.id)]
    m_ops = run_law_hooks(laws, "melee", Ctx(rng=Rng(1), actor=hero_k3, target=foe), base_hit)
    assert any(o.get("op") == "damage" and o.get("amount") == 2.0 for o in m_ops)
    assert run_law_hooks(laws, "melee", Ctx(rng=Rng(1), actor=hero_k3, target=foe), []) == []

    # pack_fury: pack actor above 50% HP adds +1 damage.
    wolf = Snapshot(
        id=3, kind="actor", name="Wolf", tags=("pack",), stats={"hp": 8.0, "hp_max": 10.0}
    )
    wolf_low = Snapshot(
        id=3, kind="actor", name="Wolf", tags=("pack",), stats={"hp": 4.0, "hp_max": 10.0}
    )
    w_ops = run_law_hooks(
        laws, "melee", Ctx(rng=Rng(1), actor=wolf, target=hero), [ops.damage(1, 2, "physical", 3)]
    )
    assert any(o.get("op") == "damage" and o.get("amount") == 1.0 for o in w_ops)
    wl_ops = run_law_hooks(
        laws,
        "melee",
        Ctx(rng=Rng(1), actor=wolf_low, target=hero),
        [ops.damage(1, 2, "physical", 3)],
    )
    assert len(wl_ops) == 1

    # arcane_echo: int >= 12 refunds 1 PP on some seeds, never when int < 12.
    mage = Snapshot(id=1, kind="actor", name="Mage", stats={"int": 15.0})
    dum = Snapshot(id=1, kind="actor", name="Dum", stats={"int": 8.0})
    saw_refund = any(
        run_law_hooks(laws, "ability", Ctx(rng=Rng(s), actor=mage), []) for s in range(40)
    )
    assert saw_refund
    assert not any(
        run_law_hooks(laws, "ability", Ctx(rng=Rng(s), actor=dum), []) for s in range(40)
    )

    # ember_ash: fire weapon adds burning status on some seeds when damage occurred.
    pyro = Snapshot(
        id=1,
        kind="actor",
        name="Pyro",
        equipment={"main_hand": {"id": 9, "tags": ["weapon", "fire"]}},
    )
    saw_burn = any(
        any(
            o.get("op") == "add_status" and o.get("status") == "burning"
            for o in run_law_hooks(
                laws,
                "melee",
                Ctx(rng=Rng(s), actor=pyro, target=foe),
                [ops.damage(foe.id, 3, "fire", pyro.id)],
            )
        )
        for s in range(40)
    )
    assert saw_burn


def test_validate_law_dict_rejects_invalid_definitions() -> None:
    assert validate_law_dict(
        {"id": "Bad-Id", "title": "x", "text": "y", "mechanics": "z", "rules": []}
    )
    base = {"id": "ok_law", "title": "Ok", "text": "Text", "mechanics": "Mech"}
    assert validate_law_dict({**base, "rules": []})
    assert validate_law_dict(
        {**base, "rules": [{"hook": "unknown_hook", "effect": {"type": "message", "text": "hi"}}]}
    )
    assert validate_law_dict(
        {
            **base,
            "rules": [
                {
                    "hook": "melee",
                    "when": {"bad_key": 1},
                    "effect": {"type": "message", "text": "hi"},
                }
            ],
        }
    )
    assert validate_law_dict(
        {
            **base,
            "rules": [
                {
                    "hook": "speed",
                    "when": {"chance_pct": 50},
                    "effect": {"type": "add_value", "delta": 5},
                }
            ],
        }
    )
    assert validate_law_dict(
        {
            **base,
            "rules": [
                {
                    "hook": "melee",
                    "effect": {"type": "damage", "who": "target", "amount": 5000},
                }
            ],
        }
    )
    assert validate_law_dict(
        {
            **base,
            "rules": [{"hook": "speed", "effect": {"type": "heal", "who": "actor", "amount": 1}}],
        }
    )


def test_all_when_conditions_and_effect_types(tmp_path: Path) -> None:
    actor = Snapshot(
        id=1,
        kind="actor",
        name="Hero",
        tags=("player", "noble"),
        stats={"hp": 8.0, "hp_max": 20.0, "str": 14.0},
        statuses={"blessed": {"turns": 2}},
        state={"charges": 4},
        equipment={"main_hand": {"id": 1, "tags": ["silver"]}},
    )
    target = Snapshot(
        id=2,
        kind="actor",
        name="Imp",
        tags=("demon",),
        stats={"hp": 3.0, "hp_max": 10.0},
        statuses={"cursed": {"turns": 2}},
    )
    law = {
        "id": "kitchen_sink",
        "title": "Kitchen Sink",
        "text": "Tests every primitive.",
        "mechanics": "All ops and value hooks.",
        "great": False,
        "rules": [
            {
                "hook": "on_turn",
                "when": {
                    "actor_has_tag": "player",
                    "actor_lacks_tag": "undead",
                    "target_has_tag": "demon",
                    "target_lacks_tag": "beast",
                    "actor_has_status": "blessed",
                    "target_has_status": "cursed",
                    "actor_stat": "str",
                    "actor_stat_gte": 10,
                    "actor_stat_lte": 20,
                    "actor_hp_pct_lt": 50,
                    "actor_hp_below_max": True,
                    "target_hp_pct_lt": 50,
                    "weapon_has_tag": "silver",
                    "item_has_tag": "relic",
                    "terrain_id": "altar",
                    "ability_id": "spark",
                    "turn_mod": 5,
                    "state_key": "charges",
                    "state_min": 1,
                    "state_mod": 2,
                    "state_eq": 0,
                    "chance_pct": 100,
                },
                "effect": {"type": "mod_stat", "who": "actor", "stat": "str", "delta": 1},
            },
            {
                "hook": "on_turn",
                "effect": {"type": "remove_status", "who": "target", "status_id": "cursed"},
            },
            {
                "hook": "on_turn",
                "effect": {"type": "grant_xp", "who": "actor", "amount": 5},
            },
            {
                "hook": "on_turn",
                "effect": {"type": "message", "text": "A sign appears."},
            },
            {
                "hook": "price",
                "effect": {"type": "mult_value", "factor": 1.5},
            },
            {
                "hook": "skill_check",
                "effect": {"type": "skill_bonus", "delta": 3},
            },
        ],
    }
    write_law_json(tmp_path / "laws", law)
    loaded = load_json_laws(tmp_path)
    ctx = Ctx(
        rng=Rng(1),
        turn=10,
        actor=actor,
        target=target,
        item={"id": 5, "tags": ["relic"]},
        terrain_id="altar",
        ability_id="spark",
    )
    out = run_law_hooks(loaded, "on_turn", ctx, [])
    op_names = [o["op"] for o in out]
    assert op_names == ["mod_stat", "remove_status", "grant_xp", "message"]
    assert run_law_hooks(loaded, "price", ctx, 10) == 15
    sc = run_law_hooks(loaded, "skill_check", ctx, {"success": False, "margin": -2})
    assert sc == {"success": True, "margin": 1}

    derive_law = {
        "id": "derive_test",
        "title": "Derive Test",
        "text": "Adds derived armor.",
        "mechanics": "+2 ac.",
        "rules": [{"hook": "derive", "effect": {"type": "derive_add", "key": "ac", "delta": 2}}],
    }
    assert validate_law_dict(derive_law) == []
    assert run_law_hooks([derive_law], "derive", actor, {"ac": 10.0}) == {"ac": 12.0}

    with pytest.raises(ValueError):
        bad_dir = tmp_path / "bad"
        (bad_dir / "laws").mkdir(parents=True)
        (bad_dir / "laws" / "law_bad.json").write_text("{not json", encoding="utf-8")
        load_json_laws(bad_dir)
