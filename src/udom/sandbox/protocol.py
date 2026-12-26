"""NDJSON request/response protocol types for the bwrap sandbox worker."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RPCRequest:
    """Single RPC call sent to the sandbox worker over stdin."""

    id: int
    fn: str
    args: dict[str, Any]
    seed: int = 0

    def to_line(self) -> str:
        return json.dumps(
            {"id": self.id, "fn": self.fn, "args": self.args, "seed": self.seed},
            separators=(",", ":"),
            ensure_ascii=False,
        )


@dataclass(frozen=True)
class RPCResponse:
    """Single RPC response read from the sandbox worker over stdout."""

    id: int
    ok: bool
    result: Any = None
    error: str | None = None
    trace: str | None = None


def encode_request(req: RPCRequest) -> str:
    """Encode an ``RPCRequest`` as a single newline-terminated NDJSON string."""
    return req.to_line() + "\n"


def decode_request(line: str) -> RPCRequest:
    """Decode one NDJSON request line."""
    data = json.loads(line)
    if not isinstance(data, dict) or "id" not in data or "fn" not in data:
        raise ValueError("Invalid RPC request envelope.")
    return RPCRequest(
        id=int(data["id"]),
        fn=str(data["fn"]),
        args=dict(data.get("args") or {}),
        seed=int(data.get("seed", 0)),
    )


def encode_response(resp: RPCResponse) -> str:
    """Encode an ``RPCResponse`` as a single newline-terminated NDJSON string."""
    payload: dict[str, Any] = {"id": resp.id, "ok": resp.ok}
    if resp.ok:
        payload["result"] = resp.result
    else:
        payload["error"] = resp.error or "unknown error"
        if resp.trace:
            payload["trace"] = resp.trace
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n"


def decode_response(line: str) -> RPCResponse:
    """Decode one NDJSON response line."""
    data = json.loads(line)
    if not isinstance(data, dict) or "id" not in data or "ok" not in data:
        raise ValueError("Invalid RPC response envelope.")
    return RPCResponse(
        id=int(data["id"]),
        ok=bool(data["ok"]),
        result=data.get("result"),
        error=data.get("error"),
        trace=data.get("trace"),
    )
