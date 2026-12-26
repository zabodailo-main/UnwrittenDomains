"""Tests for the M2.8 fail-closed sandbox policy."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.rules.client import STOCK_DIR, InProcessRules, load_rules
from udom.sandbox.bwrap import BwrapUnavailableError


def _fake_unavailable() -> tuple[bool, str]:
    return False, "mocked missing bwrap"


def test_stock_falls_back_inprocess_with_warning_when_bwrap_missing() -> None:
    rules, warning = load_rules(is_stock=True, probe_fn=_fake_unavailable)
    assert isinstance(rules, InProcessRules)
    assert warning is not None
    assert "bwrap" in warning.lower()
    assert "disabled" in warning.lower()


def test_generated_ruleset_fails_closed_when_bwrap_missing(tmp_path: Path) -> None:
    gen_dir = tmp_path / "gen_v1"
    gen_dir.mkdir()
    (gen_dir / "core.py").write_text("def define():\n    return {}\n", encoding="utf-8")

    with pytest.raises(BwrapUnavailableError, match="Fail-closed"):
        load_rules(gen_dir, is_stock=False, probe_fn=_fake_unavailable)

    # Even passing is_stock=True with a non-stock path must fail closed!
    with pytest.raises(BwrapUnavailableError, match="Fail-closed"):
        load_rules(gen_dir, is_stock=True, probe_fn=_fake_unavailable)

    # Passing real stock dir with is_stock=False also fails closed.
    with pytest.raises(BwrapUnavailableError, match="Fail-closed"):
        load_rules(STOCK_DIR, is_stock=False, probe_fn=_fake_unavailable)
