"""Offline tests for the declarative JSON Genesis validation/repair pipeline."""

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

_TIDE_OATH = {
    "id": "tide_oath",
    "title": "The Law of Tide Oath",
    "text": "Salt seals every vow.",
    "mechanics": "Adds +1 cold damage on melee hit.",
    "great": False,
    "rules": [
        {
            "hook": "melee",
            "priority": 55,
            "when": {"result_has_op": "damage"},
            "effect": {"type": "damage", "who": "target", "amount": 1, "kind": "cold"},
        }
    ],
}


def test_genesis_accepts_first_attempt(tmp_path: Path) -> None:
    provider = _ScriptedProvider(
        [
            AIResponse(data=_CONCEPT, raw="", model="m", latency_s=0.1),
            AIResponse(
                data={"laws": [_TIDE_OATH], "design_notes": "ok"},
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
    assert (res.rules_dir / "laws" / "law_tide_oath.json").is_file()
    assert verify_manifest(res.rules_dir).ok


def test_genesis_repairs_once_and_succeeds(tmp_path: Path) -> None:
    provider = _ScriptedProvider(
        [
            AIResponse(data=_CONCEPT, raw="", model="m", latency_s=0.1),
            AIResponse(
                data={"laws": [], "design_notes": "bad"},
                raw="",
                model="m",
                latency_s=0.1,
            ),
            AIResponse(
                data={"laws": [_TIDE_OATH], "design_notes": "fixed"},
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
            return RulesetValidationResult(ok=False, stage="law_schema", errors=["invalid hook"])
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
    assert "invalid hook" in provider.prompts[2]


def test_genesis_exhausted_repairs_and_budget_fall_back_to_stock(tmp_path: Path) -> None:
    bad_resp = AIResponse(
        data={"laws": [], "design_notes": "still bad"},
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
                ok=False, stage="law_schema", errors=["bad"]
            ),
        )
    )
    assert res.used_fallback is True
    assert res.repair_attempts == 2
    assert verify_manifest(res.rules_dir).ok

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
    assert len(provider.prompts) == 2
    assert "ruleset_start" in events and "ruleset_done" in events


def test_genesis_surprise_invents_world_before_scene_and_content(tmp_path: Path) -> None:
    from udom.ui.views.genesis import SURPRISE_THEME

    seen_reqs: list[tuple[str, str]] = []

    class _SurpriseProvider:
        async def generate(self, req):
            seen_reqs.append((req.kind, req.prompt))
            if req.kind == "world_concept":
                return AIResponse(data=_CONCEPT, raw="", model="m", latency_s=0.1)
            if req.kind == "pantheon":
                return AIResponse(data=_PANTHEON, raw="", model="m", latency_s=0.1)
            return AIResponse(data={}, raw="{}", model="m", latency_s=0.1)

    res = asyncio.run(
        run_genesis(
            _SurpriseProvider(),
            BudgetManager(),
            GenesisConfig(theme=SURPRISE_THEME, surprise=True),
            tmp_path / "v1_surprise",
            mode="stock",
            themed=True,
            scene_size=(60, 16),
        )
    )
    assert res.world_concept["name"] == "Salt & Spire"
    assert seen_reqs[0][0] == "world_concept"
    assert "SURPRISE ME" in seen_reqs[0][1]
    assert SURPRISE_THEME not in seen_reqs[0][1]

    scene_prompts = [p for k, p in seen_reqs if k == "loading_scene"]
    content_prompts = [p for k, p in seen_reqs if k == "genesis_content"]
    assert scene_prompts and "Salt & Spire" in scene_prompts[0]
    assert content_prompts and all("Salt & Spire" in p for p in content_prompts)


def test_genesis_reports_problems_while_it_runs(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, Any]]] = []
    asyncio.run(
        run_genesis(
            _ScriptedProvider([]),
            BudgetManager(),
            GenesisConfig(theme="Ashen Steppe"),
            tmp_path / "v1",
            on_progress=lambda kind, data: events.append((kind, data)),
        )
    )
    texts = [data["text"] for kind, data in events if kind == "problem"]
    assert any("empty_script" in text for text in texts)
    assert events[-1][0] != "problem"
