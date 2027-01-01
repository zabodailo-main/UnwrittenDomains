"""Tests that the fight math in the log matches what the rules really did."""

from __future__ import annotations

import re

import pytest

from udom.engine.game import GameMessage, GameState, new_game
from udom.engine.ops import apply_ops
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.api import Ctx, Rng, Snapshot, ops
from udom.rules.client import InProcessRules, snapshot_entity
from udom.ui.deco import WorldDeco
from udom.ui.screen import BufferScreen
from udom.ui.views.console import (
    alert_style,
    classify_affliction_tag,
    damage_palette,
    has_active_damage_alert,
)
from udom.ui.views.gm_chat import _wrap_history, render_folded_chat
from udom.ui.views.log import render_message_history
from udom.ui.views.status import render_status

RULES = InProcessRules()
RDEF = RULES.define()
HIT = re.compile(r"d20 (\d+)([+-][\d.]+)=([-\d.]+) vs ([-\d.]+)( \(a \d+ always \w+\))?")
STEP = re.compile(
    r"x1\.5\+1 crit =(\d+)|-(\d+) armor \S+( \+\d+\))? =(\d+)|no armor =(\d+)"
)
LUCK = re.compile(r" \[luck: [^]]+\]")
HEALTH = re.compile(r"HP (\d+)->(\d+)/(\d+)$")


def _fight(kind: str, seed: int, foe_template: str) -> tuple[GameState, int]:
    """Let the hero strike a monster once and return the state and the damage dealt."""
    state = new_game(RULES, seed=3)
    tpl = next(t for t in RDEF["monster_templates"] if t["id"] == foe_template)
    foe = spawn_entity_from_template(state.entities, "actor", tpl, state.current_level_id, 1, 1)
    before = foe.stats["hp"]
    ctx = Ctx(
        rng=Rng(seed),
        turn=1,
        actor=snapshot_entity(state.player(), state.entities),
        target=snapshot_entity(foe, state.entities),
        item={"name": "Arrow", "stats": {"dmg_min": 2, "dmg_max": 6}},
    )
    state.messages.clear()
    apply_ops(state, getattr(RULES, kind)(ctx), RDEF)
    return state, int(before - foe.stats["hp"])


@pytest.mark.parametrize("kind", ["melee", "ranged"])
@pytest.mark.parametrize("foe", ["cave_rat", "iron_golem"])
def test_printed_attack_math_adds_up(kind: str, foe: str) -> None:
    seen = set()
    for seed in range(150):
        state, dealt = _fight(kind, seed, foe)
        *tricks, blow, math = state.messages
        assert (blow.importance, math.importance) == ("normal", "math")
        assert len(tricks) == math.text.count(" [luck: ")
        text = LUCK.sub("", math.text)
        hit = HIT.match(text)
        assert hit is not None, math.text
        roll, bonus, total, needed = int(hit[1]), float(hit[2]), float(hit[3]), float(hit[4])
        assert total == pytest.approx(roll + bonus, abs=0.11)
        if not dealt:
            seen.add("miss")
            assert "miss" in blow.text
            assert roll == 1 or total <= needed + 0.1
            continue
        assert roll == 20 or total >= needed - 0.1
        # Walk through "| 7 dmg (2-6 +1..3) x1.5+1 crit =11 -2 armor (0-2 +1) =9 | HP ...".
        damage = text.split(" | ")[1]
        amount = int(re.match(r"(\d+) dmg", damage)[1])  # type: ignore[index]
        if kind == "ranged":
            amount += int(re.search(r"\) \+(\d+)", damage)[1])  # type: ignore[index]
        for step in STEP.finditer(damage):
            if step[1]:
                seen.add("crit")
                amount = int(amount * 1.5) + 1
                assert amount == int(step[1])
            else:
                amount = max(1, amount - int(step[2] or 0))
                assert amount == int(step[4] or step[5])
        health = HEALTH.search(text)
        assert health is not None
        assert int(health[1]) - int(health[2]) == dealt == min(amount, int(health[1]))
        seen.add("hit")
    assert {"miss", "hit"} <= seen
    assert "crit" in seen or foe == "iron_golem"


def test_log_shows_the_math_under_its_blow_and_keeps_it_out_of_the_story() -> None:
    state = next(s for s, dealt in (_fight("melee", n, "cave_rat") for n in range(50)) if dealt)
    blow, math = state.messages
    assert state.story_messages() == [blow]
    assert math.text not in state.unread_messages

    screen = BufferScreen(100, 40)
    render_folded_chat(screen, state, top=0, rows=8)
    rows = [screen.row_text(y).strip() for y in range(9)]
    assert rows[7:9] == [f"> {blow.text}", math.text]
    assert screen._cells[8][screen.row_text(8).index("dmg")].color == "cyan"


def test_narrow_log_never_splits_the_health_across_lines() -> None:
    state = next(s for s, dealt in (_fight("melee", n, "cave_rat") for n in range(50)) if dealt)
    health = state.messages[-1].text.split(" | ")[-1]
    for width in range(45, 90):
        rows = [line.text for line in _wrap_history(state, width, log=True) if line.log]
        assert sum(health in text for text in rows) == 1
        assert all(len(text) <= width for text in rows)


@pytest.mark.parametrize(
    ("armor", "text", "low", "high"),
    [
        (0.0, "no armor", 0, 0),
        (0.4, "(0-2)", 0, 2),
        (2.0, "(0-2 +1)", 1, 3),
        (2.4, "(0-4 +1)", 1, 5),
        (6.0, "(0-6 +3)", 3, 9),
    ],
)
def test_armor_rolls_around_the_amount_it_used_to_block(
    armor: float, text: str, low: int, high: int
) -> None:
    hero = Snapshot(id=1, kind="actor", name="Bilbo")
    ctx = Ctx(rng=Rng(1), turn=1, actor=hero, target=hero)
    rolls = []
    for _ in range(4000):
        blocked, math, _ = RULES.core._roll_block(ctx, None, armor)
        assert math.endswith(text)
        rolls.append(blocked)
    assert (min(rolls), max(rolls)) == (low, high)
    assert sum(rolls) / len(rolls) == pytest.approx((low + high) / 2, abs=0.15)
    assert (low + high) / 2 == pytest.approx(armor, abs=0.999)


def test_player_damage_tags_only_actual_hits_on_player() -> None:
    state, dealt = next(
        ((s, d) for s, d in (_fight("melee", n, "cave_rat") for n in range(50)) if d > 0)
    )
    assert dealt > 0
    assert all(m.tag == "" for m in state.messages)

    tpl = next(t for t in RDEF["monster_templates"] if t["id"] == "cave_rat")
    foe = spawn_entity_from_template(state.entities, "actor", tpl, state.current_level_id, 1, 1)
    player = state.player()
    # Hit on player tags both blow and math messages.
    state.messages.clear()
    apply_ops(
        state,
        [
            ops.message(f"{foe.name} bites {player.name} for 4."),
            ops.damage(player.id, 4, "physical", foe.id, "d20 19+2=21 vs 12 | 4 dmg =4"),
        ],
        RDEF,
    )
    assert [m.tag for m in state.messages] == ["damage", "damage"]
    assert has_active_damage_alert(state) is True

    # Miss on player leaves tag empty.
    state.messages.clear()
    apply_ops(
        state,
        [ops.message(f"{foe.name} misses {player.name}.")],
        RDEF,
    )
    assert state.messages[0].tag == ""
    assert has_active_damage_alert(state) is False

    # Standalone poison damage op tags its math message as 'poison'.
    state.messages.clear()
    apply_ops(state, [ops.damage(player.id, 2, "poison")], RDEF)
    assert len(state.messages) == 1
    assert state.messages[0].importance == "math"
    assert state.messages[0].tag == "poison"


def test_affliction_classification_marking_and_hud_badges() -> None:
    assert classify_affliction_tag(kind="poison") == "poison"
    assert classify_affliction_tag(kind="poison", text_hint="Radiation Sickness") == "radiation"
    assert classify_affliction_tag(text_hint="Raider hits you for 4.") == "damage"
    assert classify_affliction_tag(text_hint="You trade with the merchant.") == "damage"
    assert classify_affliction_tag(kind="bleed") == "bleed"
    assert classify_affliction_tag(kind="fire") == "fire"
    assert classify_affliction_tag(kind="cold") == "cold"
    assert classify_affliction_tag(kind="lightning") == "shock"
    assert classify_affliction_tag(status_id="cursed") == "arcane"
    assert classify_affliction_tag(status_id="weakened") == "stun"
    assert classify_affliction_tag(kind="food") == "need"
    assert classify_affliction_tag(status_id="hasted") == "buff"
    assert classify_affliction_tag(status_id="blessed") == "buff"

    state = new_game(RULES, seed=3)
    player = state.player()
    # add_status followed by onset message tags the announcement message.
    state.messages.clear()
    apply_ops(
        state,
        [
            ops.add_status(player.id, "burning", 3, {"dmg": 2}),
            ops.message("Wanderer now suffers from burning!", "important"),
        ],
        RDEF,
    )
    assert state.messages[-1].tag == "fire"

    # Bleeding onset/tick uses 'bleed' tag.
    player.statuses.clear()
    state.messages.clear()
    rdef_rad = {
        **RDEF,
        "statuses": [
            (
                {**s, "name": "Radiation Sickness"}
                if s["id"] == "poisoned"
                else s
            )
            for s in RDEF["statuses"]
        ],
    }
    apply_ops(
        state,
        [
            ops.message("Wanderer suffers from Radiation Sickness (-2)."),
            ops.damage(player.id, 2, "poison"),
        ],
        rdef_rad,
    )
    assert [m.tag for m in state.messages] == ["radiation", "radiation"]

    # Console markers & colors for every affliction category.
    state.turn = 10
    state.messages.clear()
    state.unread_messages.clear()
    samples = [
        ("poison", "Wanderer suffers from poison (-1)."),
        ("radiation", "Wanderer suffers from Radiation Sickness (-2)."),
        ("bleed", "Wanderer suffers from bleeding (-2)."),
        ("fire", "Flames lick Wanderer."),
        ("cold", "Frostbite numbs Wanderer."),
        ("shock", "Arc lightning jolts Wanderer."),
        ("arcane", "Wanderer is cursed!"),
        ("stun", "Wanderer feels weakened."),
        ("need", "You are starving, and it makes you weak."),
        ("buff", "Wanderer feels hasted!"),
    ]
    for tag, text in samples:
        state.add_message(text, tag=tag)
    scr0 = BufferScreen(72, 16)
    render_folded_chat(scr0, state, top=0, rows=10, tick=0)
    for row_i, (tag, text) in enumerate(samples, start=1):
        st = alert_style(tag)
        assert text in scr0.row_text(row_i)
        assert scr0._cells[row_i][1].ch == st.glyphs[0]
        assert scr0._cells[row_i][1].color == st.marker_bright

    # Calm buffs alone do NOT trigger idle damage pulsing.
    state.messages.clear()
    state.add_message("Wanderer feels blessed!", tag="buff")
    assert has_active_damage_alert(state) is False

    # HUD status badges match affliction palettes (including themed radiation).
    player.statuses = {
        "poisoned": {"turns_left": 3, "data": {}},
        "bleeding": {"turns_left": 3, "data": {}},
        "burning": {"turns_left": 3, "data": {}},
        "cursed": {"turns_left": 3, "data": {}},
        "hasted": {"turns_left": 3, "data": {}},
    }
    hud = BufferScreen(120, 30)
    render_status(hud, state, rdef_rad, tick=0)
    meta_y = 28
    meta_row = hud.row_text(meta_y)
    for label, expected_tag in (
        ("radiation sickness", "radiation"),
        ("bleeding", "bleed"),
        ("burning", "fire"),
        ("cursed", "arcane"),
        ("hasted", "buff"),
    ):
        idx = meta_row.find(label)
        assert idx >= 0, f"{label!r} missing from {meta_row!r}"
        assert hud._cells[meta_y][idx].color == alert_style(expected_tag).marker_bright


def test_damage_console_styling_animation_and_palettes() -> None:
    state = new_game(RULES, seed=3)
    state.turn = 5
    state.messages.clear()
    state.unread_messages.clear()
    state.add_message("You enter Bunker Meridian (D2).")
    state.add_message("Radium Drifter bites Wanderer for 7.", tag="damage")
    state.add_message(
        "d20 18+4=22 vs 15 | 7 dmg =7 | HP 30->23/30", importance="math", tag="damage"
    )
    state.unread_messages = ["Radium Drifter bites Wanderer for 7."]

    warm_deco = WorldDeco(theme="tech", inner_color="green", outer_color="yellow")
    cool_deco = WorldDeco(theme="tech", inner_color="cyan", outer_color="blue")
    red_deco = WorldDeco(theme="tech", inner_color="red", outer_color="yellow")
    assert damage_palette(warm_deco) == ("x203", "x167", "x210", "x131")
    assert damage_palette(cool_deco) == ("x204", "x168", "x211", "x132")
    assert damage_palette(red_deco) == ("x203", "x209", "x210", "x174")

    s0 = BufferScreen(70, 12)
    render_folded_chat(s0, state, top=0, rows=6, deco=warm_deco, tick=0)
    s1 = BufferScreen(70, 12)
    render_folded_chat(s1, state, top=0, rows=6, deco=warm_deco, tick=1)
    blow_y = next(y for y in range(7) if "bites Wanderer" in s0.row_text(y))
    assert s0._cells[blow_y][1].ch == "!"
    assert s0._cells[blow_y][1].color == "x203"
    assert s1._cells[blow_y][1].ch == "*"
    assert s1._cells[blow_y][1].color == "x167"
    assert s0._cells[blow_y][3].color == "x210"
    math_x = s0.row_text(blow_y + 1).index("dmg")
    assert s0._cells[blow_y + 1][math_x].color == "x131"

    # Once a later turn passes, the marker settles to static '!' and muted soft red.
    state.turn = 7
    s_old = BufferScreen(70, 12)
    render_folded_chat(s_old, state, top=0, rows=6, deco=warm_deco, tick=1)
    old_y = next(y for y in range(7) if "bites Wanderer" in s_old.row_text(y))
    assert s_old._cells[old_y][1].ch == "!"
    assert s_old._cells[old_y][1].color == "x167"
    assert s_old._cells[old_y][3].color == "x131"
    assert has_active_damage_alert(state) is False

    # Standalone poison damage shows its own '~' marker in sickly lime-olive.
    state.add_message(
        "Wanderer takes 2 poison damage | HP 23->21/30", importance="math", tag="poison"
    )
    s_dot = BufferScreen(70, 12)
    render_folded_chat(s_dot, state, top=0, rows=6, deco=warm_deco, tick=0)
    dot_y = next(y for y in range(7) if "poison damage" in s_dot.row_text(y))
    assert s_dot._cells[dot_y][1].ch == "~"
    assert s_dot._cells[dot_y][1].color == "x149"

    # [M] history replay also marks and tints player damage.
    hist = BufferScreen(80, 25)
    render_message_history(hist, state, tick=0)
    hist_row = next(y for y in range(25) if "bites Wanderer" in hist.row_text(y))
    assert "!" in hist.row_text(hist_row)
    text_x = hist.row_text(hist_row).index("bites Wanderer")
    assert hist._cells[hist_row][text_x].color in ("x210", "x211")


def test_game_message_tag_serialization_backward_compatible() -> None:
    plain = GameMessage(turn=1, text="Hello")
    assert plain.to_dict() == {"turn": 1, "text": "Hello", "importance": "normal"}
    assert GameMessage.from_dict({"turn": 1, "text": "Legacy"}).tag == ""

    dmg = GameMessage(turn=2, text="Ouch!", importance="normal", tag="damage")
    assert dmg.to_dict()["tag"] == "damage"
    assert GameMessage.from_dict(dmg.to_dict()).tag == "damage"
