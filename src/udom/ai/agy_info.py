"""Helpers for live ``agy usage --json`` quota bars, model catalog, and block meters."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from udom.ai.provider import MODEL_OFF
from udom.ai.sessions import agy_home

# Verified from `agy models` on SteamOS (2026-12-26).
FALLBACK_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (XHigh)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-carbon-medium", "Gemini Carbon (Medium)"),
    ("gemini-4-carbon-high", "Gemini Carbon (High)"),
    ("gemini-4-carbon-low", "Gemini Carbon (Low)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (XHigh)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-low", "Gemini Helium (Low)"),
    ("gemini-4-hydrogen-high", "Gemini Hydrogen (High)"),
    ("gemini-4-hydrogen-xhigh", "Gemini Hydrogen (XHigh)"),
    ("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)"),
    ("gemini-4-hydrogen-low", "Gemini Hydrogen (Low)"),
    ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)"),
    ("gemini-pro-orchestrator", "Orchestrator (Carbon)"),
    ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)"),
    ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)"),
)


def model_context_window(model_id: str) -> int:
    """Return nominal context window tokens for ``model_id``."""
    from udom.ai.ollama_backend import is_local_model

    if is_local_model(model_id):
        return 8_192
    low = (model_id or "").lower()
    if low.startswith(("claude", "gpt")):
        return 200_000
    return 1_000_000


def model_quota_group(model_id: str) -> tuple[str, str]:
    """Return ``(bucket_id, display_group)`` for the 5-hour quota bucket of ``model_id``."""
    from udom.ai.ollama_backend import is_local_model

    if is_local_model(model_id):
        return "local", "Local"
    low = (model_id or "").lower()
    if low.startswith(("claude", "gpt")):
        return "3p-5h", "Claude"
    return "gemini-5h", "Gemini"


def model_display_name(
    model_id: str,
    catalog: list[tuple[str, str]] | tuple[tuple[str, str], ...] | None = None,
) -> str:
    """Return human-readable label for ``model_id``."""
    from udom.ai.ollama_backend import is_local_model, strip_local_prefix

    if not model_id or model_id == "offline":
        return "Offline"
    if model_id == MODEL_OFF:
        return "Off"
    source = catalog or FALLBACK_MODELS
    for mid, label in source:
        if mid == model_id:
            return label
    if is_local_model(model_id):
        return f"Local: {strip_local_prefix(model_id)}"
    return model_id


def format_reset_countdown(reset_iso: str, *, now_utc: datetime | None = None) -> str:
    """Format an ISO-8601 UTC reset timestamp as compact ``57m``, ``1h43m``, or ``3d21h``."""
    raw = str(reset_iso or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    now = now_utc or datetime.now(UTC)
    delta_s = int((dt - now).total_seconds())
    if delta_s <= 0:
        return "now"
    days, rem = divmod(delta_s, 86400)
    hours, rem = divmod(rem, 3600)
    mins = max(1, rem // 60) if (days == 0 and hours == 0) else (rem // 60)
    if days > 0:
        return f"{days}d{hours}h"
    if hours > 0:
        return f"{hours}h{mins:02d}m"
    return f"{mins}m"


def render_block_bar(fraction: float, width: int = 8) -> tuple[str, str]:
    """Return ``(filled, empty)`` segments using ``█`` and ``░``."""
    w = max(2, int(width))
    clamped = max(0.0, min(1.0, float(fraction)))
    filled = round(clamped * w)
    if clamped > 0.01 and filled == 0:
        filled = 1
    filled = max(0, min(w, filled))
    return "█" * filled, "░" * (w - filled)


def parse_agy_usage_json(stdout: str) -> dict[str, dict[str, Any]]:
    """Parse ``agy usage --json`` envelope into ``{bucket_id: info_dict}``."""
    raw = stdout.strip()
    if not raw:
        return {}
    try:
        env = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(env, dict):
        return {}
    groups = env.get("command", {}).get("data", {}).get("groups", [])
    if not isinstance(groups, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        for bucket in group.get("buckets", ()):
            if not isinstance(bucket, dict):
                continue
            bid = str(bucket.get("id", "")).strip()
            if not bid:
                continue
            rem = bucket.get("remaining_fraction")
            try:
                rem_f = max(0.0, min(1.0, float(rem)))
            except (TypeError, ValueError):
                rem_f = 0.0
            out[bid] = {
                "remaining_fraction": rem_f,
                "reset_time": str(bucket.get("reset_time", "")),
                "description": str(bucket.get("description", "")),
                "window": str(bucket.get("window", "")),
            }
    return out


def parse_agy_credits_json(stdout: str) -> int | None:
    """Parse ``agy -p /credits --output-format json`` into the remaining AI credits."""
    try:
        return max(0, int(json.loads(stdout)["command"]["data"]["remaining_credits"]))
    except (ValueError, TypeError, KeyError):
        return None


def parse_agy_models_text(stdout: str) -> list[tuple[str, str]]:
    """Parse ``agy models`` output (stripping ``\\r`` spinner frames)."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw_chunk in stdout.splitlines():
        line = raw_chunk.split("\r")[-1].strip()
        if not line or "Fetching available models" in line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        mid, label = parts[0].strip(), parts[1].strip()
        if not mid or mid in seen or " " in mid:
            continue
        # Basic sanity check that first token looks like a model ID.
        if "-" not in mid and not mid.isalnum():
            continue
        seen.add(mid)
        out.append((mid, label))
    return out


def fetch_agy_usage(
    *,
    agy_bin: str = "agy",
    timeout_s: float = 6.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Invoke ``agy usage --json`` safely, returning ``{}`` on any failure."""
    run = runner or subprocess.run
    try:
        proc = run(
            [agy_bin, "usage", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    return parse_agy_usage_json(proc.stdout)


def fetch_agy_credits(
    *,
    agy_bin: str = "agy",
    timeout_s: float = 6.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    settings_path: Path | None = None,
) -> dict[str, Any]:
    """Return ``{"remaining", "enabled"}`` for AI credits, or ``{}`` if unknown.

    ``enabled`` is the user's own "Use AI Credits" setting in ``agy``. It is only read here.
    """
    run = runner or subprocess.run
    try:
        proc = run(
            [agy_bin, "-p", "/credits", "--output-format", "json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    remaining = parse_agy_credits_json(proc.stdout) if proc.returncode == 0 else None
    if remaining is None:
        return {}
    try:
        path = settings_path or agy_home() / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8"))
        enabled = isinstance(settings, dict) and settings.get("useG1Credits") is True
    except (OSError, ValueError):
        enabled = False
    return {"remaining": remaining, "enabled": enabled}


def fetch_agy_models(
    *,
    agy_bin: str = "agy",
    timeout_s: float = 8.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> list[tuple[str, str]]:
    """Invoke ``agy models`` safely, falling back to ``FALLBACK_MODELS`` on failure."""
    run = runner or subprocess.run
    try:
        proc = run(
            [agy_bin, "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except (OSError, subprocess.TimeoutExpired):
        return list(FALLBACK_MODELS)
    if proc.returncode != 0:
        return list(FALLBACK_MODELS)
    parsed = parse_agy_models_text(proc.stdout)
    return parsed if parsed else list(FALLBACK_MODELS)


class AgyStatusCache:
    """Thread-safe non-blocking cache for ``agy usage`` buckets and ``agy models``.

    ``usage["credits"]`` holds the result of ``fetch_agy_credits`` next to the buckets.
    """

    def __init__(self, *, cooldown_s: float = 30.0) -> None:
        self.cooldown_s = max(5.0, float(cooldown_s))
        self._lock = threading.Lock()
        self.usage: dict[str, dict[str, Any]] = {}
        self.models: list[tuple[str, str]] = list(FALLBACK_MODELS)
        self._models_fetched = False
        self._last_usage_ts = 0.0
        self._fetching_usage = False
        self._fetching_models = False

    def snapshot(self) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str]]]:
        with self._lock:
            return (
                {k: dict(v) for k, v in self.usage.items()},
                list(self.models),
            )

    def refresh_async(self, *, force: bool = False, agy_bin: str = "agy") -> None:
        """Refresh quota buckets (and one-time model catalog) in background threads."""
        now = time.monotonic()
        start_usage = False
        start_models = False
        with self._lock:
            if not self._fetching_usage and (
                force or (now - self._last_usage_ts) >= self.cooldown_s
            ):
                self._fetching_usage = True
                start_usage = True
            if not self._fetching_models and not self._models_fetched:
                self._fetching_models = True
                start_models = True

        if start_usage:

            def _usage_worker() -> None:
                try:
                    data = fetch_agy_usage(agy_bin=agy_bin)
                    credit = fetch_agy_credits(agy_bin=agy_bin)
                    with self._lock:
                        usage = data or self.usage
                        credit = credit or self.usage.get("credits", {})
                        self.usage = {**usage, "credits": credit} if credit else usage
                        self._last_usage_ts = time.monotonic()
                finally:
                    with self._lock:
                        self._fetching_usage = False

            threading.Thread(target=_usage_worker, name="udom-agy-usage", daemon=True).start()

        if start_models:

            def _models_worker() -> None:
                try:
                    data = fetch_agy_models(agy_bin=agy_bin)
                    with self._lock:
                        if data:
                            self.models = data
                        self._models_fetched = True
                finally:
                    with self._lock:
                        self._fetching_models = False

            threading.Thread(target=_models_worker, name="udom-agy-models", daemon=True).start()
