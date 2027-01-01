"""Tests for clear item stats across inventory, actions, look, GM context, and mentions."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from udom.engine.actions import drop, equip, look_at, pickup, unequip
from udom.engine.game import GameEngine, new_game
from udom.engine.items import annotate_item_mentions, format_item_stats, is_ranged_item
from udom.gm.context import pack_gm_context
from udom.gm.illustrator import Illustrator
from udom.gm.narrator import build_tactical_advice, scan_visible_situation
from udom.rules.api import Snapshot
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.inventory import (
    ItemPane,
    _detail_lines,
    draw_scrollbar,
    pick_item,
    render_inventory,
)
from udom.ui.views.trade import render_trade


def test_format_item_stats_covers_all_categories() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    by_id = {t["id"]: t for t in rdef["item_templates"]}

    assert "Dmg 3-7" in format_item_stats(by_id["short_sword"], rules_def=rdef)
    assert "+1 Hit" in format_item_stats(by_id["short_sword"], rules_def=rdef)
    assert "Rng 7" in format_item_stats(by_id["short_bow"], rules_def=rdef)
    assert "+2 INT" in format_item_stats(by_id["oak_staff"], rules_def=rdef)
    assert "+2 Arm" in format_item_stats(by_id["wooden_shield"], rules_def=rdef)
    assert "+14 HP" in format_item_stats(by_id["healing_potion"], rules_def=rdef)
    assert "+12 PP" in format_item_stats(by_id["spirit_potion"], rules_def=rdef)
    assert "Cures poison/bleed" in format_item_stats(by_id["antidote"], rules_def=rdef)
    assert "+40% Speed for 12t" in format_item_stats(by_id["haste_potion"], rules_def=rdef)
    assert "+5 Arm & +2 Hit for 15t" in format_item_stats(by_id["bless_potion"], rules_def=rdef)
    assert "12 AoE Fire" in format_item_stats(by_id["scroll_flame"], rules_def=rdef)
    assert "Reveal r12" in format_item_stats(by_id["scroll_reveal"], rules_def=rdef)
    assert "+25 Au" in format_item_stats(by_id["gold_pouch"], rules_def=rdef)

    custom = {"name": "Star Shard", "stats": {"crit_bonus": 2, "value": 50}}
    assert "crit_bonus +2" in format_item_stats(custom, rules_def=rdef)
    assert "50 Au" in format_item_stats(custom, rules_def=rdef, include_value=True)


def test_the_shown_effects_of_potions_match_the_rules() -> None:
    rules = InProcessRules()
    plain = Snapshot(id=1, kind="actor", name="H", stats={"speed": 100.0})
    was = rules.derive(plain)
    blessed = rules.derive(replace(plain, statuses={"blessed": {"turns": 3}}))
    assert (blessed["armor"] - was["armor"], blessed["to_hit"] - was["to_hit"]) == (5, 2)
    assert rules.derive(replace(plain, statuses={"hasted": {"turns": 3}}))["speed"] == 140


def test_inventory_stats_line_up_after_long_names() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=21, race_id="human", class_id="fighter")
    player = state.player()
    pack = [state.entities.require(i) for i in player.inventory]
    next(e for e in pack if e.template_id == "healing_potion").name = "Leviathan Bone-Dart of Deep"

    starts: set[int] = set()
    # The long name is scrolled out of view in the last case and still sets the column.
    for h, cursor in ((25, None), (7, 0)):
        scr = BufferScreen(120, h)
        render_inventory(scr, state, rules_def=rdef, cursor=cursor)
        rows = [r for r in map(scr.row_text, range(h)) if " Au)" in r]
        assert len(rows) > 1
        assert ("Leviathan" in scr.render_text()) is (h == 25)
        lead = len("! Leviathan Bone-Dart of Deep")
        starts |= {r.rindex("  (") for r in rows}
        if h == 25:
            longest = next(r for r in rows if "Leviathan" in r)
            assert starts == {longest.index("Leviathan") - 2 + lead}
    assert len(starts) == 1


def test_inventory_has_sections_and_groups_identical_items() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=21, race_id="human", class_id="fighter")
    player = state.player()
    by_name = {state.entities.require(i).name: state.entities.require(i) for i in player.inventory}

    def _more(name: str, **changes: Any) -> int:
        old = by_name[name]
        new = state.entities.create(
            "item", old.name, old.glyph, old.color, template_id=old.template_id,
            tags=set(old.tags), stats=dict(old.stats), state=changes,
        )
        player.inventory.append(new.id)
        return new.id

    sword = state.entities.require(player.equipment["main_hand"])
    food = next(i for i in by_name.values() if i.glyph == "%")
    spare = _more(sword.name)
    _more(food.name)
    odd = _more(food.name, desc="Bitten once")

    scr = BufferScreen(100, 30)
    ids = render_inventory(scr, state, rules_def=rdef)
    text = scr.render_text()
    heads = ["Equipped", "Weapons", "Food and drink", "Potions, scrolls and books"]
    assert sorted(heads, key=text.index) == heads
    assert "Apparel" not in text
    # Items are indented below their title.
    title, item = (
        next(row for row in text.split("\n") if part in row)
        for part in ("Food and drink", f"{food.name} x2")
    )
    assert item.index(food.glyph) == title.index("Food") + 2
    assert f"{food.name} x2" in text and " each)" in text
    # A worn item never joins a pile, and an item that differs has its own row.
    assert f"{sword.name} x2" not in text
    assert ids.index(sword.id) < ids.index(spare) < ids.index(food.id) < ids.index(odd)
    assert len(ids) == len(player.inventory) - 1

    # Every row can be reached with the arrows, also when the list scrolls. Letters do nothing.
    for n, iid in enumerate(ids):
        small = BufferScreen(60, 9, keys=["a", *["DOWN"] * n, "z", "ENTER"])
        assert pick_item(small, state, rdef)[0] == iid
        assert any(f">{e.glyph} {e.name}" in small.render_text().replace("*", ">")
                   for e in [state.entities.require(iid)])

    # Dropping from a pile takes one of it.
    assert drop(state, player.id, food.id).ok
    render_inventory(scr, state, rules_def=rdef)
    assert f"{food.name} x2" not in scr.render_text() and food.name in scr.render_text()


def test_ammo_has_its_own_section() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=5, class_id="archer")
    scr = BufferScreen(100, 40)
    render_inventory(scr, state, rules_def=rdef)
    text = scr.render_text()
    assert text.index("Ammo and throwables") < text.index("Iron Arrow x24")
    assert "│" not in text and "█" not in text


def test_scrollbar_shows_size_and_place_in_the_list() -> None:
    def _bar(first: int, total: int, height: int = 10) -> str:
        scr = BufferScreen(3, height)
        draw_scrollbar(scr, 1, 0, height, first, total)
        return "".join(scr.row_text(y)[1:2] or " " for y in range(height))

    assert _bar(0, 10).strip() == ""
    assert _bar(0, 20) == "█" * 5 + "│" * 5
    assert _bar(10, 20) == "│" * 5 + "█" * 5
    assert _bar(0, 1000) == "█" + "│" * 9
    # Next to an end, the bar doesn't claim that the list ends there.
    assert _bar(1, 1000)[0] == "│" and _bar(989, 1000)[-1] == "│"


def _full_pack() -> tuple[InProcessRules, Any]:
    rules = InProcessRules()
    state = new_game(rules, seed=5, class_id="archer")
    for n, tpl in enumerate(rules.define()["item_templates"][:30]):
        item = state.entities.create(
            "item", tpl["name"], tpl["glyph"], "white", template_id=tpl["id"],
            tags=set(tpl.get("tags", ())), stats=dict(tpl.get("stats", {})), state={"n": n},
        )
        state.player().inventory.append(item.id)
    return rules, state


@pytest.mark.parametrize(("w", "h"), [(80, 25), (106, 30), (154, 41), (184, 34)])
@pytest.mark.parametrize("beside", [False, True])
def test_scrollbar_has_a_home_and_touches_no_text(w: int, h: int, beside: bool) -> None:
    rules, state = _full_pack()
    pane = ItemPane(rules) if beside else None
    bars: set[int] = set()
    for cursor in (0, 15, 31):
        scr = BufferScreen(w, h)
        render_inventory(scr, state, rules_def=rules.define(), cursor=cursor, pane=pane)
        rows = [scr.row_text(y).ljust(w) for y in range(2, h - 2)]
        bar = next(row.index("█") for row in rows if "█" in row)
        bars.add(bar)
        assert all(row[bar] in "█│" and row[bar - 1] == row[bar + 1] == " " for row in rows)
    assert len(bars) == 1
    if beside and w > 100:
        assert w // 3 < bars.pop() < w * 2 // 3
    else:
        # Beside the frame, not in the middle of the screen.
        assert w - 1 - bars.pop() <= 4


@pytest.mark.parametrize(("w", "h"), [(70, 20), (154, 25)])
def test_trade_scrollbar_touches_no_price(w: int, h: int) -> None:
    rules, state = _full_pack()
    merchant = state.entities.create("npc", "Trader", "t", "magenta")
    scr = BufferScreen(w, h)
    render_trade(scr, state, merchant, rules, selling=True, cursor=10)
    rows = [row for y in range(h) if "█" in (row := scr.row_text(y).ljust(w))]
    assert rows
    for row in rows:
        bar = row.index("█")
        assert row[bar - 1] == row[bar + 1] == " "


def test_pane_shows_the_item_under_the_cursor() -> None:
    rules, state = _full_pack()
    rdef = rules.define()
    asked: list[str] = []

    def _picture(item: Any) -> tuple[None, str]:
        asked.append(item.name)
        return None, "Picture: a sketch"

    scr = BufferScreen(154, 41, keys=["DOWN", "ESC"])
    pick_item(scr, state, rdef, pane=ItemPane(rules, _picture))
    bar = next(scr.row_text(y).index("█") for y in range(2, 39) if "█" in scr.row_text(y))
    side = "\n".join(scr.row_text(y)[bar + 1 :] for y in range(2, 39))
    assert asked[-1] in side and "Picture: a sketch" in side and "in use now" in side
    assert len(set(asked)) == 2

    # The waterskin isn't an item, and an empty list has nothing to show.
    render_inventory(scr, state, rules_def=rdef, cursor=-1, water="Drink", pane=ItemPane(rules))
    assert "Water" in scr.row_text(2)
    render_inventory(
        scr, state, rules_def=rdef, item_filter=lambda _: False, pane=ItemPane(rules)
    )
    assert "(Your pack is empty.)" in scr.render_text()


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("hand_cannon", ["Skill: Big Guns, your rank 0"]),
        ("short_bow", ["Skill: Small Guns, your rank 4"]),
        ("throwing_knife", ["Skill: Small Guns, your rank 4"]),
        ("short_sword", ["Skill: Melee, your rank 2"]),
        ("spear", ["Skill: Melee, your rank 2", "Skill when thrown: Small Guns, your rank 4"]),
        ("iron_arrow", []),
        ("healing_potion", []),
    ],
)
def test_the_item_window_names_the_skill_of_a_weapon(template: str, expected: list[str]) -> None:
    rules = InProcessRules()
    state = new_game(seed=3, rules=rules, world_concept={"tech_era": "modern"})
    state.player().state["skills"] = {"small_guns": 4, "melee": 2}
    tpl = next(t for t in rules.define()["item_templates"] if t["id"] == template)
    item = state.entities.create(
        "item", tpl["name"], "}", "white", template_id=template, tags=set(tpl["tags"]),
        stats=dict(tpl["stats"]),
    )
    lines = [text for text, _ in _detail_lines(state, item, rules, 60)]
    assert [text for text in lines if text.startswith("Skill")] == expected


def test_moving_through_the_inventory_starts_no_drawing() -> None:
    rules, state = _full_pack()
    scr = BufferScreen(154, 41, keys=["DOWN", "DOWN", "ESC"])
    engine = GameEngine(state, rules, scr, settings={"auto_illustrate_mentions": True})
    draws: list[bool] = []

    def _picture_for(*_: Any, draw: bool = True) -> tuple[None, str]:
        draws.append(draw)
        return None, ""

    engine.illustrator.picture_for = _picture_for  # type: ignore[method-assign]
    assert engine._run_inventory() == 0
    assert draws and not any(draws)
    # Opening an item still draws it.
    scr = BufferScreen(154, 41, keys=["ENTER", "ESC", "ESC"])
    engine.screen = scr
    engine._run_inventory()
    assert any(draws)


def test_inventory_and_action_messages_show_item_stats() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=21, race_id="human", class_id="fighter")
    player = state.player()
    assert player.pos is not None
    lid, px, py = player.pos

    # Inventory shows stats cleanly across 80x25 and 120x25 with balanced brackets.
    for w, h in ((80, 25), (120, 25)):
        scr = BufferScreen(w, h)
        render_inventory(scr, state, rules_def=rdef)
        txt = scr.render_text()
        assert "Dmg 3-7" in txt
        assert "+2 Arm" in txt
        assert "+14 HP" in txt
        for y in range(2, h - 1):
            row = scr.row_text(y)
            # Skip the item glyph (e.g. shield ")").
            body = row[1:].lstrip()[1:]
            assert body.count("(") == body.count(")"), f"Unbalanced () at {w}x{h}: {row!r}"
            assert body.count("[") == body.count("]"), f"Unbalanced [] at {w}x{h}: {row!r}"

    # Unequip, equip, drop (equipped), pickup, and look_at all include clear item stats
    # plus live before->after stat recalculations.
    sword_id = player.equipment["main_hand"]
    shield_id = player.equipment["off_hand"]
    assert unequip(state, player.id, "main_hand", rules=rules).ok
    uneq_msg = state.messages[-1].text
    assert "Dmg 3-7" in uneq_msg
    assert "Dmg:" in uneq_msg and "->" in uneq_msg
    assert "Hit:" in uneq_msg and "->" in uneq_msg

    assert equip(state, player.id, sword_id, rdef, rules=rules).ok
    eq_msg = state.messages[-1].text
    assert "main_hand: Dmg 3-7, +1 Hit" in eq_msg
    assert "Dmg:" in eq_msg and "->" in eq_msg
    assert "Hit:" in eq_msg and "->" in eq_msg

    # Re-equipping the already-equipped item explicitly notes unchanged stats.
    assert equip(state, player.id, sword_id, rdef, rules=rules).ok
    assert "Stats unchanged (" in state.messages[-1].text

    # Shield toggle reports Arm and Def recalculation.
    assert unequip(state, player.id, "off_hand", rules=rules).ok
    assert "Arm:" in state.messages[-1].text and "Def:" in state.messages[-1].text
    assert equip(state, player.id, shield_id, rdef, rules=rules).ok
    assert "Arm:" in state.messages[-1].text and "Def:" in state.messages[-1].text

    # Equipping a stat-bonus item (Oak Staff +2 INT) reports INT and Spl changes.
    staff = state.entities.create(
        "item",
        "Oak Staff",
        "/",
        "brown",
        pos=None,
        template_id="oak_staff",
        stats={"dmg_min": 2, "dmg_max": 5, "int_bonus": 2, "value": 28},
    )
    player.inventory.append(staff.id)
    assert equip(state, player.id, staff.id, rdef, rules=rules).ok
    staff_msg = state.messages[-1].text
    assert "INT:" in staff_msg and "->" in staff_msg
    assert "Spl:" in staff_msg and "->" in staff_msg

    # Dropping an equipped item also reports stat recalculation.
    assert drop(state, player.id, staff.id, rules=rules).ok
    drop_msg = state.messages[-1].text
    assert "Dmg 2-5" in drop_msg
    assert "INT:" in drop_msg and "->" in drop_msg

    state.levels[lid].visible.add((px, py))
    look = look_at(state, px, py, rdef)
    assert "Oak Staff (Dmg 2-5, +2 INT, 2H)" in look["summary"]

    assert pickup(state, player.id, staff.id).ok
    assert "Dmg 2-5" in state.messages[-1].text


def test_gm_context_narrator_and_mentions_annotate_item_stats(tmp_path: Path) -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=33, race_id="human", class_id="fighter")
    player = state.player()
    assert player.pos is not None
    lid, px, py = player.pos

    ground = state.entities.create(
        "item",
        "Wooden Shield",
        ")",
        "brown",
        pos=(lid, px + 1, py),
        template_id="wooden_shield",
        stats={"armor": 2, "value": 25},
    )
    state.levels[lid].visible.add((px + 1, py))

    # GM context carries stats & stats_text for both inventory and ground items.
    ctx = pack_gm_context(state, rules, radius=4)
    inv_sword = next(i for i in ctx["inventory"] if i["name"] == "Short Sword")
    assert "Dmg 3-7" in inv_sword["stats_text"]
    assert inv_sword["stats"]["dmg_max"] == 7.0
    adj_shield = next(e for e in ctx["adjacent_entities"] if e["id"] == ground.id)
    assert "+2 Arm" in adj_shield["stats_text"]

    # Narrator tactical advice includes item stats.
    sit = scan_visible_situation(state, rdef)
    tip = build_tactical_advice(sit)
    assert "Wooden Shield (+2 Arm)" in tip

    # annotate_item_mentions adds stats once and never double-annotates.
    once = annotate_item_mentions(
        "Grab the Wooden Shield and another Wooden Shield.", state, rdef
    )
    assert once == "Grab the Wooden Shield (+2 Arm) and another Wooden Shield."
    already = "Use Healing Potion (+14 HP) now."
    assert annotate_item_mentions(already, state, rdef) == already

    # Illustrator appends item stats in captions and still deduplicates mentions.
    thumb = {"w": 2, "h": 2, "pixel_aspect": 1, "rgb": "AAAAAAAAAAAAAAAA"}
    ill = Illustrator(gallery_dir=tmp_path / "gal")
    ill._gallery = {"wooden shield": thumb}
    ill.illustrate_mentions(state, rdef, "You spot a Wooden Shield.")
    ill.illustrate_mentions(state, rdef, "You grab the Wooden Shield.")
    art_entries = [m for m in state.gm_chat_history if m.get("kind") == "art"]
    assert len(art_entries) == 1
    assert art_entries[0]["text"] == "Illustration: Wooden Shield (+2 Arm)"


def test_throw_shoot_picker_only_shows_ranged_weapons_and_ammo() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    by_id = {t["id"]: t for t in rdef["item_templates"]}

    for rid in ("short_bow", "iron_arrow", "throwing_knife", "sling_stone", "spear"):
        assert is_ranged_item(by_id[rid], rdef), rid
    for mid in ("dagger", "leather_armor", "ration", "healing_potion"):
        assert not is_ranged_item(by_id[mid], rdef), mid
    assert is_ranged_item({"name": "Flare Gun", "stats": {"range": 6}}, rdef)
    assert is_ranged_item({"name": "Bolt Pack", "tags": ["ammo"]}, rdef)

    state = new_game(rules, seed=21, race_id="human", class_id="fighter")
    player = state.player()
    bow = state.entities.create(
        "item",
        "Short Bow",
        "}",
        "yellow",
        template_id="short_bow",
        tags={"weapon", "ranged"},
        stats={"dmg_min": 3, "dmg_max": 6, "to_hit": 1, "range": 7, "value": 45},
    )
    arrow = state.entities.create(
        "item",
        "Iron Arrow",
        "-",
        "grey",
        template_id="iron_arrow",
        tags={"ammo", "throwable"},
        stats={"dmg_min": 2, "dmg_max": 5, "range": 7, "value": 3},
    )
    player.inventory.extend([bow.id, arrow.id])
    equip(state, player.id, bow.id, rdef, rules=rules)

    shots: list[str] = []

    class _CaptureScreen(BufferScreen):
        def get_key(self) -> Any:
            shots.append(self.render_text())
            return super().get_key()

    # Without an enemy in sight, 't' doesn't open the aim, and no time passes.
    for actor in list(state.entities.actors_on(state.current_level_id)):
        if actor.id != player.id:
            state.entities.remove(actor.id)
    engine = GameEngine(state, rules, _CaptureScreen(100, 25, keys=[]))
    turn_before = state.turn
    assert engine.handle_player_key("t") == 0
    assert "No enemy in sight" in state.messages[-1].text

    # Without anything to shoot, it says so.
    player.equipment.pop("ranged", None)
    player.inventory.remove(bow.id)
    player.inventory.remove(arrow.id)
    assert engine.handle_player_key("t") == 0
    assert "nothing to shoot with" in state.messages[-1].text
    assert not shots and state.turn == turn_before


@pytest.mark.parametrize("key", ["e", "E"])
def test_e_eats_and_q_also_equips(key: str) -> None:
    rules = InProcessRules()
    state = new_game(rules)
    hero = state.player()
    for iid in hero.inventory:
        state.entities.remove(iid)
    hero.inventory, hero.equipment = [], {}
    helm = state.entities.create(
        "item", "Iron Helm", "[", "white", pos=None, tags=["armor"], stats={"armor": 1}
    )
    helm.state["slot"] = "head"
    hero.inventory.append(helm.id)

    def _press(*keys: str) -> tuple[int, str]:
        screen = BufferScreen(100, 30, keys=list(keys[1:]))
        cost = GameEngine(state, rules, screen).handle_player_key(keys[0])
        return cost, screen.render_text()

    cost, shown = _press(key, "ENTER")
    assert cost == 0 and "nothing to eat" in shown and "Iron Helm" not in shown
    ration = state.entities.create(
        "item", "Ration", "%", "white", pos=None, tags=["food", "consumable"]
    )
    hero.inventory.append(ration.id)
    cost, shown = _press(key, "ENTER")
    assert cost > 0 and "Iron Helm" not in shown
    assert hero.inventory == [helm.id]
    assert _press("q", "DOWN", "ENTER")[0] > 0
    assert list(hero.equipment.values()) == [helm.id]
    assert _press("q", "DOWN", "ENTER")[0] > 0
    assert not hero.equipment
