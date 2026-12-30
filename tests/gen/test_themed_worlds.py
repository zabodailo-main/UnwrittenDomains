"""Offline tests for themed content packs: names change, mechanics and ids do not."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import new_game
from udom.gen.fallback.overworld import generate_overworld_chunk
from udom.gen.pipeline import GenesisResult, run_genesis
from udom.gods.codex import Codex
from udom.gods.prayer import pray_at_altar
from udom.rules.client import InProcessRules
from udom.rules.content import _PLACE_LISTS, _SENSE_KEYS, CONTENT_NAME, part_slots
from udom.rules.manifest import verify_manifest
from udom.ui.views.codex import _tab_lines
from udom.ui.views.genesis import GenesisConfig


@pytest.fixture(scope="module")
def base() -> dict[str, Any]:
    with InProcessRules() as rules:
        return {**rules.define(), "laws": rules.laws}


def _reply(part: str, base: dict[str, Any]) -> dict[str, Any]:
    reply: dict[str, Any] = {
        "entries": [
            {
                "slot": s["slot"],
                "name": f"Neo {s['section']} {s['slot']}",
                "desc": f"Rust {s['id'][:3]}",
                "color": "green",
                "glyph": "q",
                "kind": "machine",
            }
            for s in part_slots(part, base)
        ]
    }
    if part == "places":
        reply["places"] = {
            key: [f"{key[:6]} {chr(97 + i)}{chr(97 + i)}" for i in range(fewest)]
            for key, (fewest, _, _) in _PLACE_LISTS.items()
        }
        reply["places"]["senses"] = {k: [f"{k} hum", "dust", "ozone"] for k in _SENSE_KEYS}
    return reply


_GOD: dict[str, Any] = {
    "id": "g",
    "name": "The Signal",
    "domain": "radio",
    "alignment": "neutral",
    "temperament": "calm",
    "likes": ["discover"],
    "dislikes": ["betray"],
    "law_affinities": ["iron_momentum"],
    "altar_glyph": "_",
    "altar_color": "cyan",
}


class _PartProvider:
    """Answers content calls by part. ``change(part, attempt, reply)`` may alter or fail one."""

    def __init__(self, base: dict[str, Any], change: Any = None, gods: bool = True) -> None:
        self.base = base
        self.gods = gods
        self.change = change or (lambda part, attempt, reply: reply)
        self.content_calls: list[tuple[str, int, str]] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        reply: Any = "failed"
        if req.kind == "genesis_content":
            part, attempt = req.context["part"], req.context["attempt"]
            self.content_calls.append((part, attempt, req.prompt))
            reply = self.change(part, attempt, _reply(part, self.base))
        elif req.kind == "pantheon" and self.gods:
            reply = {"gods": [{**_GOD, "id": f"g{i}", "name": f"Signal {i}"} for i in range(5)]}
        if isinstance(reply, str):
            return AIResponse(data=None, raw="", model="m", latency_s=0.0, error=reply)
        return AIResponse(data=reply, raw="", model="m", latency_s=0.0)


def _genesis(provider: _PartProvider, out: Path) -> GenesisResult:
    cfg = GenesisConfig(theme="Retro-atomic wasteland", seed=3)
    return asyncio.run(
        run_genesis(provider, BudgetManager(), cfg, out, mode="stock", themed=True)
    )


def test_themed_genesis_renames_everything_but_keeps_mechanics(
    tmp_path: Path, base: dict[str, Any]
) -> None:
    provider = _PartProvider(base)
    res = _genesis(provider, tmp_path / "v0")
    assert res.stock_parts == []
    assert len(provider.content_calls) == 4
    assert verify_manifest(res.rules_dir).ok

    looks = {"name", "desc", "color", "glyph", "tags", "abbr", "kind"}
    with InProcessRules(res.rules_dir) as rules:
        themed = rules.define()
        for key in ("races", "classes", "abilities", "skills", "item_templates",
                    "monster_templates", "terrain", "statuses", "stats"):
            old = [{k: v for k, v in e.items() if k not in looks} for e in base[key]]
            new = [{k: v for k, v in e.items() if k not in looks} for e in themed[key]]
            assert new == old, key
        for key in ("races", "classes", "item_templates", "monster_templates"):
            assert all(e["name"].startswith("Neo ") for e in themed[key]), key
        assert all(law["title"].startswith("Neo laws") for law in rules.laws)
        assert [law["mechanics"] for law in rules.laws] == [
            law["mechanics"] for law in base["laws"]
        ]


def test_retry_asks_only_for_what_was_invalid_and_rest_stays_stock(
    tmp_path: Path, base: dict[str, Any]
) -> None:
    def change(part: str, attempt: int, reply: dict[str, Any]) -> dict[str, Any]:
        if part == "items":
            reply["entries"][1]["name"] = reply["entries"][0]["name"]
            reply["entries"][2]["name"] = "x" * 60
            if attempt:
                reply["entries"] = [{**reply["entries"][1], "name": "Fixed Item"}]
        return reply

    provider = _PartProvider(base, change)
    res = _genesis(provider, tmp_path / "v0")
    assert res.stock_parts == ["items"]
    retries = [c for c in provider.content_calls if c[1] == 1]
    assert [c[0] for c in retries] == ["items"]
    slots = part_slots("items", base)
    asked = retries[0][2]
    assert f"{slots[1]['slot']}: {slots[1]['role']}" in asked
    assert f"{slots[2]['slot']}: {slots[2]['role']}" in asked
    assert f"{slots[5]['slot']}: {slots[5]['role']}" not in asked
    with InProcessRules(res.rules_dir) as rules:
        items = rules.define()["item_templates"]
    assert items[0]["name"].startswith("Neo ")
    assert items[1]["name"] == "Fixed Item"
    assert items[2]["name"] == base["item_templates"][2]["name"]


def test_failed_part_keeps_other_parts(tmp_path: Path, base: dict[str, Any]) -> None:
    provider = _PartProvider(base, lambda p, a, r: "timeout" if p == "monsters" else r)
    res = _genesis(provider, tmp_path / "v0")
    assert res.stock_parts == ["monsters"]
    assert [c[1] for c in provider.content_calls if c[0] == "monsters"] == [0]
    with InProcessRules(res.rules_dir) as rules:
        themed = rules.define()
    assert themed["monster_templates"] == base["monster_templates"]
    assert themed["races"][0]["name"].startswith("Neo ")


def test_no_content_at_all_leaves_a_valid_stock_world(
    tmp_path: Path, base: dict[str, Any]
) -> None:
    provider = _PartProvider(base, lambda p, a, r: "not_found", gods=False)
    res = _genesis(provider, tmp_path / "v0")
    assert res.stock_parts == ["people", "items", "monsters", "places", "gods"]
    assert not (res.rules_dir / CONTENT_NAME).exists()
    assert verify_manifest(res.rules_dir).ok
    with InProcessRules(res.rules_dir) as rules:
        assert rules.define()["races"] == base["races"]


def test_manifest_detects_changed_or_unlisted_pack(
    tmp_path: Path, base: dict[str, Any]
) -> None:
    rules_dir = _genesis(_PartProvider(base), tmp_path / "v0").rules_dir
    (rules_dir / CONTENT_NAME).write_text("{}", encoding="utf-8")
    assert not verify_manifest(rules_dir).ok
    plain = tmp_path / "plain"
    shutil.copytree(rules_dir, plain)
    manifest = json.loads((plain / "manifest.json").read_text(encoding="utf-8"))
    manifest["files"].pop(CONTENT_NAME)
    (plain / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert not verify_manifest(plain).ok


def test_game_map_prayer_and_codex_use_the_pack(tmp_path: Path, base: dict[str, Any]) -> None:
    rules_dir = _genesis(_PartProvider(base), tmp_path / "v0").rules_dir
    with InProcessRules(rules_dir) as rules:
        rdef = rules.define()
        places = rdef["places"]
        chunks = [
            generate_overworld_chunk(5, cx, cy, rdef) for cx in range(-2, 3) for cy in range(-2, 3)
        ]
        names = [c.name for c in chunks] + [e["name"] for c in chunks for e in c.exits]
        known = places["towns"] + places["dungeons"] + places["regions"]
        assert all(n.startswith(tuple(known)) for n in names)

        text = "\n".join(_tab_lines(Codex.from_game(rdef, rules.laws, [_GOD]), 3))
        assert "power_strike" not in text and "Neo abilities" in text

        state = new_game(rules, seed=9, pantheon=[_GOD], offline_mode=True)
        state.piety["g"] = 30
        res = pray_at_altar(
            state, "g", "Bless my blade with keen strength", rules,
            source_rules_dir=rules_dir, versions_root=tmp_path / "rules",
        )
    assert res.accepted, res.errors
    assert res.new_rules_dir is not None and verify_manifest(res.new_rules_dir).ok
    with InProcessRules(res.new_rules_dir) as patched:
        assert patched.define()["races"] == rdef["races"]


def test_genesis_makes_a_visual_theme_even_from_a_bad_answer(
    tmp_path: Path, base: dict[str, Any]
) -> None:
    class _Painter(_PartProvider):
        answer: Any = None

        async def generate(self, req: AIRequest) -> AIResponse:
            if req.kind == "visual_theme":
                return AIResponse(data=self.answer, raw="", model="m", latency_s=0.0)
            return await super().generate(req)

    painter = _Painter(base)
    painter.answer = {"name": "Rust Glow", "motion": "pulse", "band": 5, "colors": {}}
    res = _genesis(painter, tmp_path / "v0")
    assert res.visual_theme is not None and not res.is_stock
    assert (res.visual_theme["name"], res.visual_theme["motion"]) == ("Rust Glow", "pulse")
    assert res.visual_theme["band"].strip()

    painter.answer = {"gods": []}
    spare = _genesis(painter, tmp_path / "v1").visual_theme
    assert spare is not None and set(spare) == set(res.visual_theme)
