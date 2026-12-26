"""Unit tests for CliBackend (mocked subprocess, zero live agy) and CachedAIProvider."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from udom.ai.cache import CachedAIProvider
from udom.ai.cli_backend import DENY_SETTINGS, CliBackend, build_agy_cmd
from udom.ai.provider import AIProvider, AIRequest, AIResponse


def _req(**overrides: Any) -> AIRequest:
    base: dict[str, Any] = {
        "role": "genesis",
        "kind": "world_concept",
        "schema_id": "world_concept",
        "prompt": "Create a drowned world.",
        "max_latency_s": 30.0,
    }
    base.update(overrides)
    return AIRequest(**base)


def test_build_agy_cmd_is_locked_down(tmp_path: Path) -> None:
    sp = tmp_path / "s.json"
    sp.write_text("{}", encoding="utf-8")
    cmd = build_agy_cmd("hello", sp, "gemini-4-neon-high", 25.0)
    assert "--dangerously-skip-permissions" not in cmd
    assert "--disable-slash-commands" in cmd
    assert "--output-format" in cmd and "json" in cmd
    assert "--settings" in cmd
    settings_json = json.loads(cmd[cmd.index("--settings") + 1])
    assert settings_json == DENY_SETTINGS


def test_cli_backend_success_and_usage(tmp_path: Path) -> None:
    sp = tmp_path / "s.json"
    sp.write_text('{"type":"object"}', encoding="utf-8")
    seen_cwds: list[str] = []

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert "--dangerously-skip-permissions" not in cmd
        seen_cwds.append(kwargs["cwd"])
        assert list(Path(kwargs["cwd"]).iterdir()) == []  # empty scratch cwd
        env = {
            "status": "SUCCESS",
            "structured_output": {"name": "Sunken Veil"},
            "response": '{"name": "Sunken Veil"}',
            "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(env), stderr="")

    backend = CliBackend(
        schema_resolver=lambda _: sp,
        runner=fake_run,
        sleep_fn=lambda _: None,
    )
    assert isinstance(backend, AIProvider)
    resp = asyncio.run(backend.generate(_req()))
    assert resp.error is None
    assert resp.data == {"name": "Sunken Veil"}
    assert resp.usage == {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}
    assert len(seen_cwds) == 1


def test_cli_backend_rejects_denied_actions_and_retries_timeout(tmp_path: Path) -> None:
    sp = tmp_path / "s.json"
    sp.write_text("{}", encoding="utf-8")

    def denied_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        env = {
            "status": "SUCCESS",
            "response": "",
            "denied_actions": ["command"],
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(env), stderr="")

    b_denied = CliBackend(schema_resolver=lambda _: sp, runner=denied_run, sleep_fn=lambda _: None)
    r_denied = asyncio.run(b_denied.generate(_req()))
    assert r_denied.data is None
    assert r_denied.error is not None and "denied_actions" in r_denied.error

    calls = 0

    def flaky_timeout(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="DEADLINE_EXCEEDED")
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps({"status": "SUCCESS", "structured_output": {"ok": True}}),
            stderr="",
        )

    b_retry = CliBackend(
        schema_resolver=lambda _: sp, runner=flaky_timeout, max_retries=2, sleep_fn=lambda _: None
    )
    r_ok = asyncio.run(b_retry.generate(_req()))
    assert r_ok.data == {"ok": True}
    assert calls == 2


def test_cli_backend_switches_to_fallback_model(tmp_path: Path) -> None:
    sp = tmp_path / "s.json"
    sp.write_text("{}", encoding="utf-8")
    models_seen: list[str] = []

    def avail_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        mdl = cmd[cmd.index("--model") + 1]
        models_seen.append(mdl)
        if mdl == "gemini-4-neon-medium":
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout=json.dumps(
                    {
                        "status": "ERROR",
                        "error": "invalid model selection: model not available",
                    }
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps({"status": "SUCCESS", "structured_output": {"ok": True}}),
            stderr="",
        )

    backend = CliBackend(schema_resolver=lambda _: sp, runner=avail_run, sleep_fn=lambda _: None)
    resp = asyncio.run(backend.generate(_req()))
    assert resp.error is None
    assert resp.model == "gemini-4-carbon-medium"
    assert models_seen == ["gemini-4-neon-medium", "gemini-4-carbon-medium"]
    # Subsequent request for same role stays on fallback model.
    assert backend.resolve_model(_req()) == "gemini-4-carbon-medium"


def test_cached_ai_provider_hits_disk(tmp_path: Path) -> None:
    calls = 0

    class StubProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            nonlocal calls
            calls += 1
            return AIResponse(data={"v": calls}, raw='{"v": 1}', model="m", latency_s=0.1)

    cached = CachedAIProvider(StubProvider(), tmp_path / "ai_cache", default_model="m")
    r1 = asyncio.run(cached.generate(_req()))
    r2 = asyncio.run(cached.generate(_req()))
    assert r1.data == {"v": 1}
    assert r2.data == {"v": 1}
    assert calls == 1


def test_cli_backend_cancel_kills_running_subprocess(tmp_path: Path) -> None:
    sp = tmp_path / "s.json"
    sp.write_text('{"type":"object"}', encoding="utf-8")
    # Small shim script that ignores CLI flags and sleeps for 30 s.
    sleeper = tmp_path / "fake_agy.py"
    sleeper.write_text(
        f"#!{sys.executable}\nimport time\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    sleeper.chmod(0o755)

    backend = CliBackend(
        agy_bin=str(sleeper),
        schema_resolver=lambda _: sp,
        max_retries=2,
        backoff_s=0.1,
    )

    timer = threading.Timer(0.15, backend.cancel)
    timer.start()
    t0 = time.monotonic()
    try:
        resp = asyncio.run(backend.generate(_req(max_latency_s=30.0)))
    finally:
        timer.cancel()
    elapsed = time.monotonic() - t0
    assert resp.error == "cancelled"
    assert elapsed < 2.0
