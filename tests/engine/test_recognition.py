"""Tests for unknown things, reading, books and the gifts of the gods."""

from __future__ import annotations

import json

import pytest

from udom.engine.actions import equip, pickup, use_item
from udom.engine.books import book_in_container, books_for_sale, forge_book, forge_rare_book
from udom.engine.game import GameEngine, GameState, new_game
from udom.engine.items import format_item_label
from udom.engine.recognition import disguise, is_unknown, reading_aid, recognize, study_pack
from udom.engine.rng import Rng
from udom.engine.skills import settle_literacy, skill_ranks
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gen.pipeline import DEFAULT_PANTHEON
from udom.gen.validators.patch import validate_law_patch
from udom.gm.context import pack_gm_context
from udom.gods.prayer import OFFLINE_BOONS, select_offline_boon, select_quest_boon
from udom.rules.client import InProcessRules
from udom.rules.content import apply_content, clean_content
from udom.rules.gifts import save_from_death, sync_gifts
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
RDEF = RULES.define()


@pytest.fixture
def state() -> GameState:
    return new_game(RULES, seed=11, pantheon=list(DEFAULT_PANTHEON))


def _find(state: GameState, tid: str, *, carried: bool = True):
    tpl = next(t for t in RDEF["item_templates"] if t["id"] == tid)
    hero = state.player()
    item = spawn_entity_from_template(state.entities, "item", tpl, *hero.pos)
    disguise(state, item, RDEF)
    if carried:
        item.pos = None
        hero.inventory.append(item.id)
    return item


def _ranks(state: GameState, **ranks: int) -> None:
    state.player().state["skills"].update(ranks)


def test_a_found_potion_is_unknown_and_drinking_tells(state: GameState) -> None:
    first, second = _find(state, "haste_potion"), _find(state, "haste_potion")
    assert is_unknown(first) and first.name == second.name
    assert "Quicksilver" not in first.name and "not recognized" in format_item_label(first)
    assert use_item(state, state.player().id, first.id, RULES).ok
    assert not is_unknown(second) and second.name == "Quicksilver Draught"
    assert not is_unknown(_find(state, "haste_potion"))


def test_appraisal_and_int_decide_and_the_pack_is_studied_again(state: GameState) -> None:
    item = _find(state, "bless_potion", carried=False)
    state.player().stats["int"] = 1
    item.state["unknown"]["tried"] = 5
    pickup(state, state.player_id, item.id, rules_def=RDEF)
    assert is_unknown(item)
    state.player().stats["int"] = 18
    _ranks(state, appraisal=10)
    for _ in range(3):  # The same chance gives only one try.
        study_pack(state, RDEF)
    rolls = [m for m in state.messages if m.text.startswith("Recognize roll")]
    assert len(rolls) == 1 and "95%" in rolls[0].text


def test_the_game_master_does_not_give_an_unknown_thing_away(state: GameState) -> None:
    item = _find(state, "ring_might")
    told = json.dumps(
        next(e for e in pack_gm_context(state, RULES)["inventory"] if e["id"] == item.id)
    )
    assert "might" not in told.lower() and "not recognized" in told
    recognize(state, item)
    assert "Unknown" not in item.name


def test_a_scroll_needs_reading_and_is_kept_without_it(state: GameState) -> None:
    hero = state.player()
    scroll = _find(state, "scroll_reveal")
    hero.state["literate"] = False
    hero.state["skills"].pop("reading", None)
    assert not use_item(state, hero.id, scroll.id, RULES).ok
    assert scroll.id in hero.inventory and is_unknown(scroll)
    law = {"id": "page", "gifts": {"skill": "reading", "ranks": 1}}
    sync_gifts(state, [law], RDEF)
    assert use_item(state, hero.id, scroll.id, RULES).ok


def test_gear_that_helps_to_read_is_named(state: GameState) -> None:
    hero = state.player()
    scroll = _find(state, "scroll_reveal")
    hero.state["literate"] = False
    hero.state["skills"].pop("reading", None)
    blade, ring = (_find(state, t) for t in ("long_sword", "ring_might"))
    blade.name, blade.stats["skill_reading_bonus"] = "Grail Blade", 3.0
    ring.stats["skill_reading_bonus"] = 5.0
    assert is_unknown(ring)  # Naming it would tell what it does.

    def refusal() -> str:
        assert not use_item(state, hero.id, scroll.id, RULES).ok
        return state.messages[-1].text

    assert "Equip your Grail Blade to read it: it gives +3 Reading." in refusal()
    assert reading_aid(state, 4, RDEF) == ""
    equip(state, hero.id, blade.id, RDEF, rules=RULES)
    assert reading_aid(state, 4, RDEF) == ""  # It is in use already.
    assert use_item(state, hero.id, scroll.id, RULES).ok
    scroll = _find(state, "scroll_reveal")
    hero.equipment.clear()
    hero.inventory.remove(blade.id)
    assert "Gear with Reading" in refusal()


@pytest.mark.parametrize(
    ("race", "reads"),
    [
        ({"name": "Super Mutant"}, False),
        ({"name": "Khajiit", "desc": "Cat-like traders"}, True),
        ({"name": "Khajiit", "kind": "beast"}, False),
        ({"name": "Protectron", "kind": "machine"}, True),
    ],
)
def test_who_can_read(state: GameState, race: dict, reads: bool) -> None:
    hero = state.player()
    hero.state.pop("literate")
    hero.state["race"] = "x"
    assert settle_literacy(hero, {"races": [{"id": "x", **race}]}) is reads
    assert bool(skill_ranks(hero.state)["reading"]) is reads


def test_books_teach_serve_and_raise(state: GameState) -> None:
    hero = state.player()
    books = {}
    for i in range(30):
        book = forge_book(state, Rng(i), RDEF)
        books.setdefault("ability" if book.state.get("ability") else "god", book)
    books["attr"] = forge_rare_book(state, Rng(3), RDEF)
    hero.inventory += [b.id for b in books.values()]
    assert not use_item(state, hero.id, books["ability"].id, RULES).ok  # Too hard for a beginner.
    assert books["ability"].id in hero.inventory
    _ranks(state, reading=5)
    attr, before = books["attr"].state["attr"], dict(hero.stats)
    for book in books.values():
        assert use_item(state, hero.id, book.id, RULES).ok
        assert book.id not in hero.inventory
    assert books["ability"].state["ability"] in hero.state["abilities"]
    assert state.piety[books["god"].state["god"]] > 0
    assert hero.stats[attr] == before[attr] + 2
    again = forge_book(state, Rng(1), {**RDEF, "abilities": []})
    again.state.update(ability=books["ability"].state["ability"])
    hero.inventory.append(again.id)
    assert not use_item(state, hero.id, again.id, RULES).ok and again.id in hero.inventory


def test_books_are_not_for_the_early_game(state: GameState) -> None:
    hero = state.player()
    box = state.entities.create("item", "Chest", "&", "yellow", state={"danger": 2, "main": True})
    assert not any(book_in_container(state, box, Rng(i), RDEF) for i in range(50))
    assert not books_for_sale(state, hero, 1, RDEF)
    box.state["rare_book"] = True
    assert book_in_container(state, box, Rng(1), RDEF).state["unique"]
    offers = []
    for turn in range(40):
        state.turn = turn
        hero.state.pop("had_rare_book", None)
        offers += books_for_sale(state, hero, 7, RDEF)
    rare = [b for b in offers if b.state.get("unique")]
    assert rare and len(rare) < len(offers)
    assert all(b.state["asking"] >= 3000 for b in rare)


def test_a_world_can_rename_and_reprice_its_books(state: GameState) -> None:
    raw = {"books": {"ability": {"name": "Holotape {}", "value": 900, "reading": 99}}}
    own = apply_content(RDEF, clean_content(raw, RDEF))
    book = next(b for i in range(20) if (b := forge_book(state, Rng(i), own)).state.get("ability"))
    assert book.name.startswith("Holotape ") and book.stats["value"] == 900
    assert book.state["reading"] == RDEF["books"]["ability"]["reading"]


def test_every_offline_boon_is_a_valid_law_and_gifts_come_and_go(state: GameState) -> None:
    for boon in OFFLINE_BOONS.values():
        assert validate_law_patch(boon, [], god_id="solen").ok, boon["law_id"]
    assert select_offline_boon("Teach me a skill", "solen")["gifts"]["skill"] == "random"
    assert select_offline_boon("let me read", "solen")["gifts"]["skill"] == "reading"
    laws: list[dict] = []
    for _ in range(9):
        boon = select_quest_boon(DEFAULT_PANTHEON[0], laws)
        assert validate_law_patch(boon, laws, god_id="solen").ok
        laws.append({**boon, "id": boon["law_id"]})
    hero = state.player()
    top, ranks = hero.stats["hp_max"], skill_ranks(hero.state)
    laws = [{"id": "a", "gifts": {"hp_max": 10, "skill": "random", "ranks": 2}}]
    sync_gifts(state, laws, RDEF)
    sync_gifts(state, laws, RDEF)
    assert hero.stats["hp_max"] == top + 10
    assert sum(skill_ranks(hero.state).values()) == sum(ranks.values()) + 2
    sync_gifts(state, [], RDEF)
    assert hero.stats["hp_max"] == top and skill_ranks(hero.state) == ranks


def test_a_law_cannot_give_too_much() -> None:
    boon = {**OFFLINE_BOONS["vigor"], "gifts": {"hp_max": 500}}
    assert not validate_law_patch(boon, [], god_id="solen").ok
    empty = {**OFFLINE_BOONS["vigor"], "gifts": {}}
    assert not validate_law_patch(empty, [], god_id="solen").ok


def test_last_breath_saves_once(state: GameState) -> None:
    sync_gifts(state, [{"id": "b", "gifts": {"last_breath": 1}}], RDEF)
    state.player().stats["hp"] = 0
    assert save_from_death(state, "hp") and state.player().stats["hp"] > 0
    assert not save_from_death(state, "hp")


def test_an_older_hero_keeps_knowing_what_they_carry(state: GameState) -> None:
    hero = state.player()
    potion = _find(state, "antidote")
    recognize(state, potion)
    for key in ("literate", "known_items"):
        hero.state.pop(key)
    GameEngine(state, RULES, BufferScreen(80, 25, keys=["Q", "y"]))
    assert hero.state["literate"] and "antidote" in hero.state["known_items"]
