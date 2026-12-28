"""Tests for BudgetManager and divine attention HUD meter."""

from __future__ import annotations

from udom.ai.budget import BudgetManager
from udom.engine.game import new_game
from udom.rules.client import InProcessRules
from udom.ui.views.status import format_status_lines


def test_budget_caps_tokens_and_serialization() -> None:
    mgr = BudgetManager(caps={"genesis": 2, "flavor": 4})
    assert mgr.can_spend("genesis")
    assert mgr.divine_attention_ratio() == 1.0
    mgr.record("genesis", {"total_tokens": 1400, "cache_read_tokens": 1000})
    mgr.record("genesis", {"total_tokens": 1200, "cache_read_tokens": 900})
    # Clamp cache_read_tokens so it can never exceed total_tokens.
    mgr.record("flavor", {"total_tokens": 500, "cache_read_tokens": 900})
    assert not mgr.can_spend("genesis")
    assert mgr.remaining("genesis") == 0
    assert mgr.tokens["genesis"] == 2600
    assert mgr.cached_tokens["genesis"] == 1900
    assert mgr.uncached_tokens("genesis") == 700
    assert mgr.cached_tokens["flavor"] == 500
    assert mgr.uncached_tokens("flavor") == 0
    assert mgr.total_tokens_all() == 3100
    assert mgr.total_cached_tokens_all() == 2400
    assert mgr.total_uncached_tokens_all() == 700
    assert mgr.divine_attention_bar(6) == "Div:[###---]"

    rebuilt = BudgetManager.from_dict(mgr.to_dict())
    assert rebuilt.to_dict() == mgr.to_dict()

    # Older serialized budgets without cached_tokens load cleanly with 0 cached.
    legacy = mgr.to_dict()
    legacy.pop("cached_tokens")
    rebuilt_legacy = BudgetManager.from_dict(legacy)
    assert rebuilt_legacy.total_cached_tokens_all() == 0
    assert rebuilt_legacy.total_uncached_tokens_all() == 3100


def test_status_line_shows_old_law_or_divine_meter() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=1)
    _, meta_off = format_status_lines(state, rules.define())
    assert "[Old Law]" in meta_off

    state.offline_mode = False
    state.budget = BudgetManager(caps={"map": 10}).to_dict()
    _, meta_on = format_status_lines(state, rules.define())
    assert "Div:[######]" in meta_on
