"""Tests that the fight math in the log matches what the rules really did."""

from __future__ import annotations

import re

import pytest

from udom.engine.game import GameState, new_game
from udom.engine.ops import apply_ops
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.api import Ctx, Rng
from udom.rules.client import InProcessRules, snapshot_entity
from udom.ui.screen import BufferScreen
from udom.ui.views.console import collect_log_lines, render_console

RULES = InProcessRules()
RDEF = RULES.define()
HIT = re.compile(r"d20 (\d+)([+-][\d.]+)=([-\d.]+) vs ([-\d.]+)( \(a \d+ always \w+\))?")
STEP = re.compile(
    r"x1\.5\+1 crit =(\d+)|-(\d+) armor \S+( \+\d+\))? =(\d+)|no armor =(\d+)"
)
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
        blow, math = state.messages
        assert (blow.importance, math.importance) == ("normal", "math")
        hit = HIT.match(math.text)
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
        damage = math.text.split(" | ")[1]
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
        health = HEALTH.search(math.text)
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
    render_console(screen, state, top=0, log_rows=8)
    rows = [screen.row_text(y).strip() for y in range(9)]
    assert rows[7:9] == [f"> {blow.text}", math.text]
    assert screen._cells[8][3].color == "cyan"


def test_narrow_log_never_splits_the_health_across_lines() -> None:
    state = next(s for s, dealt in (_fight("melee", n, "cave_rat") for n in range(50)) if dealt)
    health = state.messages[-1].text.split(" | ")[-1]
    for width in range(45, 90):
        rows = collect_log_lines(state, width, 8, 1)
        assert sum(health in text for text, _, _ in rows) == 1
        assert all(len(text) <= width for text, _, _ in rows)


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
    rng = Rng(1)
    rolls = []
    for _ in range(4000):
        blocked, math = RULES.core._roll_block(rng, armor)
        assert math.endswith(text)
        rolls.append(blocked)
    assert (min(rolls), max(rolls)) == (low, high)
    assert sum(rolls) / len(rolls) == pytest.approx((low + high) / 2, abs=0.15)
    assert (low + high) / 2 == pytest.approx(armor, abs=0.999)
