"""Request-hash AI response cache persisted inside a save directory."""

from __future__ import annotations

import json
from pathlib import Path

from udom.ai.provider import AIProvider, AIRequest, AIResponse, request_hash, role_is_off
from udom.ai.replay_backend import _response_from_dict, save_entry


class CachedAIProvider:
    """Wraps an ``AIProvider`` with a persistent ``<cache_dir>/<hash>.json`` cache."""

    def __init__(
        self,
        inner: AIProvider,
        cache_dir: Path | str,
        *,
        default_model: str = "",
    ) -> None:
        self.inner = inner
        self.cache_dir = Path(cache_dir)
        self.default_model = default_model

    def _effective_model(self, req: AIRequest) -> str:
        if req.model:
            return req.model
        resolve = getattr(self.inner, "resolve_model", None)
        if callable(resolve):
            return str(resolve(req))
        return self.default_model

    def role_is_off(self, role: str) -> bool:
        return role_is_off(self.inner, role)

    def role_is_local(self, role: str) -> bool:
        check = getattr(self.inner, "role_is_local", None)
        return callable(check) and check(role) is True

    async def generate(self, req: AIRequest) -> AIResponse:
        model = self._effective_model(req)
        key = request_hash(req, model=model)
        candidate = self.cache_dir / f"{key}.json"
        if candidate.is_file():
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return _response_from_dict(loaded)

        resp = await self.inner.generate(req)
        if resp.error is None and resp.data is not None:
            save_entry(self.cache_dir, req, resp, model=model, accepted=True)
        return resp
