"""Deterministic ReplayBackend for offline tests, debugging, and replays."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from udom.ai.provider import AIRequest, AIResponse, request_hash


class ReplayMissError(KeyError):
    """Raised when a replay lookup misses and ``raise_on_miss`` is enabled."""


def _response_from_dict(raw_entry: dict[str, Any]) -> AIResponse:
    """Parse either a direct AIResponse dict or an ``ai_cache/`` envelope dict."""
    payload = raw_entry.get("response", raw_entry)
    if not isinstance(payload, dict):
        raise ValueError("Replay entry response payload must be a JSON object.")
    return AIResponse(
        data=payload.get("data"),
        raw=str(payload.get("raw", "")),
        model=str(payload.get("model", "")),
        latency_s=float(payload.get("latency_s", 0.0)),
        usage=payload.get("usage"),
        error=payload.get("error"),
    )


def save_entry(
    directory: Path,
    req: AIRequest,
    resp: AIResponse,
    *,
    model: str | None = None,
    accepted: bool = True,
) -> Path:
    """Write a recorded request/response envelope to ``directory/<hash>.json``."""
    directory.mkdir(parents=True, exist_ok=True)
    effective_model = (req.model or resp.model) if model is None else model
    key = request_hash(req, model=effective_model)
    out = directory / f"{key}.json"
    envelope = {
        "request_hash": key,
        "request": asdict(req),
        "response": asdict(resp),
        "model": resp.model or effective_model,
        "latency_s": resp.latency_s,
        "accepted": accepted,
    }
    out.write_text(json.dumps(envelope, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out


class ReplayBackend:
    """Serves recorded ``AIResponse`` entries looked up by ``request_hash``."""

    def __init__(
        self,
        source: Path | str,
        *,
        default_model: str = "",
        raise_on_miss: bool = False,
    ) -> None:
        self.source = Path(source)
        self.default_model = default_model
        self.raise_on_miss = raise_on_miss
        self._mapping: dict[str, dict[str, Any]] | None = None
        if self.source.is_file():
            loaded = json.loads(self.source.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError(f"Replay mapping file must be a JSON object: {self.source}")
            self._mapping = loaded

    def _lookup(self, key: str) -> AIResponse | None:
        if self._mapping is not None:
            entry = self._mapping.get(key)
            if entry is None:
                return None
            return _response_from_dict(entry)
        candidate = self.source / f"{key}.json"
        if not candidate.is_file():
            return None
        loaded = json.loads(candidate.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Replay entry file must be a JSON object: {candidate}")
        return _response_from_dict(loaded)

    async def generate(self, req: AIRequest) -> AIResponse:
        """Return the recorded response for ``req``, or handle a cache miss."""
        effective_model = req.model or self.default_model
        key = request_hash(req, model=effective_model)
        hit = self._lookup(key)
        if hit is not None:
            return hit
        if self.raise_on_miss:
            raise ReplayMissError(key)
        return AIResponse(
            data=None,
            raw="",
            model=effective_model,
            latency_s=0.0,
            usage=None,
            error=f"replay_miss:{key}",
        )
