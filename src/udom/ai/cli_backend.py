"""``agy`` print-mode AIProvider backend (verified in docs/spikes/agy.md)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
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
    raw_conv = env.get("conversation_id")
    conv_id = str(raw_conv) if isinstance(raw_conv, str) and raw_conv else None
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
                conversation_id=conv_id,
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
                conversation_id=conv_id,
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
                conversation_id=conv_id,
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
                        conversation_id=conv_id,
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
            conversation_id=conv_id,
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
    conversation_id: str | None = None,
) -> list[str]:
    """Build the verified locked-down ``agy`` print-mode command line.

    Never passes ``--dangerously-skip-permissions``.
    """
    cmd = [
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
    if conversation_id:
        cmd.extend(["--conversation", str(conversation_id)])
    return cmd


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
        sleep_fn: Callable[[float], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.agy_bin = agy_bin
        self.role_config: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (role_config or ROLE_DEFAULTS).items()
        }
        self._schema_resolver = schema_resolver
        self.max_retries = max(0, max_retries)
        self.backoff_s = max(0.0, backoff_s)
        self._runner = runner
        self._sleep = sleep_fn
        self._cancel_event = cancel_event or threading.Event()
        self._proc_lock = threading.Lock()
        self._active_procs: set[subprocess.Popen[str]] = set()
        self._fallback_active: dict[str, str] = {}

    def cancel(self) -> None:
        """Signal cancellation and terminate any active ``agy`` subprocess groups."""
        self._cancel_event.set()
        with self._proc_lock:
            procs = list(self._active_procs)
        for proc in procs:
            self._terminate_proc(proc)

    def reset_cancel(self) -> None:
        """Clear the cancellation flag so future calls may run."""
        self._cancel_event.clear()

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen[str], *, force: bool = False) -> None:
        if proc.poll() is not None:
            return
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill() if force else proc.terminate()
            except OSError:
                pass

    def _run_cancellable_popen(
        self,
        cmd: list[str],
        cwd: str,
        timeout_s: float,
    ) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
        """Run ``cmd`` via ``Popen`` with daemon readers, polling for cancel/timeout."""
        if self._cancel_event.is_set():
            return None, "cancelled"
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        with self._proc_lock:
            self._active_procs.add(proc)

        out_buf: list[str] = []
        err_buf: list[str] = []

        def _drain(stream: Any, target: list[str]) -> None:
            if stream is None:
                return
            try:
                target.append(stream.read())
            except OSError:
                pass

        t_out = threading.Thread(target=_drain, args=(proc.stdout, out_buf), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, err_buf), daemon=True)
        t_out.start()
        t_err.start()

        deadline = time.monotonic() + timeout_s
        aborted_reason: str | None = None
        try:
            while proc.poll() is None:
                if self._cancel_event.is_set():
                    aborted_reason = "cancelled"
                    break
                if time.monotonic() >= deadline:
                    aborted_reason = "subprocess_timeout"
                    break
                time.sleep(0.05)

            if aborted_reason is not None:
                self._terminate_proc(proc, force=False)
                try:
                    proc.wait(timeout=0.4)
                except subprocess.TimeoutExpired:
                    self._terminate_proc(proc, force=True)
                    try:
                        proc.wait(timeout=0.4)
                    except subprocess.TimeoutExpired:
                        pass
                t_out.join(timeout=0.5)
                t_err.join(timeout=0.5)
                return None, aborted_reason

            t_out.join(timeout=1.0)
            t_err.join(timeout=1.0)
            return (
                subprocess.CompletedProcess(
                    cmd, proc.returncode or 0, stdout="".join(out_buf), stderr="".join(err_buf)
                ),
                None,
            )
        finally:
            with self._proc_lock:
                self._active_procs.discard(proc)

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
                    conversation_id=req.conversation_id,
                )
                t0 = time.monotonic()
                timeout_s = max(5.0, req.max_latency_s + 10.0)
                try:
                    if self._runner is not None:
                        proc = self._runner(
                            cmd,
                            cwd=str(cwd_path),
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            text=True,
                            timeout=timeout_s,
                        )
                        err_reason = None
                    else:
                        proc, err_reason = self._run_cancellable_popen(
                            cmd, str(cwd_path), timeout_s
                        )
                    elapsed = round(time.monotonic() - t0, 3)
                    if err_reason == "cancelled":
                        return AIResponse(
                            data=None,
                            raw="",
                            model=model,
                            latency_s=elapsed,
                            error="cancelled",
                        )
                    if err_reason is not None or proc is None:
                        resp = AIResponse(
                            data=None,
                            raw="",
                            model=model,
                            latency_s=elapsed,
                            error=err_reason or "subprocess_timeout",
                        )
                        retryable = True
                    else:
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
                delay = self.backoff_s * (2**attempt)
                if self._sleep is not None:
                    self._sleep(delay)
                elif self._cancel_event.wait(delay):
                    return AIResponse(
                        data=None,
                        raw="",
                        model=model,
                        latency_s=resp.latency_s,
                        error="cancelled",
                    )

        assert last_resp is not None
        return last_resp

    async def generate(self, req: AIRequest) -> AIResponse:
        """Execute ``agy -p`` off the event loop and return normalized ``AIResponse``."""
        return await asyncio.to_thread(self._invoke_sync, req)
