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
    # agy leaves cached input out of its total, so there can be more of it.
    mgr.record("flavor", {"total_tokens": 500, "cache_read_tokens": 900})
    assert not mgr.can_spend("genesis")
    assert mgr.remaining("genesis") == 0
    assert mgr.tokens["genesis"] == 2600
    assert mgr.cached_tokens["genesis"] == 1900
    assert mgr.cached_tokens["flavor"] == 900
    assert mgr.total_tokens_all() == 3100
    assert mgr.total_cached_tokens_all() == 2800
    assert mgr.divine_attention_bar(6) == "Div:[###---]"

    rebuilt = BudgetManager.from_dict(mgr.to_dict())
    for name, saved in mgr.to_dict().items():
        now = rebuilt.to_dict()[name]
        assert ({k: now[k] for k in saved} if isinstance(saved, dict) else now) == saved

    # Older serialized budgets without cached_tokens load cleanly with 0 cached.
    legacy = mgr.to_dict()
    legacy.pop("cached_tokens")
    rebuilt_legacy = BudgetManager.from_dict(legacy)
    assert rebuilt_legacy.total_cached_tokens_all() == 0
    assert rebuilt_legacy.total_tokens_all() == 3100


def test_status_line_shows_old_law_or_divine_meter() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=1)
    _, meta_off = format_status_lines(state, rules.define())
    assert "[Old Law]" in meta_off

    state.offline_mode = False
    state.budget = BudgetManager(caps={"content": 10}).to_dict()
    _, meta_on = format_status_lines(state, rules.define())
    assert "Div:[######]" in meta_on


def test_budget_reset_counters_single_and_all() -> None:
    mgr = BudgetManager(caps={"gm": 10, "flavor": 10, "content": 10})
    mgr.record("gm", {"total_tokens": 500, "cache_read_tokens": 200})
    mgr.record("flavor", {"total_tokens": 300, "cache_read_tokens": 100})
    mgr.record("content", {"total_tokens": 150})

    # Per-role reset leaves other roles intact.
    mgr.reset_counters("flavor")
    assert mgr.used["flavor"] == 0
    assert mgr.tokens["flavor"] == 0
    assert mgr.cached_tokens["flavor"] == 0
    assert mgr.used["gm"] == 1 and mgr.tokens["gm"] == 500
    assert mgr.used["content"] == 1 and mgr.tokens["content"] == 150
    assert mgr.last_usage != {}

    # Full reset clears all roles and last_usage.
    mgr.reset_counters()
    assert mgr.total_tokens_all() == 0
    assert mgr.total_cached_tokens_all() == 0
    assert all(v == 0 for v in mgr.used.values())
    assert mgr.last_usage == {}
