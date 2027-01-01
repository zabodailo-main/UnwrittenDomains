"""Mandatory check: the current code must work with the player's five latest saves.

It works on copies. Saves are private, so they are read from this computer and never committed.
Without saves, for example in a fresh clone, there is nothing to check and the tests are skipped.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from udom.config import saves_dir
from udom.engine.actions import move_or_bump, terrain_map, use_ability
from udom.engine.fov import has_line_of_sight
from udom.engine.game import GameEngine, GameState, update_fov
from udom.engine.save import list_saves, load_game, save_game, state_hash
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm import quests, rumors
from udom.gm.autopilot import parse_order
from udom.rules.client import RulesInterface, load_rules
from udom.ui.keymap import ROW_LETTERS
from udom.ui.screen import BufferScreen

COUNT = 5
# Read at import, because the shared fixture points the game's folders elsewhere during a test.
LATEST = [Path(meta["path"]) for meta in list_saves(saves_dir())[:COUNT]]
AIMED = {"arcane_bolt", "smite", "cinder_burst", "piercing_shot"}
SCREENS = ["b", "@", "K", "J", "M", "C", "z", "X", "/", "?"]
WALK = ["UP", "RIGHT", "DOWN", "LEFT", "7", "3", "9", "1", *"yuihknm,", ".", "."]
WALK += ["g", "ESC", "ESC", "G", "ESC", "ESC", "l", "ESC", "ESC", "L", "ESC", "ESC"]
WALK += ["j", "ESC", "ESC", "5", "ESC", "ESC", "x", "k", "k", "j", "ESC", "ESC", "ESC"]

pytestmark = pytest.mark.parametrize("save", LATEST, ids=lambda path: path.name)


def _open(save: Path, tmp_path: Path) -> tuple[GameState, RulesInterface]:
    """Load a copy of a save with a copy of its world's rules, as the game does."""
    run = tmp_path / "saves" / save.name
    run.mkdir(parents=True)
    for file in save.iterdir():
        if file.is_file():
            shutil.copy2(file, run)
    state = load_game(run, graveyard_root=tmp_path / "graveyard")
    if not state.rules_dir:
        return state, load_rules(is_stock=True)[0]
    rules_dir = tmp_path / "rules"
    shutil.copytree(state.rules_dir, rules_dir)
    state.rules_dir = str(rules_dir)
    rules, warning = load_rules(rules_dir, is_stock=False, require_manifest=True)
    assert warning is None
    return state, rules


def _strengthen(state: GameState) -> None:
    """Keep the hero alive, whatever the save's situation is."""
    state.player().stats.update(hp=9999.0, hp_max=9999.0, pp=999.0, pp_max=999.0)
    state.player().state["needs"] = {"food": 100.0, "water": 100.0, "sleep": 100.0}


class _Nurse(BufferScreen):
    """Heals the hero before each key. Hits cost a share of the health, so much isn't enough."""

    patient: GameState

    def get_key(self) -> str:
        if self.patient.alive:
            _strengthen(self.patient)
        return super().get_key()


def test_it_loads_and_saves_without_a_loss(save: Path, tmp_path: Path) -> None:
    state, _ = _open(save, tmp_path)
    again = load_game(save_game(state, tmp_path / "again"), graveyard_root=tmp_path / "graveyard")
    assert state_hash(again) == state_hash(state)


@pytest.mark.parametrize("size", [(80, 25), (149, 39)], ids=["small", "wide"])
def test_it_can_be_played(save: Path, size: tuple[int, int], tmp_path: Path) -> None:
    state, rules = _open(save, tmp_path)
    _strengthen(state)
    turn = state.turn
    keys = [k for key in SCREENS for k in (key, "ESC", "ESC")] + WALK * 3
    screen = _Nurse(*size, keys=keys)
    screen.patient = state
    engine = GameEngine(state, rules, screen, settings={})
    engine.run()
    assert not screen._keys and state.alive and state.turn > turn
    again = load_game(save_game(state, tmp_path / "again"), graveyard_root=tmp_path / "graveyard")
    assert state_hash(again) == state_hash(state)


def test_its_hero_can_fight_with_every_ability(save: Path, tmp_path: Path) -> None:
    state, rules = _open(save, tmp_path)
    GameEngine(state, rules, BufferScreen(), settings={})
    rdef = rules.define()
    hero, level = state.player(), state.current_level()
    assert hero.pos is not None
    x, y = hero.pos[1], hero.pos[2]
    spot = next(
        (x + dx, y + dy)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        if (dx or dy)
        and level.in_bounds(x + dx, y + dy)
        and level.is_passable(x + dx, y + dy, terrain_map(rdef))
        and has_line_of_sight(level, (x, y), (x + dx, y + dy), terrain_map(rdef))
        and state.entities.actor_at(level.id, x + dx, y + dy) is None
    )
    foe = spawn_entity_from_template(
        state.entities, "actor", rdef["monster_templates"][0], level.id, *spot
    )
    foe.stats.update(hp=99999.0, hp_max=99999.0)
    for ability in rdef["abilities"]:
        _strengthen(state)
        seen = state.next_seq()
        assert use_ability(state, hero.id, ability["id"], spot, rules).ok, ability["id"]
        log = " ".join(m.text for m in state.messages if m.seq >= seen)
        assert ("(miss 1-" in log) == (ability["id"] in AIMED), ability["id"]
    assert move_or_bump(state, hero.id, spot[0] - x, spot[1] - y, rules).ok
    assert foe.stats["hp"] < 99999.0


def test_abilities_aim_at_the_closest_enemy(save: Path, tmp_path: Path) -> None:
    state, rules = _open(save, tmp_path)
    rdef = rules.define()
    hero, level = state.player(), state.current_level()
    assert hero.pos is not None
    for actor in state.entities.actors_on(level.id):
        if actor.id != hero.id:
            state.entities.remove(actor.id)
    x, y = hero.pos[1], hero.pos[2]
    spot = next(
        (x + dx, y + dy)
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
        if (dx or dy)
        and level.in_bounds(x + dx, y + dy)
        and level.is_passable(x + dx, y + dy, terrain_map(rdef))
        and has_line_of_sight(level, (x, y), (x + dx, y + dy), terrain_map(rdef))
    )
    foe = spawn_entity_from_template(
        state.entities, "actor", rdef["monster_templates"][0], level.id, *spot
    )
    foe.stats.update(hp=99999.0, hp_max=99999.0)
    aimed = [a for a in rdef["abilities"] if a.get("targeting", "self") != "self"]
    hero.state["abilities"] = [a["id"] for a in aimed]
    for idx, ability in enumerate(aimed):
        _strengthen(state)
        update_fov(state, rdef)
        screen = BufferScreen(keys=[ROW_LETTERS[idx], "ENTER"])
        engine = GameEngine(state, rules, screen, settings={"gm_chat_pinned": False})
        assert engine.handle_player_key("z") > 0 and not screen._keys, ability["id"]


def test_people_know_rumors_that_can_be_followed(save: Path, tmp_path: Path) -> None:
    state, rules = _open(save, tmp_path)
    rdef = rules.define()
    for teller in range(quests.MAX_OPEN + 2):
        rumors.hear(state, f"Teller {teller}", 900_000 + teller, rdef)
    assert len(quests.open_quests(state)) == quests.MAX_OPEN
    mine = [q for q in quests.open_quests(state) if rumors.is_rumor(q)]
    assert mine
    for quest in mine:
        assert quests._goal_tile(state, quest) is not None and quests.next_step(state, quest)
        assert quest["item"] in quest["story"] and quest["place"] in quest["story"]
    again = load_game(save_game(state, tmp_path / "again"), graveyard_root=tmp_path / "graveyard")
    assert state_hash(again) == state_hash(state)
    GameEngine(state, rules, BufferScreen(80, 25, keys=["J", "ESC", "ESC"]), settings={}).run()


def test_its_floor_can_be_looted_and_explored(save: Path, tmp_path: Path) -> None:
    state, rules = _open(save, tmp_path)
    level = state.current_level()
    engine = GameEngine(state, rules, BufferScreen(), settings={})
    order = parse_order(state, rules.define(), "loot, don't stop until whole level is explored")
    assert order is not None and order.explore
    words = ""
    for _ in range(30):  # An injury, hunger or a new status stops it, as it should.
        _strengthen(state)
        # Others arrive during the walk, and one in the way rightly stops it.
        for actor in state.entities.actors_on(level.id):
            if actor.id != state.player_id:
                state.entities.remove(actor.id)
        words = engine._run_autopilot(order, lambda _status: None)
        if "no more dark places" in words:
            break
    assert "no more dark places" in words and state.current_level_id == level.id
