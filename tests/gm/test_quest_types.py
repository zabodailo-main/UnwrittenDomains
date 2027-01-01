"""End-to-end tests for boss_bounty, sacrifice, rescue, consecrate, and hunt quests."""

from __future__ import annotations

from pathlib import Path

from tests.gm.test_quests import _beside, _enter, _give, _in_town, _stand_at
from tests.gods.test_prayer_and_laws import _sample_pantheon

from udom.engine.bosses import boss_of, drop_unique
from udom.engine.game import GameEngine
from udom.engine.level import provide_location_level
from udom.engine.loot import _drop
from udom.engine.save import deserialize_state, serialize_state
from udom.gm import quests
from udom.gm.dialogue import greeting
from udom.gods.pantheon import convert_altar, desecrate_altar
from udom.rules.client import STOCK_DIR, InProcessRules, load_rules
from udom.ui.screen import BufferScreen

RULES = InProcessRules()


def _descend_to_boss(state, ow_lvl, ex):
    """Enter a dungeon from ``ow_lvl`` and descend until the last floor with a boss."""
    rdef = RULES.define()
    entered = provide_location_level(state, ow_lvl, ex, rdef)
    assert entered is not None
    lid = entered[0]
    while True:
        lvl = state.levels[lid]
        down = next((e for e in lvl.exits if e.get("kind") == "down"), None)
        if down is None:
            return lvl
        nxt = provide_location_level(state, lvl, down, rdef)
        assert nxt is not None
        lid = nxt[0]


def test_boss_bounty_resets_cleared_dungeon_and_regenerates_boss_and_unique() -> None:
    state, giver = _in_town(seed=7)
    rdef = RULES.define()
    # Keep a single dungeon entrance so the cleared dungeon is guaranteed to be chosen.
    ow_lvl, ex, _ = next(quests._entrances(state, "dungeon"))
    ex_pos = (int(ex["pos"][0]), int(ex["pos"][1]))
    for lvl in state.levels.values():
        if lvl.kind == "overworld_chunk":
            lvl.exits = [
                e
                for e in lvl.exits
                if e.get("loc_kind", "town" if lvl.tile_at(*e["pos"]) == "town_gate" else "dungeon")
                != "dungeon"
                or (lvl.id == ow_lvl.id and tuple(e["pos"]) == ex_pos)
            ]

    # Clear the dungeon's boss once before any bounty quest is taken.
    boss_lvl = _descend_to_boss(state, ow_lvl, ex)
    old_d1_id = str(ex["to_level"])
    old_boss = boss_of(state, boss_lvl.id)
    assert old_boss is not None
    old_unique = drop_unique(state, old_boss, rdef)
    assert old_unique is not None
    state.entities.remove(old_boss.id)
    assert boss_of(state, boss_lvl.id) is None

    # Return to the giver in town and accept a boss_bounty on that cleared dungeon.
    _beside(state, giver)
    quest = quests.offer(state, giver, rdef, kind="boss_bounty")
    assert quest is not None and quest["kind"] == "boss_bounty"
    # Cleared dungeon was reset: old levels gone, exit unlinked, reset_count incremented.
    assert old_d1_id not in state.levels
    assert ex.get("to_level") is None
    assert ex.get("reset_count") == 1

    # Re-entering generates a fresh dungeon population, new named boss, and fresh unique item.
    new_boss_lvl = _descend_to_boss(state, ow_lvl, ex)
    new_d1_id = str(ex["to_level"])
    assert new_d1_id != old_d1_id
    new_boss = boss_of(state, new_boss_lvl.id)
    assert new_boss is not None
    assert new_boss.name == quest["boss_name"]
    assert new_boss.state.get("bounty_quest_id") == quest["id"]

    new_unique = drop_unique(state, new_boss, rdef)
    assert new_unique is not None
    assert new_unique.id != old_unique.id
    assert new_unique.name != old_unique.name

    # Slay the boss -> marker switches back to giver -> turn-in grants XP.
    quests.on_monster_killed(state, new_boss, rdef)
    assert quest["slain"] is True
    _beside(state, giver)
    assert giver.pos is not None
    assert quests.pointer(state) == (giver.pos[1:], False)

    xp_before = state.player().stats.get("xp", 0)
    lines = greeting(state, giver, RULES)
    assert quest["status"] == "done"
    assert any(quest["boss_name"] in ln.text for ln in lines)
    assert state.player().stats.get("xp", 0) > xp_before


def test_sacrifice_quest_grants_world_law_and_shattering_fails(tmp_path: Path) -> None:
    state, giver = _in_town(seed=9)
    state.pantheon = _sample_pantheon()
    rdef = RULES.define()
    quest = quests.offer(state, giver, rdef, kind="sacrifice")
    assert quest is not None and quest["kind"] == "sacrifice"
    altar_pos = (quest["altar_level"], int(quest["altar_pos"][0]), int(quest["altar_pos"][1]))

    # With item in pack, marker points straight to the target altar.
    _give(state, quest)
    _stand_at(state, altar_pos[0], 1, 1)
    assert quests.pointer(state) == (altar_pos[1:], False)

    versions_root = tmp_path / "rules"
    ver_before = state.rules_version
    res = quests.on_altar_sacrificed(
        state,
        quest["god_id"],
        altar_pos,
        quest["template"],
        RULES,
        source_rules_dir=STOCK_DIR,
        versions_root=versions_root,
    )
    assert res is not None and res.accepted and res.new_rules_dir is not None
    assert quest["status"] == "done"
    assert state.rules_version == ver_before + 1
    assert state.codex_history and state.codex_history[-1]["law_id"] == res.law_id
    loaded, _ = load_rules(res.new_rules_dir, is_stock=False, require_manifest=True)
    assert any(lw.get("id") == res.law_id for lw in loaded.laws_metadata())

    # Shattering the target altar fails an open sacrifice quest.
    q2 = quests.offer(state, giver, rdef, kind="sacrifice")
    assert q2 is not None
    a2 = (q2["altar_level"], int(q2["altar_pos"][0]), int(q2["altar_pos"][1]))
    desecrate_altar(state, q2["god_id"], altar_pos=a2)
    assert q2 not in quests.open_quests(state)
    assert q2["status"] == "failed"


def test_rescue_quest_carves_locked_cell_and_frees_prisoner() -> None:
    state, giver = _in_town(seed=11)
    rdef = RULES.define()
    quest = quests.offer(state, giver, rdef, kind="rescue")
    assert quest is not None and quest["kind"] == "rescue"

    # Before entering the dungeon, marker points to the dungeon entrance.
    d_pos = (int(quest["dungeon_pos"][0]), int(quest["dungeon_pos"][1]))
    ow_lvl = state.levels[quest["dungeon_map"]]
    _stand_at(state, ow_lvl.id, 1, 1)
    assert quests.pointer(state) == (d_pos, False)

    ex = ow_lvl.exit_at(*d_pos)
    assert ex is not None
    _enter(state, ow_lvl.id, ex)

    # Entering D1 carves a locked cell and spawns the named peaceful prisoner.
    cell_lvl = state.levels[quest["cell_level"]]
    door = (int(quest["cell_door"][0]), int(quest["cell_door"][1]))
    prisoner = state.entities.require(quest["prisoner_id"])
    assert cell_lvl.tile_at(*door) == "door_locked"
    assert prisoner.name == quest["prisoner"] and prisoner.faction == "peaceful"
    assert quests.pointer(state) == (door, False)

    # Cannot complete while cell door is still locked.
    assert quests.deliver(state, prisoner.id, RULES) is None
    assert quest["status"] == "open"

    # Unlock door, talk to prisoner -> prisoner leaves and hero gets XP.
    cell_lvl.set_tile(*door, "door_open")
    cell_lvl.locks.pop(f"{door[0]},{door[1]}", None)
    assert prisoner.pos is not None
    assert quests.pointer(state) == (prisoner.pos[1:], False)
    xp_before = state.player().stats.get("xp", 0)
    lines = greeting(state, prisoner, RULES)
    assert quest["status"] == "done"
    assert state.entities.get(prisoner.id) is None
    assert state.player().stats.get("xp", 0) > xp_before
    assert any("cell" in ln.text.lower() for ln in lines)


def test_consecrate_quest_completes_with_xp_and_bonus_favor() -> None:
    state, giver = _in_town(seed=13)
    state.pantheon = _sample_pantheon()
    rdef = RULES.define()
    assert len(state.pantheon) >= 2
    quest = quests.offer(state, giver, rdef, kind="consecrate")
    assert quest is not None and quest["kind"] == "consecrate"
    altar_pos = (quest["altar_level"], int(quest["altar_pos"][0]), int(quest["altar_pos"][1]))

    _stand_at(state, altar_pos[0], 1, 1)
    assert quests.pointer(state) == (altar_pos[1:], False)

    favor_before = int(state.piety.get(quest["god_id"], 0))
    xp_before = state.player().stats.get("xp", 0)
    res_c = convert_altar(state, quest["god_id"], altar_pos=altar_pos)
    assert res_c.ok
    done = quests.on_altar_consecrated(state, quest["god_id"], altar_pos, RULES)
    assert done is quest and quest["status"] == "done"
    assert int(state.piety.get(quest["god_id"], 0)) >= favor_before + 12 + 8
    assert state.player().stats.get("xp", 0) > xp_before


def test_hunt_quest_tracks_kills_and_turns_in() -> None:
    state, giver = _in_town(seed=17)
    rdef = RULES.define()
    quest = quests.offer(state, giver, rdef, kind="hunt")
    assert quest is not None and quest["kind"] == "hunt"
    tpl = next(t for t in rdef["monster_templates"] if t["id"] == quest["monster_template"])

    for _ in range(int(quest["target_count"])):
        foe = state.entities.create(
            "actor",
            str(tpl["name"]),
            str(tpl.get("glyph", "m")),
            str(tpl.get("color", "red")),
            template_id=str(tpl["id"]),
            pos=(state.current_level_id, 2, 2),
            faction="hostile",
        )
        quests.on_monster_killed(state, foe, rdef)
        state.entities.remove(foe.id)

    assert int(quest["kills"]) == int(quest["target_count"])
    _beside(state, giver)
    assert giver.pos is not None
    assert quests.pointer(state) == (giver.pos[1:], False)
    xp_before = state.player().stats.get("xp", 0)
    lines = greeting(state, giver, RULES)
    assert quest["status"] == "done"
    assert state.player().stats.get("xp", 0) > xp_before
    assert any(quest["monster_name"] in ln.text for ln in lines)


def _hunt_in_explored_world(seed: int = 17):
    """Return a hunt with one kill, no living prey and no unexplored dungeon floor."""
    state, giver = _in_town(seed=seed)
    rdef = RULES.define()
    quest = quests.offer(state, giver, rdef, kind="hunt")
    assert quest is not None
    for level, ex, _ in list(quests._entrances(state, "dungeon")):
        _descend_to_boss(state, level, ex)
    quest["kills"] = 1
    for foe in _prey(state, quest):
        state.entities.remove(foe.id)
    return state, quest


def _prey(state, quest):
    return [
        e
        for e in state.entities.all()
        if e.kind == "actor"
        and e.template_id == quest["monster_template"]
        and e.faction != "peaceful"
        and not e.state.get("boss")
    ]


def test_a_hunt_without_prey_gets_the_missing_ones_and_names_the_place() -> None:
    state, quest = _hunt_in_explored_world()
    assert quests._goal_tile(state, quest) is None
    quests.settle(state, RULES)
    prey = _prey(state, quest)
    assert len(prey) == quest["target_count"] - 1
    homes = {e.pos[0] for e in prey}
    assert len(homes) == 1
    home = state.levels[homes.pop()]
    assert home.kind == "dungeon" and home.id != state.current_level_id
    assert home.name in quests.next_step(state, quest)
    assert quests.pointer(state) is not None

    quests.settle(state, RULES)
    assert len(_prey(state, quest)) == len(prey)  # Not again while some are alive.


def test_loading_a_save_repairs_a_hunt_without_prey() -> None:
    state, quest = _hunt_in_explored_world()
    loaded = deserialize_state(serialize_state(state))
    GameEngine(loaded, RULES, BufferScreen(106, 30), settings={})
    mine = next(q for q in loaded.quests if q["id"] == quest["id"])
    assert len(_prey(loaded, mine)) == mine["target_count"] - 1


def test_a_hunt_points_to_unexplored_floors_before_new_prey_comes() -> None:
    state, giver = _in_town(seed=17)
    quest = quests.offer(state, giver, RULES.define(), kind="hunt")
    assert quest is not None
    for foe in _prey(state, quest):
        state.entities.remove(foe.id)
    quests.settle(state, RULES)
    assert not _prey(state, quest)
    assert " Look " in quests.next_step(state, quest)


def test_variety_legacy_saves_and_greetings_for_all_kinds() -> None:
    state, giver = _in_town(seed=21)
    rdef = RULES.define()
    state.pantheon = _sample_pantheon()
    quests.explore_around(state, rdef)  # Every kind about an altar needs one of its own.
    kinds = [kind for kind in quests._BUILDERS if kind != "desecrate"]  # Only from priests.
    picked = [quests.offer(state, giver, rdef, kind=kind) for kind in kinds]
    assert all(q is not None for q in picked)

    # Greeting works without KeyError on every offered quest kind.
    for q in picked:
        assert q is not None
        npc = state.entities.get(q["to_id"])
        if npc is not None:
            greeting(state, npc, RULES)

    # Save/load round-trip preserves all quest kinds.
    again = deserialize_state(serialize_state(state))
    assert again.quests == state.quests

    # Legacy quest dict without "kind" behaves as "deliver".
    legacy = {
        "id": 99,
        "status": "open",
        "from": giver.name,
        "from_id": giver.id,
        "to": giver.name,
        "to_id": giver.id,
        "place": "Town",
        "level": state.current_level_id,
        "item": "Iron Shield",
        "template": "iron_shield",
        "source": None,
    }
    assert quests.quest_kind(legacy) == "deliver"
    state.quests = [legacy]
    tpl = next(t for t in rdef["item_templates"] if t["id"] == "iron_shield")
    pos = state.player().pos
    assert pos is not None
    shield = _drop(state, tpl, pos)
    shield.pos = None
    state.player().inventory.append(shield.id)
    assert quests.deliver(state, giver.id, RULES) is legacy
    assert legacy["status"] == "done"
