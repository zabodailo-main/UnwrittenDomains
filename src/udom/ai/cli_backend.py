"""``agy`` print-mode AIProvider backend (verified in docs/spikes/agy.md)."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from udom.ai.provider import AIRequest, AIResponse, run_in_daemon_thread
from udom.ai.sessions import SessionArchive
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


# Illustrations need this one extra tool; every other lockdown rule stays in place.
IMAGE_SETTINGS: dict[str, Any] = {
    "permissions": {**DENY_SETTINGS["permissions"], "allow": ["generate_image(*)"]}
}
# By default agy hands a picture to a helper agent, and both read long instructions and write
# the whole prompt out again. This agent has only the image tool, for a quarter of the tokens.
_PAINTER = "udom-painter"
_PAINTER_FILE = f"""---
name: {_PAINTER}
description: Draws one picture.
tools: [generate_image]
excludeDefaultComponents: true
inheritCustomizations: false
---
Call generate_image exactly once, with aspect ratio 1:1 and the user's whole description of the \
picture as the prompt, unchanged. The first image is final, even with flaws. If the tool returns \
an error, stop. Then reply only: done
"""
# For versions of agy without custom agents.
_VIA_HELPER = """Use your image generation tool exactly once for the picture described below.

If you hand this to an image-generator subagent, begin its prompt with this rule, word for word: \
"Call the image tool exactly once. The first image is final, even with flaws. Never edit, refine, \
or regenerate it, because every image uses up a small quota. If the tool returns an error, stop \
and report it."

{prompt}

After the image is created, reply with only: done"""
_NO_AGENT = re.compile(r"unknown agent|not defined: -+agent")
IMAGE_TIMEOUT_S = 120.0
DEFAULT_QUOTA_PAUSE_S = 900.0
_MAX_IMAGE_BYTES = 20 * 1024 * 1024
_CONVERSATION_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{7,63}")
_HELPER_ID = re.compile(r'"conversationId":\s*"([0-9A-Za-z][0-9A-Za-z-]{7,63})"')


@dataclass(frozen=True, slots=True)
class ImageResult:
    """Outcome of one ``CliBackend.generate_image`` call."""

    data: bytes | None
    error: str | None = None
    usage: dict[str, Any] | None = None
    # Seconds until the picture quota resets, when the image tool refused for that reason.
    quota_reset_s: float | None = None
    # The image server had no free capacity. This has nothing to do with the player's quota.
    busy: bool = False


# ``agy`` cuts off the end of a prompt after about 192,000 characters, without an error.
MAX_PROMPT_BYTES = 180_000


def default_image_root() -> Path:
    """Return the folder where ``agy`` stores generated files per conversation."""
    return Path.home() / ".gemini" / "antigravity-cli" / "brain"


def is_agy_available(agy_bin: str = "agy") -> bool:
    """Return ``True`` if the ``agy`` CLI executable is available on ``PATH``."""
    return shutil.which(agy_bin) is not None or (
        os.path.isfile(agy_bin) and os.access(agy_bin, os.X_OK)
    )


def _picture_quota_reset_s(log: str) -> float | None:
    """Return the wait reported by the image tool in an ``agy`` log, or ``None``.

    ``agy`` still reports success then, and only the log holds the exact error. The text
    model's own short rate limits look alike but are retried by ``agy``, so they are ignored.
    """
    for line in reversed(log.splitlines()):
        if "error generating image" not in line or "exhausted" not in line.lower():
            continue
        found = re.search(r"reset after (?:(\d+)h)?(?:(\d+)m)?(?:(\d+)(?:\.\d+)?s)?", line)
        parts = [int(n or 0) for n in found.groups()] if found else []
        if not any(parts):
            return DEFAULT_QUOTA_PAUSE_S
        return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    return None


def _image_server_busy(log: str) -> bool:
    """Return whether the last image error in an ``agy`` log is a server without capacity."""
    errors = [line for line in log.splitlines() if "error generating image" in line]
    return bool(errors) and "no capacity available" in errors[-1].lower()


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


def build_agy_image_cmd(
    prompt: str,
    model: str,
    timeout_s: float,
    *,
    agy_bin: str = "agy",
    painter: bool = True,
) -> list[str]:
    """Build the ``agy`` command for one picture, allowing only the image tool.

    ``painter`` needs the agent file that ``_invoke_image`` puts into the working directory.
    """
    return [
        agy_bin,
        *(("--agent", _PAINTER) if painter else ()),
        "-p",
        prompt if painter else _VIA_HELPER.replace("{prompt}", prompt),
        "--output-format",
        "json",
        "--model",
        model,
        "--print-timeout",
        f"{max(1, int(round(timeout_s)))}s",
        "--disable-slash-commands",
        "--settings",
        json.dumps(IMAGE_SETTINGS, separators=(",", ":")),
    ]


def _read_generated_image(root: Path, conversation_id: Any) -> bytes | None:
    """Read the newest image of a conversation, never following a path given by the model."""
    if not isinstance(conversation_id, str) or not _CONVERSATION_ID.fullmatch(conversation_id):
        return None
    try:
        files = [
            (p.stat().st_mtime, p)
            for p in (root / conversation_id).iterdir()
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
            and p.is_file()
            and not p.is_symlink()
            and p.stat().st_size <= _MAX_IMAGE_BYTES
        ]
        return max(files)[1].read_bytes() if files else None
    except OSError:
        return None


def _read_transcript(root: Path, conversation_id: str) -> list[dict[str, Any]]:
    logs = root / conversation_id / ".system_generated" / "logs"
    for name in ("transcript_full.jsonl", "transcript.jsonl"):
        try:
            lines = (logs / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        steps = []
        for line in lines:
            try:
                step = json.loads(line)
            except ValueError:
                continue
            if isinstance(step, dict):
                steps.append(step)
        return steps
    return []


def _with_helper_usage(
    root: Path, conversation_id: str | None, usage: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Add the tokens of the helper agents that ``agy`` started, which its own total leaves out."""
    if usage is None or not conversation_id or not _CONVERSATION_ID.fullmatch(conversation_id):
        return usage
    total = dict(usage)
    seen = {conversation_id}
    waiting = [conversation_id]
    while waiting:
        cid = waiting.pop()
        for step in _read_transcript(root, cid):
            if cid != conversation_id:
                counts = {
                    k: n if isinstance(n := step.get(k), int) else 0
                    for k in ("input_tokens", "output_tokens", "cache_read_tokens")
                }
                counts["total_tokens"] = counts["input_tokens"] + counts["output_tokens"]
                for key, count in counts.items():
                    total[key] = int(total.get(key) or 0) + count
            if step.get("type") != "GENERIC":
                continue
            for helper in _HELPER_ID.findall(str(step.get("content", ""))):
                if helper not in seen:
                    seen.add(helper)
                    waiting.append(helper)
    return total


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
        image_root: Path | None = None,
        sessions: SessionArchive | None = None,
    ) -> None:
        self.agy_bin = agy_bin
        self.role_config: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (role_config or ROLE_DEFAULTS).items()
        }
        self._schema_resolver = schema_resolver
        self.max_retries = max(0, max_retries)
        self.backoff_s = max(0.0, backoff_s)
        self._runner = runner
        self._has_painter = True
        self._image_root = image_root or default_image_root()
        self._sleep = sleep_fn
        self._sessions = sessions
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
        cancel_event: threading.Event | None = None,
    ) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
        """Run ``cmd`` via ``Popen`` with daemon readers, polling for cancel/timeout.

        A call with its own ``cancel_event`` is not affected by ``cancel()``.
        """
        cancelled = cancel_event or self._cancel_event
        if cancelled.is_set():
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
        if cancel_event is None:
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
                if cancelled.is_set():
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
                resp: AIResponse | None = None
                if self._sessions is not None:
                    self._sessions.begin(empty_cwd, req.kind)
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
                finally:
                    if self._sessions is not None:
                        cid = resp.conversation_id if resp is not None else None
                        self._sessions.finish(empty_cwd, cid, keep=req.keep_session)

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

    def generate_image(self, prompt: str, *, cancel_event: threading.Event) -> ImageResult:
        """Ask ``agy`` for one picture and return its bytes. Blocks for about 30 seconds."""
        cfg = self.role_config.get("illustration", ROLE_DEFAULTS["illustration"])
        model = self._fallback_active.get("illustration") or str(cfg["model"])
        fallback = cfg.get("fallback_model")
        result = self._invoke_image(prompt, model, cancel_event)
        if (
            result.error
            and fallback
            and fallback != model
            and _is_availability_error(result.error)
        ):
            self._fallback_active["illustration"] = str(fallback)
            result = self._invoke_image(prompt, str(fallback), cancel_event)
        return result

    def _invoke_image(
        self, prompt: str, model: str, cancel_event: threading.Event
    ) -> ImageResult:
        painter = self._has_painter
        cmd = build_agy_image_cmd(
            prompt, model, IMAGE_TIMEOUT_S, agy_bin=self.agy_bin, painter=painter
        )
        timeout_s = IMAGE_TIMEOUT_S + 10.0
        with (
            tempfile.TemporaryDirectory(prefix="udom_agy_cwd_") as empty_cwd,
            tempfile.TemporaryDirectory(prefix="udom_agy_log_") as log_dir,
        ):
            if painter:
                agents = Path(empty_cwd) / ".agents" / "agents"
                agents.mkdir(parents=True)
                (agents / f"{_PAINTER}.md").write_text(_PAINTER_FILE, encoding="utf-8")
            log = Path(log_dir) / "agy.log"
            cmd += ["--log-file", str(log)]
            if self._sessions is not None:
                self._sessions.begin(empty_cwd, "picture")
            cid = None
            try:
                result, cid = self._run_image(cmd, empty_cwd, timeout_s, cancel_event)
            finally:
                if self._sessions is not None:
                    self._sessions.finish(empty_cwd, cid)
            if result.data is None and log.is_file():
                text = log.read_text(encoding="utf-8", errors="replace")
                busy = _image_server_busy(text)
                reset_s = None if busy else _picture_quota_reset_s(text)
                result = replace(result, quota_reset_s=reset_s, busy=busy)
        if painter and result.error and _NO_AGENT.search(result.error):
            self._has_painter = False
            return self._invoke_image(prompt, model, cancel_event)
        return result

    def _run_image(
        self, cmd: list[str], empty_cwd: str, timeout_s: float, cancel_event: threading.Event
    ) -> tuple[ImageResult, str | None]:
        try:
            if self._runner is not None:
                proc = self._runner(
                    cmd,
                    cwd=empty_cwd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
                reason = None
            else:
                proc, reason = self._run_cancellable_popen(
                    cmd, empty_cwd, timeout_s, cancel_event
                )
        except subprocess.TimeoutExpired:
            return ImageResult(None, "timeout"), None
        except OSError as exc:
            return ImageResult(None, f"agy_exec_error: {exc}"), None
        if proc is None:
            return ImageResult(None, "timeout" if reason == "subprocess_timeout" else reason), None
        try:
            env = json.loads(proc.stdout)
        except json.JSONDecodeError:
            env = None
        if not isinstance(env, dict):
            timed_out = proc.returncode == 3 or "DEADLINE_EXCEEDED" in proc.stderr
            detail = proc.stderr.strip()[:300] or "unexpected agy output"
            return ImageResult(None, "timeout" if timed_out else detail), None
        cid = env.get("conversation_id")
        cid = cid if isinstance(cid, str) else None
        usage = env.get("usage") if isinstance(env.get("usage"), dict) else None
        usage = _with_helper_usage(self._image_root, cid, usage)
        if env.get("status") == "ERROR" or proc.returncode != 0:
            detail = "timeout" if proc.returncode == 3 else str(env.get("error") or "agy failed")
            return ImageResult(None, detail[:300], usage), cid
        data = _read_generated_image(self._image_root, cid)
        return ImageResult(data, None if data else "agy did not create an image", usage), cid

    async def generate(self, req: AIRequest) -> AIResponse:
        """Execute ``agy -p`` off the event loop and return normalized ``AIResponse``."""
        return await run_in_daemon_thread(self._invoke_sync, req, name="udom-agy-call")
