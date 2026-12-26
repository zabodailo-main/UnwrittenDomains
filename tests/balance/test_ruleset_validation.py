"""Tests for ruleset balance validation and overpowered/lethal law detection."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from udom.balance.metrics import validate_ruleset_balance
from udom.sandbox.bwrap import is_bwrap_available

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"
BWRAP_OK, BWRAP_REASON = is_bwrap_available()


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
def test_lethal_overpowered_law_is_flagged_by_validator(tmp_path: Path) -> None:
    patched = tmp_path / "lethal_rules"
    shutil.copytree(STOCK_DIR, patched, ignore=shutil.ignore_patterns("__pycache__"))
    (patched / "laws" / "law_doom.py").write_text(
        "from udom_api import ops\n"
        "LAW = {\n"
        "    'id': 'doom',\n"
        "    'title': 'Law of Instant Doom',\n"
        "    'text': 'Every foe strikes with lethal finality.',\n"
        "    'mechanics': 'Hostiles deal +500 damage on melee hits.',\n"
        "    'god': None, 'great': False,\n"
        "    'hooks': {'melee': 90},\n"
        "}\n"
        "def melee(ctx, result):\n"
        "    if ctx.actor and 'player' not in ctx.actor.tags and ctx.target:\n"
        "        return [*result, ops.damage(ctx.target.id, 500, 'physical', ctx.actor.id)]\n"
        "    return result\n",
        encoding="utf-8",
    )
    report = validate_ruleset_balance(patched, samples_per_pair=2, target_danger=5)
    assert not report.ok
    assert any("survival" in f for f in report.failures)


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
def test_godmode_law_is_flagged_by_validator(tmp_path: Path) -> None:
    patched = tmp_path / "godmode_rules"
    shutil.copytree(STOCK_DIR, patched, ignore=shutil.ignore_patterns("__pycache__"))
    (patched / "laws" / "law_godmode.py").write_text(
        "from udom_api import ops\n"
        "LAW = {\n"
        "    'id': 'godmode',\n"
        "    'title': 'Law of Invincibility',\n"
        "    'text': 'The hero cannot fall.',\n"
        "    'mechanics': 'Player deals +500 damage and heals 100 each turn.',\n"
        "    'god': None, 'great': False,\n"
        "    'hooks': {'melee': 90, 'on_turn': 90},\n"
        "}\n"
        "def melee(ctx, result):\n"
        "    if ctx.actor is not None and 'player' in ctx.actor.tags and ctx.target is not None:\n"
        "        return [*result, ops.damage(ctx.target.id, 500, 'physical', ctx.actor.id)]\n"
        "    return result\n"
        "def on_turn(ctx, result):\n"
        "    if ctx.actor is not None and 'player' in ctx.actor.tags:\n"
        "        return [*result, ops.heal(ctx.actor.id, 100, 'hp')]\n"
        "    return result\n",
        encoding="utf-8",
    )
    report = validate_ruleset_balance(patched, samples_per_pair=2, target_danger=5)
    assert not report.ok
    assert any("survival" in f for f in report.failures)
