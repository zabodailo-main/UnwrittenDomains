"""AIProvider protocol, AIRequest, AIResponse, roles, and request hashing."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

ROLES: tuple[str, ...] = (
    "genesis",
    "law_patch",
    "arc",
    "map",
    "content",
    "summarize",
    "gm",
    "flavor",
    "illustration",
    "loading_art",
)

MODEL_OFF = "off"
"""Model id of a task that must not call any AI."""


def role_is_off(provider: Any, role: str) -> bool:
    """Return whether the player switched the AI off for ``role``."""
    check = getattr(provider, "role_is_off", None)
    return callable(check) and check(role) is True


@dataclass(frozen=True, slots=True)
class AIRequest:
    """A single structured generation request sent to an ``AIProvider``."""

    role: str
    kind: str
    schema_id: str
    prompt: str
    context: dict[str, Any] = field(default_factory=dict)
    max_latency_s: float = 30.0
    priority: int = 0
    model: str = ""
    conversation_id: str | None = None
    keep_session: bool = False


@dataclass(frozen=True, slots=True)
class AIResponse:
    """Normalized response returned by an ``AIProvider`` backend."""

    data: dict[str, Any] | None
    raw: str
    model: str
    latency_s: float
    usage: dict[str, Any] | None = None
    error: str | None = None
    conversation_id: str | None = None


def request_hash(req: AIRequest, model: str | None = None) -> str:
    """Compute the deterministic SHA-256 cache key for a request."""
    payload = {
        "kind": req.kind,
        "schema_id": req.schema_id,
        "prompt": req.prompt,
        "context": req.context,
        "model": req.model if model is None else model,
    }
    if req.conversation_id is not None:
        payload["conversation_id"] = req.conversation_id
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@runtime_checkable
class AIProvider(Protocol):
    """Protocol implemented by CLI, SDK, and replay AI backends."""

    async def generate(self, req: AIRequest) -> AIResponse:
        """Generate a response for ``req``."""
        ...
