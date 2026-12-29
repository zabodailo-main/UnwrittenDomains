"""Tests for dynamic ruleset/character skillsets, level-up picker, and character sheet."""

from __future__ import annotations

from pathlib import Path

from udom.engine.actions import check_level_up
from udom.engine.entities import EntityStore
from udom.engine.game import GameEngine, new_game
from udom.engine.save import load_game, save_game
from udom.engine.skills import (
    collect_available_skills,
    describe_skill_benefit,
    describe_stat_benefit,
    init_character_skills,
    pending_points,
    player_skill_rows,
    spend_skill_point,
    spend_stat_point,
    trainable_stats,
)
from udom.gm.adjudicator import apply_gm_ops
from udom.rules.api import Ctx
from udom.rules.api import Rng as ApiRng
from udom.rules.client import InProcessRules, snapshot_entity
from udom.ui.keymap import DECK_KEYMAP, DEFAULT_KEYMAP, Keymap
from udom.ui.screen import BufferScreen
from udom.ui.views.levelup import (
    render_character_sheet,
    render_levelup_skill_step,
    render_levelup_stat_step,
    run_character_sheet,
    run_levelup_picker,
)
from udom.ui.views.status import format_status_lines


def test_dynamic_stats_and_skills_on_synthetic_custom_ruleset() -> None:
    custom_rules = {
        "stats": [
            {"id": "hp", "name": "Pulse", "display": "current_max", "max_stat": "hp_max"},
            {"id": "hp_max", "name": "Max Pulse", "display": "hidden"},
            {"id": "grit", "name": "Grit", "abbr": "GRT", "display": "value", "max": 30},
            {"id": "wit", "name": "Wit", "abbr": "WIT", "display": "value", "max": 30},
            {"id": "level", "name": "Level", "display": "value"},
            {"id": "xp", "name": "XP", "display": "value"},
            {"id": "gold", "name": "Gold", "display": "value"},
        ],
        "skills": [
            {"id": "glass_singing", "name": "Glass Singing", "governing_stat": "wit"},
        ],
    }
    tstats = [s["id"] for s in trainable_stats(custom_rules)]
    assert tstats == ["grit", "wit"]

    world_concept = {
        "world_skills": [
            {
                "id": "sand_reading",
                "name": "Sand Reading",
                "governing_stat": "grit",
                "desc": "Read dunes and buried traps.",
            }
        ]
    }
    backstory = {
        "starting_skills": [
            {
                "id": "dune_oath",
                "name": "Dune Oath",
                "governing_stat": "unknown_stat",  # falls back to first trainable stat ('grit')
                "desc": "Keep promises in the storm.",
                "rank": 2,
            }
        ]
    }

    store = EntityStore()
    hero = store.create("actor", "Zara", "@", "white", stats={"grit": 14, "wit": 10})
    init_character_skills(hero, custom_rules, world_concept, backstory)
    avail_ids = {s["id"] for s in collect_available_skills(custom_rules, world_concept, hero.state)}
    assert avail_ids == {"glass_singing", "sand_reading", "dune_oath"}
    # Best world skill matched highest stat ('grit') -> sand_reading rank 1.
    assert hero.state["skills"]["sand_reading"] == 1
    assert hero.state["skills"]["dune_oath"] == 2
    assert hero.state["skill_defs"]["dune_oath"]["governing_stat"] == "grit"


def test_race_class_distinct_skills_and_skill_check_rank_bonus() -> None:
    rules = InProcessRules()
    s_fighter = new_game(rules, seed=10, race_id="orc", class_id="fighter")
    s_wizard = new_game(rules, seed=10, race_id="elf", class_id="wizard")
    assert s_fighter.player().state["skills"]["athletics"] == 3  # 2 class + 1 orc
    assert s_wizard.player().state["skills"]["lore"] == 2
    assert s_wizard.player().state["skills"]["perception"] == 2  # 1 class + 1 elf
    assert s_fighter.player().state["skills"] != s_wizard.player().state["skills"]

    # Custom world skill registered in skill_defs adds its rank to rules.skill_check.
    hero = s_fighter.player()
    hero.state["skill_defs"]["frost_chant"] = {
        "id": "frost_chant",
        "name": "Frost Chant",
        "governing_stat": "wil",
        "desc": "Steady the rime.",
    }
    hero.state["skills"]["frost_chant"] = 0
    r0 = rules.skill_check(
        Ctx(
            rng=ApiRng(12345),
            actor=snapshot_entity(hero, s_fighter.entities),
            stat_or_skill="frost_chant",
            difficulty=10,
        )
    )
    hero.state["skills"]["frost_chant"] = 4
    r4 = rules.skill_check(
        Ctx(
            rng=ApiRng(12345),
            actor=snapshot_entity(hero, s_fighter.entities),
            stat_or_skill="frost_chant",
            difficulty=10,
        )
    )
    assert r0["rank"] == 0 and r4["rank"] == 4
    assert r4["margin"] == r0["margin"] + 4


def test_level_up_points_gm_xp_and_spend_roundtrip(tmp_path: Path) -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(
        rules,
        seed=21,
        world_concept={
            "name": "Frostbell",
            "world_skills": [
                {
                    "id": "chimework",
                    "name": "Chimework",
                    "governing_stat": "wil",
                    "desc": "Strike tuned icicles.",
                }
            ],
        },
    )
    player = state.player()
    assert pending_points(player) == (0, 0)

    # Non-combat GM grant_xp immediately triggers level-up & awards points.
    apply_gm_ops(state, [{"op": "grant_xp", "target": player.id, "amount": 70}], rules)
    assert int(player.stats["level"]) == 2
    assert pending_points(player) == (1, 2)
    _, meta = format_status_lines(state, rdef)
    assert "[+LVL]" in meta

    # Spending stat + skill points updates stats/skills cleanly.
    start_str = player.stats["str"]
    assert spend_stat_point(state, "str", rdef)[0]
    assert player.stats["str"] == start_str + 1
    assert spend_skill_point(state, "chimework", rdef)[0]
    assert player.state["skills"]["chimework"] >= 1
    assert pending_points(player) == (0, 1)

    # Save/load preserves skill ranks, skill_defs, and pending points.
    slot = save_game(state, saves_dir=tmp_path)
    loaded = load_game(slot, graveyard_root=tmp_path / "gy")
    lp = loaded.player()
    assert lp.state["skills"]["chimework"] == player.state["skills"]["chimework"]
    assert lp.state["skill_defs"]["chimework"]["name"] == "Chimework"
    assert pending_points(lp) == (0, 1)

    # Direct check_level_up for another level.
    lp.stats["xp"] = 160.0
    assert check_level_up(loaded, lp, rules) == 1
    assert pending_points(lp) == (1, 3)


def test_levelup_picker_and_character_sheet_ui() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=31)
    player = state.player()
    player.state["pending_stat_pts"] = 1
    player.state["pending_skill_pts"] = 2

    # Defer immediately with ESC keeps points intact.
    run_levelup_picker(BufferScreen(80, 25, keys=["ESC"]), state, rules.define())
    assert pending_points(player) == (1, 2)

    # Spend 1 stat ('a') and 2 skill points ('a', 'a').
    run_levelup_picker(BufferScreen(80, 25, keys=["a", "a", "a"]), state, rules.define())
    assert pending_points(player) == (0, 0)

    # Render & interact with '@' character sheet.
    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("@") == "character"
    assert Keymap(DECK_KEYMAP).resolve("@") == "character"

    scr = BufferScreen(80, 25, keys=["ESC"])
    render_character_sheet(scr, state, rules)
    assert "Skills (" in scr.render_text()
    run_character_sheet(scr, state, rules)

    eng = GameEngine(state, rules, BufferScreen(80, 25, keys=["ESC"]), keymap=km)
    assert eng.handle_player_key("@") == 0


def test_upgrade_screen_shows_explanations_and_benefits() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(
        rules,
        seed=44,
        race_id="human",
        class_id="wizard",
        world_concept={
            "world_skills": [
                {
                    "id": "chimework",
                    "name": "Chimework",
                    "governing_stat": "wil",
                    "desc": "Weave frost-bound wards by striking tuned icicles.",
                }
            ]
        },
    )
    player = state.player()
    player.state["pending_stat_pts"] = 1
    player.state["pending_skill_pts"] = 2

    # Stat benefit helper explains exact mechanics & governed skills.
    wil_def = next(s for s in trainable_stats(rdef) if s["id"] == "wil")
    summary, bullets = describe_stat_benefit(wil_def, rdef, player, state.world_concept)
    assert "energy ability power" in " ".join(bullets)
    assert "Chimework" in " ".join(bullets)
    assert summary

    # Skill benefit helper explains meaning, origin, and current->next check bonus.
    rows = player_skill_rows(player, rdef, state.world_concept)
    chime = next(r for r in rows if r["id"] == "chimework")
    meaning, sk_bullets = describe_skill_benefit(chime, player, rdef)
    assert "tuned icicles" in meaning
    assert any("World Skill" in b for b in sk_bullets)
    assert any("->" in b for b in sk_bullets)

    # Both 80x25 and 120x35 render attribute & skill benefit panels clearly.
    for w, h in ((80, 25), (120, 35)):
        scr_st = BufferScreen(w, h)
        render_levelup_stat_step(scr_st, state, rdef, selected=0)
        assert "Benefits" in scr_st.render_text()
        assert "->" in scr_st.render_text()

        scr_sk = BufferScreen(w, h)
        render_levelup_skill_step(scr_sk, state, rdef, offset=0, selected=0)
        sk_txt = scr_sk.render_text()
        assert "Meaning & Benefits" in sk_txt
        assert "Check bonus:" in sk_txt
        assert "Origin:" in sk_txt

    # Arrow navigation + ENTER spends stat & skill points cleanly.
    run_levelup_picker(
        BufferScreen(80, 25, keys=["DOWN", "ENTER", "DOWN", "ENTER", "ENTER"]),
        state,
        rdef,
    )
    assert pending_points(player) == (0, 0)

    # Legacy ruleset skill entry without 'desc' still receives a fallback explanation.
    legacy_rules = {
        "stats": rdef["stats"],
        "skills": [{"id": "lore", "name": "Lore", "governing_stat": "int"}],
    }
    legacy_rows = player_skill_rows(player, legacy_rules, None)
    lore_row = next(r for r in legacy_rows if r["id"] == "lore")
    lore_meaning, _ = describe_skill_benefit(lore_row, player, legacy_rules)
    assert "Deciphering ruins" in lore_meaning


def test_every_skill_domain_has_real_mechanical_hero_impact() -> None:
    from udom.engine.game import update_fov
    from udom.engine.skills import resolve_skill_effect
    from udom.rules.api import Ctx
    from udom.rules.client import snapshot_entity

    rules = InProcessRules()
    state = new_game(rules, seed=55, race_id="human", class_id="wizard")
    p = state.player()
    p.state["skills"] = {}
    p.state["skill_defs"] = {}
    base_d = rules.derive(snapshot_entity(p, state.entities))
    base_price = rules.price(
        Ctx(
            rng=state.rng.stream("p"),
            actor=snapshot_entity(p, state.entities),
            item={"stats": {"value": 100}},
        )
    )
    base_lava = rules.terrain_enter(
        Ctx(rng=state.rng.stream("l"), actor=snapshot_entity(p, state.entities), terrain_id="lava")
    )
    base_lava_dmg = next(op["amount"] for op in base_lava if op["op"] == "damage")
    base_heal = rules.use_item(
        Ctx(
            rng=state.rng.stream("h"),
            actor=snapshot_entity(p, state.entities),
            item={"name": "Potion", "stats": {"heal_hp": 10}},
        )
    )
    base_heal_amt = next(op["amount"] for op in base_heal if op["op"] == "heal")
    base_bolt = rules.ability(
        Ctx(
            rng=state.rng.stream("b"),
            actor=snapshot_entity(p, state.entities),
            target=snapshot_entity(p, state.entities),
            ability_id="arcane_bolt",
        )
    )
    base_pp_cost = -next(
        op["delta"] for op in base_bolt if op["op"] == "mod_stat" and op["stat"] == "pp"
    )

    # Core skills drive real derived and gameplay numbers.
    p.state["skills"] = {
        "athletics": 2,
        "stealth": 3,
        "endurance": 3,
        "lore": 4,
        "perception": 3,
        "persuasion": 3,
        "survival": 4,
        "lockpicking": 3,
    }
    snap = snapshot_entity(p, state.entities)
    boosted_d = rules.derive(snap)
    assert boosted_d["dmg_max"] >= base_d["dmg_max"] + 2
    assert boosted_d["dmg_min"] >= base_d["dmg_min"] + 1
    assert boosted_d["defense"] > base_d["defense"]
    assert boosted_d["crit_threshold"] == 19
    assert boosted_d["armor"] > base_d["armor"]
    assert boosted_d["spell_power"] > base_d["spell_power"]
    assert boosted_d["to_hit"] > base_d["to_hit"]
    assert boosted_d["fov_bonus"] == 1
    assert boosted_d["speed"] > base_d["speed"]

    # Price discount, lava mitigation, healing boost, PP cost reduction.
    new_price = rules.price(
        Ctx(rng=state.rng.stream("p"), actor=snap, item={"stats": {"value": 100}})
    )
    assert new_price < base_price
    lava_ops = rules.terrain_enter(
        Ctx(rng=state.rng.stream("l"), actor=snap, terrain_id="lava")
    )
    assert next(op["amount"] for op in lava_ops if op["op"] == "damage") < base_lava_dmg
    heal_ops = rules.use_item(
        Ctx(
            rng=state.rng.stream("h"),
            actor=snap,
            item={"name": "Potion", "stats": {"heal_hp": 10}},
        )
    )
    assert next(op["amount"] for op in heal_ops if op["op"] == "heal") > base_heal_amt
    bolt_ops = rules.ability(
        Ctx(
            rng=state.rng.stream("b"),
            actor=snap,
            target=snap,
            ability_id="arcane_bolt",
        )
    )
    new_pp_cost = -next(
        op["delta"] for op in bolt_ops if op["op"] == "mod_stat" and op["stat"] == "pp"
    )
    assert new_pp_cost < base_pp_cost

    # FOV expands when perception/sight skill reaches rank 3.
    level = state.levels[state.current_level_id]
    p.state["skills"] = {}
    level.visible.clear()
    update_fov(state, rules.define())
    vis_base = len(level.visible)
    p.state["skills"] = {"perception": 3}
    level.visible.clear()
    update_fov(state, rules.define())
    assert len(level.visible) >= vis_base

    # Legacy bespoke skill names from existing saves infer real effects and show Hero Impact.
    assert (
        resolve_skill_effect(
            {"id": "kettle_patching", "name": "Kettle Patching", "governing_stat": "int"}
        )
        == "recovery"
    )
    assert (
        resolve_skill_effect(
            {"id": "spark_sight", "name": "Spark-Sight", "governing_stat": "wil"}
        )
        == "sight"
    )
    assert (
        resolve_skill_effect(
            {"id": "soot_acrobatics", "name": "Soot Acrobatics", "governing_stat": "dex"}
        )
        == "evasion"
    )
    p.state["skill_defs"] = {
        "spark_sight": {
            "id": "spark_sight",
            "name": "Spark-Sight",
            "governing_stat": "wil",
            "desc": "Spotting faint glows and rooftop ambushes.",
        }
    }
    p.state["skills"] = {"spark_sight": 2}
    rows = player_skill_rows(p, rules.define(), state.world_concept)
    spark = next(r for r in rows if r["id"] == "spark_sight")
    _, bullets = describe_skill_benefit(spark, p, rules.define())
    assert any("Hero Impact" in b and "Vision" in b for b in bullets)


def test_surplus_xp_gives_the_missed_levels() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=9)
    hero = state.player()
    hero.stats.update(level=20.0, xp=26000.0)
    assert check_level_up(state, hero, rules) == 4
    assert hero.stats["level"] == 24
    assert hero.state["pending_stat_pts"] == 4 and hero.state["pending_skill_pts"] == 8

    top = len(rules.define()["xp_table"])
    hero.stats.update(level=float(top), xp=9e6)
    assert check_level_up(state, hero, rules) == 0


def test_a_hero_from_before_levels_cost_more_keeps_the_level() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=9)
    hero = state.player()
    hero.stats.update(level=10.0, xp=1325.0)
    GameEngine(state, rules, BufferScreen(80, 25), settings={})
    assert hero.stats["xp"] == rules.define()["xp_table"][9]
    assert check_level_up(state, hero, rules) == 0 and hero.stats["level"] == 10


def test_floors_beyond_the_strongest_monster_have_strong_ones() -> None:
    from udom.engine.rng import Rng
    from udom.gen.fallback.bsp import generate_bsp

    rdef = InProcessRules().define()
    store = EntityStore()
    generate_bsp("dng:1:9", "Deep", 30, rdef, store, Rng(3), depth=9)
    dangers = {t["id"]: t["danger"] for t in rdef["monster_templates"]}
    found = [dangers[a.template_id] for a in store.actors_on("dng:1:9")]
    assert found and min(found) >= max(dangers.values()) - 2
