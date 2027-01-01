"""Tests for dynamic ruleset/character skillsets, level-up picker, and character sheet."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.engine.actions import check_level_up
from udom.engine.entities import EntityStore
from udom.engine.game import GameEngine, new_game
from udom.engine.save import deserialize_state, load_game, save_game, serialize_state
from udom.engine.skills import (
    collect_available_skills,
    describe_skill_benefit,
    describe_stat_benefit,
    pending_points,
    player_skill_rows,
    spend_skill_point,
    spend_stat_point,
    trainable_stats,
)
from udom.gm.adjudicator import apply_gm_ops
from udom.legacy.bones import select_legends_for_world
from udom.legacy.legends import LegendEntry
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


def test_ruleset_skills_are_named_for_the_world() -> None:
    rdef = InProcessRules().define()
    old = {s["id"]: s["name"] for s in collect_available_skills(rdef, {"tech_era": "medieval"})}
    new = {s["id"]: s["name"] for s in collect_available_skills(rdef, {"tech_era": "modern"})}
    assert old["small_guns"] == "Bows & Slings" and new["small_guns"] == "Small Guns"
    assert old.keys() == new.keys()


def test_race_and_class_give_different_skills_that_help_checks() -> None:
    rules = InProcessRules()
    s_fighter = new_game(rules, seed=10, race_id="orc", class_id="fighter")
    s_wizard = new_game(rules, seed=10, race_id="elf", class_id="wizard")
    assert s_fighter.player().state["skills"] == {"melee": 3, "endurance": 1}
    assert s_wizard.player().state["skills"] == {
        "lore": 2,
        "perception": 2,
        "reading": 2,
        "appraisal": 1,
    }

    hero = s_fighter.player()
    margins = []
    for rank in (0, 4):
        hero.state["skills"]["survival"] = rank
        snap = snapshot_entity(hero, s_fighter.entities)
        ctx = Ctx(rng=ApiRng(12345), actor=snap, stat_or_skill="survival", difficulty=10)
        margins.append(rules.skill_check(ctx)["margin"])
    assert margins[1] == margins[0] + 4


def test_level_up_points_gm_xp_and_spend_roundtrip(tmp_path: Path) -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=21)
    player = state.player()
    assert pending_points(player) == (0, 0)

    # Non-combat GM grant_xp immediately triggers level-up & awards points.
    apply_gm_ops(state, [{"op": "grant_xp", "target": player.id, "amount": 40}], rules)
    assert int(player.stats["level"]) == 2
    assert pending_points(player) == (1, 2)
    _, meta = format_status_lines(state, rdef)
    assert "[+LVL]" in meta

    # Spending stat + skill points updates stats/skills cleanly.
    start_str = player.stats["str"]
    assert spend_stat_point(state, "str", rdef)[0]
    assert player.stats["str"] == start_str + 1
    assert spend_skill_point(state, "survival", rdef)[0]
    assert player.state["skills"]["survival"] >= 1
    assert pending_points(player) == (0, 1)

    # Save/load preserves skill ranks and pending points.
    slot = save_game(state, saves_dir=tmp_path)
    loaded = load_game(slot, graveyard_root=tmp_path / "gy")
    lp = loaded.player()
    assert lp.state["skills"]["survival"] == player.state["skills"]["survival"]
    assert pending_points(lp) == (0, 1)

    # Direct check_level_up for another level.
    lp.stats["xp"] = 80.0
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


@pytest.mark.parametrize("by_letter", [False, True])
def test_picker_trains_the_marked_skill_despite_gear_bonuses(by_letter: bool) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=31)
    player = state.player()
    player.state["skills"] = {"endurance": 2}
    player.state["pending_skill_pts"] = 3
    gear = next(e for e in map(state.entities.get, player.equipment.values()) if e is not None)
    gear.stats["skill_stealth_bonus"] = 3.0

    marked: list[str] = []

    class _Watched(BufferScreen):
        def get_key(self) -> str:
            row = next(t for t in self.render_text().splitlines() if t.startswith("  > "))
            marked.append(row.split(") ")[1].split("[")[0].strip())
            # Below the boosted skill and the trained one.
            if len(marked) < 3:
                return "DOWN"
            return row.split(")")[0].split()[-1] if by_letter else "ENTER"

    run_levelup_picker(_Watched(120, 30), state, rules.define())
    assert marked[0] == "Stealth" and marked[1] == "Toughness"
    assert len(set(marked[2:])) == 1
    raised = {k: v for k, v in player.state["skills"].items() if k != "endurance"}
    names = {row["id"]: row["name"] for row in player_skill_rows(player, rules.define())}
    assert {names[k]: v for k, v in raised.items()} == {marked[2]: 3}


def test_upgrade_screen_shows_explanations_and_benefits() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(
        rules,
        seed=44,
        race_id="human",
        class_id="wizard",
    )
    player = state.player()
    player.state["pending_stat_pts"] = 1
    player.state["pending_skill_pts"] = 2

    # Stat benefit helper explains exact mechanics & governed skills.
    wil_def = next(s for s in trainable_stats(rdef) if s["id"] == "wil")
    summary, bullets = describe_stat_benefit(wil_def, rdef, player, state.world_concept)
    assert "energy ability power" in " ".join(bullets)
    assert "Survival" in " ".join(bullets)
    assert summary

    # Skill benefit helper explains meaning, effect, and current->next check bonus.
    rows = player_skill_rows(player, rdef, state.world_concept)
    row = next(r for r in rows if r["id"] == "survival")
    meaning, sk_bullets = describe_skill_benefit(row, player)
    assert "food and water" in meaning
    assert any("Next (rank 1)" in b for b in sk_bullets)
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
        assert "Now (rank" in sk_txt

    # Arrow navigation + ENTER spends stat & skill points cleanly.
    run_levelup_picker(
        BufferScreen(80, 25, keys=["DOWN", "ENTER", "DOWN", "ENTER", "ENTER"]),
        state,
        rdef,
    )
    assert pending_points(player) == (0, 0)


def test_every_skill_domain_has_real_mechanical_hero_impact() -> None:
    from udom.engine.game import update_fov
    from udom.rules.api import Ctx
    from udom.rules.client import snapshot_entity

    rules = InProcessRules()
    state = new_game(rules, seed=55, race_id="human", class_id="wizard")
    p = state.player()
    p.state["skills"] = {}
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
        "melee": 2,
        "first_aid": 2,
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


def test_each_gun_skill_helps_only_its_own_weapons() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=3)
    hero = state.player()
    assert hero.pos is not None
    spot = (hero.pos[0], hero.pos[1] + 3, hero.pos[2])
    foe = state.entities.create(
        "actor", "Foe", "f", "red", pos=spot, stats={"hp": 50.0, "dex": 10.0}
    )
    kinds = {t["id"]: t for t in rdef["item_templates"]}

    def _math(weapon: str, ammo: str, skills: dict[str, int]) -> str:
        hero.state["skills"] = skills
        ctx = Ctx(
            rng=ApiRng(5),
            actor=snapshot_entity(hero, state.entities),
            target=snapshot_entity(foe, state.entities),
            weapon=kinds[weapon],
            item=kinds[ammo],
        )
        return next(o["math"] for o in rules.ranged(ctx) if o["op"] == "damage")

    for weapon, ammo, own, other in (
        ("short_bow", "iron_arrow", "small_guns", "big_guns"),
        ("heavy_crossbow", "steel_bolt", "big_guns", "small_guns"),
    ):
        plain = _math(weapon, ammo, {})
        assert _math(weapon, ammo, {own: 5}) != plain
        assert _math(weapon, ammo, {other: 5}) == plain
        assert _math(weapon, ammo, {"melee": 5}) == plain


def test_first_aid_is_learned_and_can_fail() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=3, class_id="fighter")
    hero = state.player()
    assert "first_aid" not in hero.state["abilities"]
    hero.state["pending_skill_pts"] = 1
    assert spend_skill_point(state, "first_aid", rdef)[0]
    assert "first_aid" in hero.state["abilities"]

    def _heals(rank: int) -> list[float]:
        hero.state["skills"] = {"first_aid": rank}
        out = []
        for seed in range(200):
            ctx = Ctx(
                rng=ApiRng(seed),
                actor=snapshot_entity(hero, state.entities),
                ability_id="first_aid",
            )
            ops = rules.ability(ctx)
            # A failure costs, too.
            assert any(o["op"] == "mod_stat" and o["delta"] < 0 for o in ops)
            out += [o["amount"] for o in ops if o["op"] == "heal"]
        return out

    novice, medic = _heals(1), _heals(8)
    assert 60 < len(novice) < 130 < len(medic) < 200
    assert min(medic) > max(novice)


def test_invented_skills_are_refunded_once() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=3)
    hero = state.player()
    hero.state["skills"] = {"spark_sight": 2, "lore": 3}
    hero.state["skill_defs"] = {"spark_sight": {"id": "spark_sight"}}
    for _ in range(2):
        GameEngine(state, rules, BufferScreen(80, 25))
        assert pending_points(hero) == (0, 5)
        assert hero.state["skills"] == {}
    state.world_concept["world_skills"] = [{"id": "spark_sight"}]
    assert "world_skills" not in deserialize_state(serialize_state(state)).world_concept


def test_surplus_xp_gives_the_missed_levels() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=9)
    hero = state.player()
    hero.stats.update(level=20.0, xp=15000.0)
    assert check_level_up(state, hero, rules) == 4
    assert hero.stats["level"] == 24
    assert hero.state["pending_stat_pts"] == 4 and hero.state["pending_skill_pts"] == 8


def test_reaching_the_highest_level_wins_the_run() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=9)
    hero = state.player()
    table = rules.define()["xp_table"]
    hero.stats.update(level=39.0, xp=float(table[39]))
    assert check_level_up(state, hero, rules) == 1
    assert hero.stats["level"] == 40 and state.alive and not state.won
    hero.stats["xp"] = 9e6
    assert check_level_up(state, hero, rules) == 1
    assert hero.stats["level"] == len(table) == 41 and state.won and not state.alive
    assert [e["summary"] for e in state.chronicle if "victory" in e["tags"]]
    assert check_level_up(state, hero, rules) == 0

    data = serialize_state(state)
    assert deserialize_state(data).won
    legend = LegendEntry.from_dict(LegendEntry.from_game_state(state).to_dict())
    assert legend.won
    assert select_legends_for_world([legend], state.rng.stream("bones")) == []
    del data["won"]  # Saves from before the victory existed.
    assert not deserialize_state(data).won


def test_floors_beyond_the_strongest_monster_have_strong_ones() -> None:
    from udom.engine.rng import Rng
    from udom.gen.fallback.bsp import generate_bsp

    rdef = InProcessRules().define()
    store = EntityStore()
    generate_bsp("dng:1:9", "Deep", 30, rdef, store, Rng(3), depth=9)
    dangers = {t["id"]: t["danger"] for t in rdef["monster_templates"]}
    found = [dangers[a.template_id] for a in store.actors_on("dng:1:9")]
    assert found and min(found) >= max(dangers.values()) - 2
