"""AIProvider protocol, AIRequest, AIResponse, roles, and request hashing."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from udom.config import ROLE_DEFAULTS


async def run_in_daemon_thread[T](
    func: Callable[..., T],
    /,
    *args: Any,
    name: str = "udom-ai-worker",
    **kwargs: Any,
) -> T:
    """Run ``func`` on a daemon thread without touching the default executor.

    Using ``asyncio.to_thread()`` submits work to a ``ThreadPoolExecutor`` whose
    threads Python joins in ``concurrent.futures.thread._python_exit()``, which
    can hang process exit when a background AI request is still in flight.
    """
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[T] = loop.create_future()
    ctx = contextvars.copy_context()

    def _set_result(value: T) -> None:
        if not fut.done():
            fut.set_result(value)

    def _set_exception(exc: BaseException) -> None:
        if not fut.done():
            fut.set_exception(exc)

    def _runner() -> None:
        try:
            result = ctx.run(func, *args, **kwargs)
        except BaseException as exc:
            try:
                loop.call_soon_threadsafe(_set_exception, exc)
            except RuntimeError:
                pass
        else:
            try:
                loop.call_soon_threadsafe(_set_result, result)
            except RuntimeError:
                pass

    threading.Thread(target=_runner, name=name, daemon=True).start()
    return await fut

ROLES: tuple[str, ...] = tuple(ROLE_DEFAULTS)

MODEL_OFF = "off"
"""Model id of a task that must not call any AI."""


def role_is_off(provider: Any, role: str) -> bool:
    """Return whether the player switched the AI off for ``role``."""
    check = getattr(provider, "role_is_off", None)
    return callable(check) and check(role) is True


def works_online(provider: Any, role: str) -> bool:
    """Return whether ``role`` is neither switched off nor done by a local model."""
    check = getattr(provider, "role_is_local", None)
    return not role_is_off(provider, role) and not (callable(check) and check(role) is True)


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
