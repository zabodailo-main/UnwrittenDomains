"""Tests for level-up universe growth and uncapped (>10) gear skill/attr extrapolation."""

from __future__ import annotations

import json
from pathlib import Path

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import new_game
from udom.engine.items import format_item_stats
from udom.engine.locks import pick_chance
from udom.engine.save import load_game, save_game
from udom.engine.skills import (
    MAX_SKILL_RANK,
    skill_ranks,
    spend_skill_point,
)
from udom.engine.universe import (
    grow_saved_universe,
    prepare_universe_run,
    save_universe,
)
from udom.gen.level_growth import UniverseGrowth, plan_level_growth
from udom.rules.api import Ctx, Rng
from udom.rules.client import InProcessRules, snapshot_entity
from udom.rules.manifest import build_manifest, verify_manifest, write_manifest
from udom.ui.screen import BufferScreen
from udom.ui.views.levelup import render_character_sheet


class _FakeContentProvider:
    def __init__(self) -> None:
        self.calls: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.calls.append(req)
        return AIResponse(
            data={
                "creatures": [
                    {
                        "slot": "c1",
                        "name": "Rad-Scorched Stalker",
                        "desc": "A blistering predator hardened by ash.",
                        "glyph": "R",
                        "color": "red",
                        "kind": "mutant",
                    },
                    {
                        "slot": "c2",
                        "name": "Rust-Back Hound",
                        "desc": "Packs steel-plated jaws.",
                        "glyph": "d",
                        "color": "brown",
                        "kind": "beast",
                    },
                ],
                "items": [
                    {
                        "slot": "i1",
                        "name": "Vault Captain Signet",
                        "desc": "Brings calm precision under fire.",
                        "color": "yellow",
                    },
                    {
                        "slot": "i2",
                        "name": "Overclocked Field Rig",
                        "desc": "Boosts stamina and combat discipline.",
                        "color": "green",
                    },
                ],
            },
            raw="{}",
            model="fake-content",
            latency_s=0.01,
            usage={"total_tokens": 120},
        )


def _setup_custom_rules_dir(base: Path) -> Path:
    rules_dir = base / "rules" / "v1"
    laws_dir = rules_dir / "laws"
    laws_dir.mkdir(parents=True, exist_ok=True)
    (rules_dir / "content.json").write_text(
        json.dumps({"tech_era": "modern"}), encoding="utf-8"
    )
    write_manifest(rules_dir, build_manifest(rules_dir, version=1, created_by="test"))
    return rules_dir


def test_skill_and_attr_boosts_extrapolate_past_rank_10() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=42, race_id="human", class_id="fighter")
    player = state.player()
    player.state["skills"] = {
        "melee": 10,
        "stealth": 10,
        "survival": 10,
        "perception": 10,
        "athletics": 10,
        "persuasion": 10,
        "first_aid": 10,
        "lockpicking": 10,
        "scavenging": 10,
        "endurance": 10,
        "lore": 10,
    }
    player.state["pending_skill_pts"] = 1
    ok, msg = spend_skill_point(state, "melee", rules.define())
    assert not ok and "mastered" in msg

    snap_base = snapshot_entity(player, state.entities)
    derive_base = rules.derive(snap_base)
    check_base = rules.skill_check(
        Ctx(rng=Rng(99), turn=1, actor=snap_base, stat_or_skill="melee", difficulty=15)
    )
    price_base = rules.price(
        Ctx(rng=Rng(99), turn=1, actor=snap_base, item={"stats": {"value": 100}})
    )
    pick_base = pick_chance(state, 40)

    # Equip an item pushing melee/stealth/survival/athletics/persuasion/lore to 13 and STR/CHA +4.
    relic = state.entities.create(
        "item",
        "Apex Relic Ring",
        "=",
        "yellow",
        tags={"jewelry"},
        stats={
            "str_bonus": 4,
            "dex_bonus": 4,
            "con_bonus": 4,
            "wil_bonus": 4,
            "cha_bonus": 4,
            "skill_melee_bonus": 3,
            "skill_stealth_bonus": 4,
            "skill_survival_bonus": 4,
            "skill_perception_bonus": 3,
            "skill_athletics_bonus": 3,
            "skill_persuasion_bonus": 4,
            "skill_lockpicking_bonus": 3,
            "skill_lore_bonus": 3,
            "skill_endurance_bonus": 3,
        },
    )
    player.inventory.append(relic.id)
    player.equipment["ring_l"] = relic.id

    eff = skill_ranks(player.state, equipment=player.equipment, store=state.entities)
    assert eff["melee"] == 13
    assert eff["stealth"] == 14
    assert eff["survival"] == 14
    assert eff["lore"] == 13

    snap_boost = snapshot_entity(player, state.entities)
    derive_boost = rules.derive(snap_boost)
    check_boost = rules.skill_check(
        Ctx(rng=Rng(99), turn=1, actor=snap_boost, stat_or_skill="melee", difficulty=15)
    )
    price_boost = rules.price(
        Ctx(rng=Rng(99), turn=1, actor=snap_boost, item={"stats": {"value": 100}})
    )
    pick_boost = pick_chance(state, 40)

    # All bonuses extrapolate past MAX_SKILL_RANK (10): +3 rank + +2 STR mod = +5 on check!
    assert check_boost["rank"] == 13
    assert check_boost["total"] == check_base["total"] + 5
    assert derive_boost["dmg_max"] > derive_base["dmg_max"]
    assert derive_boost["to_hit"] > derive_base["to_hit"]
    assert derive_boost["defense"] > derive_base["defense"]
    assert derive_boost["speed"] > derive_base["speed"]
    assert derive_boost["fov_bonus"] == 13 // 3
    assert derive_boost["crit_threshold"] <= derive_base["crit_threshold"]
    assert price_boost <= price_base
    assert pick_boost >= pick_base

    # Survival regen interval drops below old 5-turn / 4-turn floor at rank 14 (10-7=3, 8-7=2).
    player.stats["hp"] = 5.0
    player.stats["hp_max"] = 50.0
    ops_t3 = rules.on_turn(
        Ctx(rng=Rng(1), turn=3, actor=snapshot_entity(player, state.entities))
    )
    assert any(op.get("op") == "heal" and op.get("stat") == "hp" for op in ops_t3)

    # Item formatting respects era-specific skill names and hides raw skill_*_bonus keys.
    txt_med = format_item_stats(
        {"stats": {"str_bonus": 2, "skill_small_guns_bonus": 3}},
        rules_def={"tech_era": "medieval"},
    )
    txt_mod = format_item_stats(
        {"stats": {"str_bonus": 2, "skill_small_guns_bonus": 3}},
        rules_def={"tech_era": "modern"},
    )
    assert "+2 STR" in txt_med and "+3 Bows & Slings" in txt_med
    assert "+2 STR" in txt_mod and "+3 Small Guns" in txt_mod
    assert "skill_small_guns_bonus" not in txt_mod

    # Character sheet renders boosted rank breakdown cleanly.
    scr = BufferScreen(120, 35)
    render_character_sheet(scr, state, rules)
    sheet = scr.render_text()
    assert f"[10+3/{MAX_SKILL_RANK}]" in sheet
    assert "(+4)" in sheet


def test_level_growth_uses_content_role_and_grows_saved_universe(tmp_path: Path) -> None:
    saves = tmp_path / "saves"
    univs = tmp_path / "universes"
    gals = tmp_path / "gallery"
    rules_dir = _setup_custom_rules_dir(saves / "run_g")
    rules = InProcessRules(rules_dir, require_manifest=True)
    state = new_game(
        rules,
        seed=777,
        run_id="run_g",
        world_concept={"name": "Rust Wastes", "tech_era": "modern", "premise": "Scrap survival"},
        offline_mode=False,
        rules_dir=str(rules_dir),
    )
    base_items = len(rules.define()["item_templates"])
    base_mons = len(rules.define()["monster_templates"])

    # Save initial universe snapshot.
    saved_u = save_universe(
        state, rules.define(), name="Rust Wastes", universes_dir=univs, gallery_dir=gals
    )
    state.world_concept["source_universe_id"] = saved_u["universe_id"]

    provider = _FakeContentProvider()
    budget = BudgetManager(offline=False)
    growth = UniverseGrowth(provider, budget)

    assert growth.request_for_level(state, rules, 2, model="fake-content")
    assert not growth.request_for_level(state, rules, 2, model="fake-content")
    if growth.thread is not None:
        growth.thread.join(timeout=5.0)
    added_i, added_c = growth.collect(state, rules, universes_dir=univs)

    assert len(added_i) == 2 and len(added_c) == 2
    assert len(provider.calls) == 1 and provider.calls[0].role == "content"
    assert budget.used["content"] == 1 and budget.tokens["content"] == 120
    assert {c["name"] for c in added_c} == {"Rad-Scorched Stalker", "Rust-Back Hound"}
    assert {i["name"] for i in added_i} == {"Vault Captain Signet", "Overclocked Field Rig"}
    assert all(any(k.endswith("_bonus") for k in it["stats"]) for it in added_i)

    # Manifest stays valid after mutating rules_dir/content.json.
    assert verify_manifest(rules_dir).ok
    assert len(rules.define()["item_templates"]) == base_items + 2
    assert len(rules.define()["monster_templates"]) == base_mons + 2

    # Save & reload preserves grown templates inside the run.
    save_game(state, saves_dir=saves)
    reloaded = load_game(saves / "run_g")
    assert reloaded.world_concept["grown_levels"] == [2]
    assert len(reloaded.world_concept["extra_items"]) == 2
    assert len(reloaded.world_concept["extra_monsters"]) == 2

    # Reloading the saved universe into a fresh run includes the new creatures and relics!
    u_meta, u_rules, _, _ = prepare_universe_run(
        saved_u["path"], saves / "run_g2", run_id="run_g2", gallery_dir=gals
    )
    assert u_meta["counts"]["items"] == base_items + 2
    assert u_meta["counts"]["creatures"] == base_mons + 2
    assert len(u_rules.define()["item_templates"]) == base_items + 2
    assert len(u_rules.define()["monster_templates"]) == base_mons + 2

    # Level 3 offline fallback also generates valid boosted items & creatures.
    state.offline_mode = True
    i3, c3 = plan_level_growth(state, rules.define(), 3)
    assert len(i3) == 2 and len(c3) == 2
    assert all(any(k.endswith("_bonus") for k in it["stats"]) for it in i3)
    added_i3, added_c3 = rules.add_extra_templates(
        [{k: v for k, v in it.items() if k != "slot_code"} for it in i3],
        [{k: v for k, v in cr.items() if k != "slot"} for cr in c3],
    )
    assert len(added_i3) == 2 and len(added_c3) == 2
    assert grow_saved_universe(
        state, added_i3, added_c3, rules.define(), universes_dir=univs
    ) is not None
    assert verify_manifest(Path(saved_u["path"]) / "rules").ok
    _, u_rules2, _, _ = prepare_universe_run(
        saved_u["path"], saves / "run_g3", run_id="run_g3", gallery_dir=gals
    )
    assert len(u_rules2.define()["item_templates"]) == base_items + 4
    assert len(u_rules2.define()["monster_templates"]) == base_mons + 4
