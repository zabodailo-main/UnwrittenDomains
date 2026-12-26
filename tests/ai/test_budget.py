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
    mgr.record("genesis", {"total_tokens": 1400})
    mgr.record("genesis", {"total_tokens": 1200})
    assert not mgr.can_spend("genesis")
    assert mgr.remaining("genesis") == 0
    assert mgr.tokens["genesis"] == 2600
    assert mgr.divine_attention_bar(6) == "Div:[####--]"

    rebuilt = BudgetManager.from_dict(mgr.to_dict())
    assert rebuilt.to_dict() == mgr.to_dict()


def test_status_line_shows_old_law_or_divine_meter() -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=1)
    _, meta_off = format_status_lines(state, rules.define())
    assert "[Old Law]" in meta_off

    state.offline_mode = False
    state.budget = BudgetManager(caps={"map": 10}).to_dict()
    _, meta_on = format_status_lines(state, rules.define())
    assert "Div:[######]" in meta_on
