"""Unit tests for AIProvider protocol and ReplayBackend."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from udom.ai.provider import ROLES, AIProvider, AIRequest, AIResponse, request_hash
from udom.ai.replay_backend import ReplayBackend, ReplayMissError, save_entry

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "ai_responses"


def _sample_request(**overrides: object) -> AIRequest:
    base: dict[str, object] = {
        "role": "flavor",
        "kind": "flavor",
        "schema_id": "flavor.v1",
        "prompt": "Describe a cracked obsidian altar.",
        "context": {"biome": "ashen_steppe", "turn": 12},
        "model": "gemini-4-hydrogen-low",
    }
    base.update(overrides)
    return AIRequest(**base)  # type: ignore[arg-type]


def test_roles_and_protocol() -> None:
    assert "genesis" in ROLES
    assert "law_patch" in ROLES
    assert "gm" in ROLES
    backend = ReplayBackend(FIXTURES_DIR)
    assert isinstance(backend, AIProvider)


def test_request_hash_is_deterministic_and_sensitive() -> None:
    r1 = _sample_request(context={"a": 1, "b": 2})
    r2 = _sample_request(context={"b": 2, "a": 1})
    assert request_hash(r1) == request_hash(r2)
    assert request_hash(r1) != request_hash(_sample_request(prompt="Other prompt."))
    assert request_hash(r1) != request_hash(_sample_request(kind="map"))
    assert request_hash(r1) != request_hash(_sample_request(schema_id="other.v1"))
    assert request_hash(r1) != request_hash(r1, model="gemini-4-neon-high")


def test_directory_hit_from_checked_in_fixture() -> None:
    req = _sample_request()
    backend = ReplayBackend(FIXTURES_DIR)
    resp = asyncio.run(backend.generate(req))
    assert resp.error is None
    assert resp.data == {"text": "A cracked obsidian altar hums beneath pale ash."}
    assert resp.model == "gemini-4-hydrogen-low"
    assert resp.usage == {"input_tokens": 24, "output_tokens": 11}


def test_mapping_file_hit(tmp_path: Path) -> None:
    req = _sample_request(prompt="Name a cold ruin.")
    key = request_hash(req)
    mapping_path = tmp_path / "responses.json"
    mapping_path.write_text(
        json.dumps(
            {
                key: {
                    "data": {"name": "Frostvault"},
                    "raw": '{"name": "Frostvault"}',
                    "model": "gemini-4-hydrogen-low",
                    "latency_s": 0.42,
                }
            }
        ),
        encoding="utf-8",
    )
    backend = ReplayBackend(mapping_path)
    resp = asyncio.run(backend.generate(req))
    assert resp.error is None
    assert resp.data == {"name": "Frostvault"}
    assert resp.latency_s == pytest.approx(0.42)


def test_save_entry_round_trip(tmp_path: Path) -> None:
    req = _sample_request(model="")
    resp = AIResponse(
        data={"text": "Ash falls in silence."},
        raw='{"text": "Ash falls in silence."}',
        model="gemini-4-hydrogen-low",
        latency_s=0.31,
        usage={"total_tokens": 30},
    )
    saved = save_entry(tmp_path, req, resp, model="gemini-4-hydrogen-low")
    assert saved.is_file()

    backend = ReplayBackend(tmp_path, default_model="gemini-4-hydrogen-low")
    replayed = asyncio.run(backend.generate(req))
    assert replayed == resp


def test_miss_returns_error_or_raises(tmp_path: Path) -> None:
    req = _sample_request(prompt="Never recorded.")
    key = request_hash(req)

    soft = ReplayBackend(tmp_path, raise_on_miss=False)
    resp = asyncio.run(soft.generate(req))
    assert resp.data is None
    assert resp.error == f"replay_miss:{key}"

    strict = ReplayBackend(tmp_path, raise_on_miss=True)
    with pytest.raises(ReplayMissError) as exc_info:
        asyncio.run(strict.generate(req))
    assert key in str(exc_info.value)
