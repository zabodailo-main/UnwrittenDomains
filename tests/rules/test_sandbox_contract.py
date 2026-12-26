"""Tests for running the contract test suite against a ruleset dir inside bwrap."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.rules.contract import run_contract_on_dir
from udom.sandbox.bwrap import is_bwrap_available

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"
BWRAP_OK, BWRAP_REASON = is_bwrap_available()


def test_contract_on_dir_rejects_bad_ast_without_bwrap(tmp_path: Path) -> None:
    bad = tmp_path / "bad_ast"
    bad.mkdir()
    (bad / "core.py").write_text("import subprocess\ndef define():\n    return {}\n")
    report = run_contract_on_dir(bad, fuzz_iters=5)
    assert not report.ok
    assert any("AST gate" in f for f in report.failures)


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
def test_stock_passes_contract_inside_bwrap() -> None:
    report = run_contract_on_dir(STOCK_DIR, fuzz_iters=50)
    assert report.ok, "\n".join(report.failures)


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
def test_broken_logic_fails_contract_inside_bwrap(tmp_path: Path) -> None:
    bad = tmp_path / "bad_logic"
    bad.mkdir()
    (bad / "core.py").write_text(
        "def define():\n"
        "    return {'stats': [{'id': 'hp'}], 'life_stat': 'missing', 'terrain': [], "
        "'damage_kinds': [], 'statuses': [], 'slots': [], 'races': [], 'classes': [], "
        "'abilities': [], 'skills': [], 'item_templates': [], 'monster_templates': [], "
        "'xp_table': [0, 10], 'piety': {'min': -10, 'max': 10}}\n"
        "def create_character(r, c, rng):\n    return {'stats': {}, 'inventory': [], "
        "'state': {}, 'abilities': []}\n"
        "def derive(e):\n    return {}\n"
        "def speed(e):\n    return 100\n"
        "def melee(ctx):\n    return []\n"
        "def ranged(ctx):\n    return []\n"
        "def ability(ctx):\n    return []\n"
        "def use_item(ctx):\n    return []\n"
        "def on_turn(ctx):\n    return []\n"
        "def on_kill(ctx):\n    return []\n"
        "def level_up(ctx):\n    return []\n"
        "def is_dead(e):\n    return False\n"
        "def skill_check(ctx):\n    return {'success': True, 'margin': 0}\n"
        "def terrain_enter(ctx):\n    return []\n"
        "def price(ctx):\n    return 1\n",
        encoding="utf-8",
    )
    report = run_contract_on_dir(bad, fuzz_iters=5)
    assert not report.ok
    assert any("life_stat" in f for f in report.failures)
