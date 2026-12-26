"""Offline tests for the Genesis validation/repair pipeline and stock fallback."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.gen.pipeline import run_genesis
from udom.gen.validators.ruleset import RulesetValidationResult
from udom.rules.manifest import verify_manifest
from udom.ui.views.genesis import GenesisConfig


class _ScriptedProvider:
    def __init__(self, responses: list[AIResponse]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.prompts.append(req.prompt)
        if not self._responses:
            return AIResponse(data=None, raw="", model="mock", latency_s=0.0, error="empty_script")
        return self._responses.pop(0)


_CONCEPT = {
    "name": "Salt & Spire",
    "premise": "Sunken towers rise once a century.",
    "tone": "grim",
    "cosmology": "Tides bind oaths.",
    "seed_conflicts": ["Salt vs Iron", "Dead vs Tide", "Bells vs Silence"],
    "aesthetic": {"palette": ["cyan", "white"], "motif": "salt"},
}

_PANTHEON = {
    "gods": [
        {
            "id": f"g{i}",
            "name": f"God {i}",
            "domain": "tide",
            "alignment": "neutral",
            "temperament": "calm",
            "likes": ["discover"],
            "dislikes": ["betray"],
            "law_affinities": ["tide_oath"],
            "altar_glyph": "_",
            "altar_color": "cyan",
        }
        for i in range(5)
    ]
}


def test_genesis_accepts_first_attempt(tmp_path: Path) -> None:
    provider = _ScriptedProvider(
        [
            AIResponse(data=_CONCEPT, raw="", model="m", latency_s=0.1),
            AIResponse(
                data={
                    "core_py": "META = {'api_version': 1}\ndef define():\n    return {}\n",
                    "laws": [{"id": "tide_oath", "py": "LAW = {'id': 'tide_oath'}\n"}],
                    "design_notes": "ok",
                },
                raw="",
                model="m",
                latency_s=0.2,
            ),
            AIResponse(data=_PANTHEON, raw="", model="m", latency_s=0.1),
        ]
    )
    cfg = GenesisConfig(theme="Drowned Kingdom", seed=1)
    res = asyncio.run(
        run_genesis(
            provider,
            BudgetManager(),
            cfg,
            tmp_path / "v1",
            validate_fn=lambda _: RulesetValidationResult(ok=True, stage="accepted"),
        )
    )
    assert not res.used_fallback
    assert res.repair_attempts == 0
    assert res.world_concept["name"] == "Salt & Spire"
    assert len(res.pantheon) == 5
    assert verify_manifest(res.rules_dir).ok


def test_genesis_repairs_once_and_succeeds(tmp_path: Path) -> None:
    provider = _ScriptedProvider(
        [
            AIResponse(data=_CONCEPT, raw="", model="m", latency_s=0.1),
            AIResponse(
                data={"core_py": "import os\n", "laws": [], "design_notes": "bad"},
                raw="",
                model="m",
                latency_s=0.1,
            ),
            AIResponse(
                data={
                    "core_py": "META = {'api_version': 1}\n",
                    "laws": [{"id": "tide_oath", "py": "LAW = {'id': 'tide_oath'}\n"}],
                    "design_notes": "fixed",
                },
                raw="",
                model="m",
                latency_s=0.1,
            ),
            AIResponse(data=_PANTHEON, raw="", model="m", latency_s=0.1),
        ]
    )
    seen = 0

    def fake_validate(_: Path) -> RulesetValidationResult:
        nonlocal seen
        seen += 1
        if seen == 1:
            return RulesetValidationResult(ok=False, stage="ast_gate", errors=["disallowed import"])
        return RulesetValidationResult(ok=True, stage="accepted")

    res = asyncio.run(
        run_genesis(
            provider,
            BudgetManager(),
            GenesisConfig(theme="Drowned Kingdom"),
            tmp_path / "v1",
            validate_fn=fake_validate,
        )
    )
    assert not res.used_fallback
    assert res.repair_attempts == 1
    assert "disallowed import" in provider.prompts[2]


def test_genesis_exhausted_repairs_and_budget_fall_back_to_stock(tmp_path: Path) -> None:
    bad_resp = AIResponse(
        data={"core_py": "import os\n", "laws": [], "design_notes": "still bad"},
        raw="",
        model="m",
        latency_s=0.1,
    )
    provider = _ScriptedProvider(
        [AIResponse(data=_CONCEPT, raw="", model="m", latency_s=0.1), bad_resp, bad_resp, bad_resp]
    )
    res = asyncio.run(
        run_genesis(
            provider,
            BudgetManager(),
            GenesisConfig(theme="Ashen Steppe"),
            tmp_path / "v1",
            max_repairs=2,
            validate_fn=lambda _: RulesetValidationResult(
                ok=False, stage="ast_gate", errors=["bad"]
            ),
        )
    )
    assert res.used_fallback is True
    assert res.repair_attempts == 2
    assert verify_manifest(res.rules_dir).ok

    # Budget exhausted -> immediate stock fallback without calling provider.
    empty_provider = _ScriptedProvider([])
    res2 = asyncio.run(
        run_genesis(
            empty_provider,
            BudgetManager(offline=True),
            GenesisConfig(theme="Frozen Necropolis"),
            tmp_path / "v1_off",
        )
    )
    assert res2.used_fallback is True
    assert empty_provider.prompts == []
    assert verify_manifest(res2.rules_dir).ok
    _ = Any


def test_genesis_stock_mode_runs_ai_world_and_pantheon_without_codegen(tmp_path: Path) -> None:
    provider = _ScriptedProvider(
        [
            AIResponse(data=_CONCEPT, raw="", model="m", latency_s=0.1),
            AIResponse(data=_PANTHEON, raw="", model="m", latency_s=0.1),
        ]
    )
    events: list[str] = []
    res = asyncio.run(
        run_genesis(
            provider,
            BudgetManager(),
            GenesisConfig(theme="Drowned Spires"),
            tmp_path / "v1_stock",
            mode="stock",
            on_progress=lambda ev, _p: events.append(ev),
        )
    )
    assert res.world_concept["name"] == "Salt & Spire"
    assert len(res.pantheon) == 5
    assert res.used_fallback is True
    assert res.errors == []
    # Only 2 AI prompts (world_concept + pantheon) — zero Python ruleset generation calls.
    assert len(provider.prompts) == 2
    assert "ruleset_start" in events and "ruleset_done" in events
