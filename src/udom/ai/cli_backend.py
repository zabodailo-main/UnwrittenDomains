"""``agy`` print-mode AIProvider backend (verified in docs/spikes/agy.md)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from udom.ai.provider import AIRequest, AIResponse
from udom.config import ROLE_DEFAULTS

# Explicit tool-lockdown policy (docs/spikes/agy.md §3):
# baseline and --sandbox alone allowed shell execution; --settings deny blocked it cleanly.
DENY_SETTINGS: dict[str, Any] = {
    "permissions": {
        "deny": [
            "command(*)",
            "read_file(*)",
            "read(*)",
            "write_file(*)",
            "write(*)",
            "edit_file(*)",
            "search_web(*)",
        ]
    }
}


def is_agy_available(agy_bin: str = "agy") -> bool:
    """Return ``True`` if the ``agy`` CLI executable is available on ``PATH``."""
    return shutil.which(agy_bin) is not None or (
        os.path.isfile(agy_bin) and os.access(agy_bin, os.X_OK)
    )


def _is_availability_error(message: str) -> bool:
    low = message.lower()
    return any(
        tok in low
        for tok in (
            "invalid model selection",
            "not recognized as a known model",
            "model unavailable",
            "not available on your plan",
        )
    )


def _parse_agy_output(
    returncode: int,
    stdout: str,
    stderr: str,
    model: str,
    elapsed_s: float,
) -> tuple[AIResponse, bool]:
    """Parse ``agy --output-format json`` output. Returns ``(response, retryable)``."""
    raw = stdout.strip()
    if returncode == 3 or "DEADLINE_EXCEEDED" in stderr:
        return (
            AIResponse(
                data=None,
                raw=raw,
                model=model,
                latency_s=elapsed_s,
                error="timeout",
            ),
            True,
        )

    if not raw:
        err = stderr.strip()[:300] or f"agy exited with code {returncode} and empty stdout"
        return (
            AIResponse(
                data=None,
                raw="",
                model=model,
                latency_s=elapsed_s,
                error=err,
            ),
            returncode != 0 and not _is_availability_error(err),
        )

    try:
        env = json.loads(raw)
    except json.JSONDecodeError as exc:
        return (
            AIResponse(
                data=None,
                raw=raw,
                model=model,
                latency_s=elapsed_s,
                error=f"invalid_json_envelope: {exc}",
            ),
            True,
        )

    if not isinstance(env, dict):
        return (
            AIResponse(
                data=None,
                raw=raw,
                model=model,
                latency_s=elapsed_s,
                error="unexpected_envelope_type",
            ),
            False,
        )

    usage = env.get("usage") if isinstance(env.get("usage"), dict) else None
    if env.get("status") == "ERROR" or returncode != 0:
        err = str(env.get("error") or stderr.strip()[:300] or f"exit_code:{returncode}")
        retryable = not _is_availability_error(err)
        return (
            AIResponse(
                data=None,
                raw=raw,
                model=model,
                latency_s=elapsed_s,
                usage=usage,
                error=err,
            ),
            retryable,
        )

    if env.get("denied_actions"):
        return (
            AIResponse(
                data=None,
                raw=raw,
                model=model,
                latency_s=elapsed_s,
                usage=usage,
                error=f"denied_actions:{env['denied_actions']}",
            ),
            False,
        )

    data = env.get("structured_output")
    if isinstance(data, dict):
        return (
            AIResponse(
                data=data,
                raw=raw,
                model=model,
                latency_s=elapsed_s,
                usage=usage,
                error=None,
            ),
            False,
        )

    resp_str = env.get("response")
    if isinstance(resp_str, str) and resp_str.strip().startswith("{"):
        try:
            parsed = json.loads(resp_str)
            if isinstance(parsed, dict):
                return (
                    AIResponse(
                        data=parsed,
                        raw=raw,
                        model=model,
                        latency_s=elapsed_s,
                        usage=usage,
                        error=None,
                    ),
                    False,
                )
        except json.JSONDecodeError:
            pass

    return (
        AIResponse(
            data=None,
            raw=raw,
            model=model,
            latency_s=elapsed_s,
            usage=usage,
            error="empty_structured_output",
        ),
        True,
    )


def build_agy_cmd(
    prompt: str,
    schema_path: Path,
    model: str,
    timeout_s: float,
    *,
    agy_bin: str = "agy",
) -> list[str]:
    """Build the verified locked-down ``agy`` print-mode command line.

    Never passes ``--dangerously-skip-permissions``.
    """
    return [
        agy_bin,
        "-p",
        prompt,
        "--output-format",
        "json",
        "--json-schema",
        str(schema_path),
        "--model",
        model,
        "--print-timeout",
        f"{max(1, int(round(timeout_s)))}s",
        "--disable-slash-commands",
        "--settings",
        json.dumps(DENY_SETTINGS, separators=(",", ":")),
    ]


class CliBackend:
    """Live ``AIProvider`` calling ``agy -p`` in an empty scratch directory."""

    def __init__(
        self,
        *,
        agy_bin: str = "agy",
        role_config: dict[str, dict[str, Any]] | None = None,
        schema_resolver: Callable[[str], Path] | None = None,
        max_retries: int = 2,
        backoff_s: float = 0.75,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.agy_bin = agy_bin
        self.role_config: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (role_config or ROLE_DEFAULTS).items()
        }
        self._schema_resolver = schema_resolver
        self.max_retries = max(0, max_retries)
        self.backoff_s = max(0.0, backoff_s)
        self._runner = runner or subprocess.run
        self._sleep = sleep_fn
        self._fallback_active: dict[str, str] = {}

    def resolve_model(self, req: AIRequest) -> str:
        """Choose the active model ID for ``req``, honoring session fallback switches."""
        if req.model:
            return req.model
        if req.role in self._fallback_active:
            return self._fallback_active[req.role]
        cfg = self.role_config.get(req.role, ROLE_DEFAULTS.get("content", {}))
        return str(cfg.get("model", "gemini-helium-low"))

    def _resolve_schema_path(self, schema_id: str, work_dir: Path) -> Path:
        if self._schema_resolver is not None:
            return self._schema_resolver(schema_id)
        from udom.ai.schemas import schema_path

        sp = schema_path(schema_id)
        if sp.is_file():
            return sp
        # Fallback permissive object schema if caller passed an inline/custom ID.
        tmp = work_dir / "fallback.schema.json"
        tmp.write_text('{"type":"object"}', encoding="utf-8")
        return tmp

    def _invoke_sync(self, req: AIRequest) -> AIResponse:
        model = self.resolve_model(req)
        role_cfg = self.role_config.get(req.role, {})
        fallback_model = role_cfg.get("fallback_model")
        last_resp: AIResponse | None = None
        switched = False

        for attempt in range(self.max_retries + 1):
            with tempfile.TemporaryDirectory(prefix="udom_agy_cwd_") as empty_cwd:
                cwd_path = Path(empty_cwd)
                sp = self._resolve_schema_path(req.schema_id, cwd_path)
                cmd = build_agy_cmd(
                    req.prompt,
                    sp,
                    model,
                    req.max_latency_s,
                    agy_bin=self.agy_bin,
                )
                t0 = time.monotonic()
                try:
                    proc = self._runner(
                        cmd,
                        cwd=str(cwd_path),
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=max(5.0, req.max_latency_s + 10.0),
                    )
                    elapsed = round(time.monotonic() - t0, 3)
                    resp, retryable = _parse_agy_output(
                        proc.returncode, proc.stdout, proc.stderr, model, elapsed
                    )
                except subprocess.TimeoutExpired:
                    elapsed = round(time.monotonic() - t0, 3)
                    resp = AIResponse(
                        data=None,
                        raw="",
                        model=model,
                        latency_s=elapsed,
                        error="subprocess_timeout",
                    )
                    retryable = True
                except OSError as exc:
                    return AIResponse(
                        data=None,
                        raw="",
                        model=model,
                        latency_s=0.0,
                        error=f"agy_exec_error: {exc}",
                    )

            last_resp = resp
            if resp.error is None:
                return resp

            if (
                not switched
                and fallback_model
                and model != fallback_model
                and _is_availability_error(resp.error)
            ):
                self._fallback_active[req.role] = str(fallback_model)
                model = str(fallback_model)
                switched = True
                continue

            if not retryable or attempt >= self.max_retries:
                return resp
            if self.backoff_s > 0:
                self._sleep(self.backoff_s * (2**attempt))

        assert last_resp is not None
        return last_resp

    async def generate(self, req: AIRequest) -> AIResponse:
        """Execute ``agy -p`` off the event loop and return normalized ``AIResponse``."""
        return await asyncio.to_thread(self._invoke_sync, req)
