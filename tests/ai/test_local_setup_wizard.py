"""Tests for runtime local LLM pre-flight check, agy consultation, and setup wizard."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from udom.ai.local_setup import (
    HostSpecs,
    LocalRequirementReport,
    check_local_ai_requirements,
    consult_agy_for_setup_plan,
    probe_host_specs,
)
from udom.ai.provider import AIRequest, AIResponse
from udom.config import load_settings
from udom.ui.screen import BufferScreen
from udom.ui.views.local_setup import run_local_setup_wizard


class _StubAgy:
    def __init__(self, resp: AIResponse) -> None:
        self._resp = resp
        self.calls: list[AIRequest] = []

    async def generate(self, req: AIRequest) -> AIResponse:
        self.calls.append(req)
        return self._resp


def _sample_report(
    missing: tuple[str, ...] = ("ollama_binary", "model:phi4-mini"),
) -> LocalRequirementReport:
    return LocalRequirementReport(
        host="http://localhost:11434",
        model="phi4-mini",
        ollama_bin=None,
        daemon_online=False,
        pulled_models=(),
        missing=missing,
        specs=HostSpecs(
            os_name="Linux",
            arch="x86_64",
            cpu_cores=8,
            total_ram_gb=14.0,
            avail_ram_gb=10.0,
            free_disk_gb=230.0,
            is_steamos=True,
            brew_available=False,
        ),
    )


def test_probe_host_specs_and_requirement_checks(monkeypatch) -> None:
    import udom.ai.local_setup as ls

    specs = probe_host_specs()
    assert specs.cpu_cores >= 1
    assert specs.free_disk_gb >= 0.0

    # Remote host skips local install requirements.
    monkeypatch.setattr(ls, "find_ollama_bin", lambda: None)
    monkeypatch.setattr(
        ls, "check_ollama_health", lambda h, timeout_s=0.8: (True, ["phi4-mini"], "")
    )
    remote = check_local_ai_requirements("http://mac.local:11434", "phi4-mini")
    assert remote.needs_setup is False

    # Missing binary + model on localhost.
    monkeypatch.setattr(ls, "check_ollama_health", lambda h, timeout_s=0.6: (False, [], "offline"))
    miss_all = check_local_ai_requirements("http://localhost:11434", "phi4-mini")
    assert miss_all.needs_setup is True
    assert "ollama_binary" in miss_all.missing
    assert "model:phi4-mini" in miss_all.missing

    # Binary present, daemon online, model pulled -> ready.
    monkeypatch.setattr(ls, "find_ollama_bin", lambda: "/home/deck/.local/bin/ollama")
    monkeypatch.setattr(ls, "inspect_local_ollama_igpu", lambda log_path=None: (False, ""))
    monkeypatch.setattr(
        ls, "ensure_local_ollama_running", lambda h, wait_s=1.2: (True, ["phi4-mini:latest"], "")
    )
    ready = check_local_ai_requirements("http://localhost:11434", "phi4-mini")
    assert ready.needs_setup is False

    # Daemon online but Vulkan iGPU dropped -> flags ollama_igpu_disabled.
    monkeypatch.setattr(
        ls,
        "inspect_local_ollama_igpu",
        lambda log_path=None: (True, "dropped integrated GPU"),
    )
    igpu_miss = check_local_ai_requirements("http://localhost:11434", "phi4-mini")
    assert igpu_miss.needs_setup is True
    assert "ollama_igpu_disabled" in igpu_miss.missing


def test_consult_agy_uses_structured_plan_and_falls_back() -> None:
    report = _sample_report()
    agy = _StubAgy(
        AIResponse(
            data={
                "summary": "Ollama and phi4-mini are missing; approval required.",
                "steps": [
                    "Extract Ollama into ~/.local/bin/ollama",
                    "Pull phi4-mini via ollama pull phi4-mini",
                ],
                "disk_impact": "~4.0 GB of 230.0 GB free.",
                "ram_impact": "~4.5 GB of 10.0 GB available.",
                "cpu_impact": "Short bursts on 8 cores.",
                "recommendation": "Proceed.",
            },
            raw="{}",
            model="gemini-4-hydrogen-low",
            latency_s=0.1,
        )
    )
    plan = consult_agy_for_setup_plan(report, agy)
    assert plan.consulted_agy is True
    assert len(plan.steps) == 2
    assert "230.0 GB" in plan.disk_impact
    assert agy.calls and agy.calls[0].schema_id == "local_ai_plan"

    bad = _StubAgy(AIResponse(data=None, raw="", model="m", latency_s=0.1, error="offline"))
    fb = consult_agy_for_setup_plan(report, bad)
    assert fb.consulted_agy is False
    assert fb.disk_impact and fb.ram_impact and fb.cpu_impact

    big = replace(report, model="gemma4:12b", missing=("model:gemma4:12b",))
    fb = consult_agy_for_setup_plan(big, bad)
    assert "7.7 GB needed" in fb.disk_impact and "10-12 GB" in fb.ram_impact


def test_wizard_ready_skip_disable_and_proceed(monkeypatch, tmp_path: Path) -> None:
    import udom.ui.views.local_setup as ui_ls

    cfg_path = tmp_path / "settings.json"
    settings = load_settings(cfg_path)

    # Already ready -> no prompt, returns ready.
    monkeypatch.setattr(ui_ls, "check_local_ai_requirements", lambda h, m: _sample_report(()))
    scr_ok = BufferScreen(80, 25, keys=[])
    assert run_local_setup_wizard(scr_ok, settings, settings_path=cfg_path) == ("ready", "")

    # Skip ('s') does not call installer.
    monkeypatch.setattr(ui_ls, "check_local_ai_requirements", lambda h, m: _sample_report())
    monkeypatch.setattr(
        ui_ls,
        "run_local_ai_setup",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not install")),
    )
    scr_skip = BufferScreen(80, 25, keys=["s"])
    assert run_local_setup_wizard(scr_skip, settings, settings_path=cfg_path) == ("skipped", "")

    # Disable ('d') persists local_ai.enabled = False.
    scr_dis = BufferScreen(80, 25, keys=["d"])
    assert run_local_setup_wizard(scr_dis, settings, settings_path=cfg_path) == ("disabled", "")
    assert settings["local_ai"]["enabled"] is False
    assert load_settings(cfg_path)["local_ai"]["enabled"] is False

    # Proceed ('y') runs installer and reports ready.
    settings["local_ai"]["enabled"] = True
    called: list[str] = []

    def _fake_install(report, *, on_progress=None, cancel_event=None):
        called.append(report.model)
        if on_progress:
            on_progress("Downloading Ollama...")
        return True, "Local Ollama and 'phi4-mini' are ready."

    monkeypatch.setattr(ui_ls, "run_local_ai_setup", _fake_install)
    scr_go = BufferScreen(80, 25, keys=["y"])
    status, msg = run_local_setup_wizard(scr_go, settings, settings_path=cfg_path)
    assert status == "ready" and "ready" in msg
    assert called == ["phi4-mini"]


def test_format_progress_helpers() -> None:
    from udom.ai.local_setup import format_bytes, format_eta, format_speed

    assert format_bytes(0) == "0 B"
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2 KB"
    assert format_bytes(5 * 1024 * 1024) == "5.0 MB"
    assert format_bytes(int(2.5 * 1024**3)) == "2.50 GB"

    assert format_speed(0) == ""
    assert format_speed(500) == "500 B/s"
    assert format_speed(1024 * 100) == "100 KB/s"
    assert format_speed(11 * 1024 * 1024) == "11.0 MB/s"

    assert format_eta(None) == ""
    assert format_eta(-5) == ""
    assert format_eta(42) == "42s"
    assert format_eta(110) == "1m 50s"
    assert format_eta(3720) == "1h 2m"


def test_pull_model_via_api_streams_progress_without_flooding(monkeypatch) -> None:
    import json
    import threading

    import udom.ai.local_setup as ls

    rows = [
        {"status": "pulling manifest"},
        {
            "status": "pulling 3c168af1dea0",
            "digest": "sha256:3c168af1dea0",
            "total": 1000,
            "completed": 100,
        },
        {
            "status": "pulling 3c168af1dea0",
            "digest": "sha256:3c168af1dea0",
            "total": 1000,
            "completed": 400,
        },
        {
            "status": "pulling 3c168af1dea0",
            "digest": "sha256:3c168af1dea0",
            "total": 1000,
            "completed": 700,
        },
        {
            "status": "pulling 3c168af1dea0",
            "digest": "sha256:3c168af1dea0",
            "total": 1000,
            "completed": 1000,
        },
        {"status": "verifying sha256 digest"},
        {"status": "writing manifest"},
        {"status": "success"},
    ]

    class _FakeResp:
        def __init__(self, items):
            self._lines = [(json.dumps(x) + "\n").encode("utf-8") for x in items]

        def __iter__(self):
            return iter(self._lines)

        def close(self):
            pass

    monkeypatch.setattr(ls.urllib.request, "urlopen", lambda req, timeout=60.0: _FakeResp(rows))

    updates = []
    milestones: list[str] = []
    ok, _msg = ls._pull_model_via_api(
        "http://localhost:11434",
        "phi4-mini",
        on_update=updates.append,
        on_milestone=milestones.append,
        stage_index=4,
        stage_total=4,
    )
    assert ok is True
    assert milestones == [
        "Pulling manifest",
        "Verifying sha256 digest",
        "Writing manifest",
    ]
    assert len(milestones) <= 5
    byte_updates = [u for u in updates if u.total == 1000]
    assert byte_updates and byte_updates[-1].completed == 1000

    # Cancellation stops cleanly.
    cancel = threading.Event()
    cancel.set()
    ok_c, msg_c = ls._pull_model_via_api(
        "http://localhost:11434",
        "phi4-mini",
        cancel_event=cancel,
    )
    assert ok_c is False and "Cancel" in msg_c


def test_download_file_streams_progress_and_cancels(monkeypatch, tmp_path: Path) -> None:
    import threading

    import pytest

    import udom.ai.local_setup as ls

    chunks = [b"a" * 1024, b"b" * 1024, b"c" * 512]

    class _FakeDlResp:
        def __init__(self, data_chunks):
            self._chunks = list(data_chunks)
            self.headers = {"Content-Length": str(sum(len(c) for c in data_chunks))}

        def read(self, _n: int) -> bytes:
            return self._chunks.pop(0) if self._chunks else b""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        ls.urllib.request, "urlopen", lambda req, timeout=60.0: _FakeDlResp(chunks)
    )
    seen: list[tuple[int, int, float]] = []
    dest = tmp_path / "ollama.tar.zst"
    total_b = ls._download_file(
        "https://example.invalid/ollama.tar.zst",
        dest,
        on_chunk=lambda d, t, s: seen.append((d, t, s)),
    )
    assert total_b == 2560
    assert dest.stat().st_size == 2560
    assert seen and seen[-1][0] == 2560 and seen[-1][1] == 2560

    cancel = threading.Event()
    cancel.set()
    dest2 = tmp_path / "cancelled.tar.zst"
    with pytest.raises(ls._SetupCancelled):
        ls._download_file(
            "https://example.invalid/ollama.tar.zst",
            dest2,
            cancel_event=cancel,
        )
    assert not dest2.exists()


def test_inspect_igpu_and_verify_local_inference(monkeypatch, tmp_path: Path) -> None:
    import json

    import udom.ai.local_setup as ls
    import udom.ai.ollama_backend as ob

    monkeypatch.setattr(ob.sys, "platform", "linux")
    monkeypatch.delenv("OLLAMA_IGPU_ENABLE", raising=False)
    monkeypatch.setattr(ob, "find_local_ollama_serve_pids", lambda: [])

    log_file = tmp_path / "udom-ollama.log"
    log_file.write_text(
        'time=1 msg="server config" env="..."\n'
        'time=2 msg="dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1"\n',
        encoding="utf-8",
    )
    needs, reason = ob.inspect_local_ollama_igpu(log_path=log_file)
    assert needs is True and "gpu" in reason.lower()

    # Subsequent clean server config without dropping GPU -> ok.
    log_file.write_text(
        log_file.read_text(encoding="utf-8")
        + 'time=3 msg="server config" env="OLLAMA_IGPU_ENABLE=1"\n',
        encoding="utf-8",
    )
    needs2, _ = ob.inspect_local_ollama_igpu(log_path=log_file)
    assert needs2 is False

    # Smoke test success with /api/chat + /api/ps VRAM ratio.
    class _FakeResp:
        def __init__(self, obj):
            self._b = json.dumps(obj).encode("utf-8")

        def read(self):
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=25.0):
        if req.full_url.endswith("/api/chat"):
            # A thinking model such as Qwen answers nothing unless thinking is off.
            thinks = json.loads(req.data).get("think", True)
            return _FakeResp(
                {
                    "message": {"content": "" if thinks else '{"ok": true}'},
                    "eval_count": 20,
                    "eval_duration": 500_000_000,
                }
            )
        return _FakeResp(
            {"models": [{"name": "phi4-mini:latest", "size": 2000, "size_vram": 2000}]}
        )

    monkeypatch.setattr(ls.urllib.request, "urlopen", _fake_urlopen)
    smoke = ls.verify_local_inference("http://localhost:11434", "phi4-mini")
    assert smoke.ok is True
    assert smoke.tokens_per_s == 40.0
    assert smoke.accelerator == "GPU (100% VRAM)"

    # Smoke test failure captures log tail.
    def _boom_urlopen(req, timeout=25.0):
        raise TimeoutError("timed out")

    monkeypatch.setattr(ls.urllib.request, "urlopen", _boom_urlopen)
    monkeypatch.setattr(ls, "read_ollama_log_tail", lambda max_lines=40: "truncating input prompt")
    bad = ls.verify_local_inference("http://localhost:11434", "phi4-mini")
    assert bad.ok is False and "timed out" in bad.error
    assert "truncating" in bad.log_tail


def test_troubleshoot_agy_fallback_proposal_and_wizard_self_heal(
    monkeypatch, tmp_path: Path
) -> None:
    import udom.ai.local_setup as ls
    import udom.ui.views.local_setup as ui_ls

    report = _sample_report(())
    agy = _StubAgy(
        AIResponse(
            data={
                "diagnosis": "Daemon dropped Vulkan GPU and prompt was oversized.",
                "likely_cause_type": "daemon_config",
                "safe_fix_action": "restart_ollama_igpu",
                "fix_explanation": "Restart Ollama with OLLAMA_IGPU_ENABLE=1.",
                "steps_documented": [
                    "Checked /tmp/udom-ollama.log",
                    "Saw dropping integrated GPU",
                ],
                "code_change_proposal": {
                    "has_flaw": True,
                    "title": "Compact local prompt",
                    "files": ["src/udom/gm/chat.py"],
                    "explanation": "Prompt exceeded 8k ctx.",
                    "proposed_diff_notes": "Strip visible_tiles for local models.",
                },
            },
            raw="{}",
            model="gemini-4-hydrogen-low",
            latency_s=0.1,
        )
    )
    diag = ls.consult_agy_for_troubleshoot(
        report, "smoke_test", "timed out", log_tail="dropping integrated GPU", agy_backend=agy
    )
    assert diag.consulted_agy is True
    assert diag.safe_fix_action == "restart_ollama_igpu"
    assert diag.code_change_proposal.has_flaw is True

    prop_path = ls.save_code_change_proposal(
        diag.code_change_proposal, diag, report, base_dir=tmp_path / "proposals"
    )
    assert prop_path.is_file()
    prop_text = prop_path.read_text(encoding="utf-8")
    assert "Compact local prompt" in prop_text and "src/udom/gm/chat.py" in prop_text

    # Fallback recognizes truncation flaw and missing GPU flag.
    fb_gpu = ls.build_fallback_troubleshoot(
        report, "smoke_test", "timed out", log_tail="dropping integrated GPU"
    )
    assert fb_gpu.safe_fix_action == "restart_ollama_igpu"
    fb_trunc = ls.build_fallback_troubleshoot(
        report, "smoke_test", "timed out", log_tail="truncating input prompt limit=4098"
    )
    assert fb_trunc.code_change_proposal.has_flaw is True

    # Wizard: smoke fails -> troubleshoot proposes restart_ollama_igpu -> [y] applies -> ok!
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    online_report = LocalRequirementReport(
        host="http://localhost:11434",
        model="phi4-mini",
        ollama_bin="/home/deck/.local/bin/ollama",
        daemon_online=True,
        pulled_models=("phi4-mini:latest",),
        missing=(),
        specs=report.specs,
    )
    monkeypatch.setattr(ui_ls, "check_local_ai_requirements", lambda h, m: online_report)
    monkeypatch.setattr(ui_ls, "is_local_ai_verified", lambda r: False)
    smoke_seq = [
        ls.SmokeTestResult(ok=False, error="timed out", log_tail="dropping integrated GPU"),
        ls.SmokeTestResult(
            ok=True, latency_s=0.4, tokens_per_s=42.0, accelerator="GPU (100% VRAM)"
        ),
    ]
    monkeypatch.setattr(ui_ls, "verify_local_inference", lambda h, m: smoke_seq.pop(0))
    fixed_actions: list[str] = []

    def _fake_fix(action, rep, settings, **kwargs):
        fixed_actions.append(action)
        return True, "Restarted Ollama with Vulkan iGPU enabled."

    monkeypatch.setattr(ui_ls, "apply_safe_fix_action", _fake_fix)
    cfg_path = tmp_path / "settings.json"
    settings = load_settings(cfg_path)
    scr = BufferScreen(106, 30, keys=["y"])
    status, msg = run_local_setup_wizard(scr, settings, agy_backend=agy, settings_path=cfg_path)
    assert status == "ready"
    assert "42.0 tok/s" in msg
    assert fixed_actions == ["restart_ollama_igpu"]
    assert list((tmp_path / "data" / "udom" / "proposals").glob("local_ai_proposal_*.md"))


def test_homebrew_install_keeps_the_python_running_the_game(monkeypatch) -> None:
    import udom.ai.local_setup as ls

    seen: list[dict[str, str]] = []

    def _fake_run(cmd, *, env, **kwargs):
        assert cmd == ["/opt/homebrew/bin/brew", "install", "ollama"]
        seen.append(env)
        return 1

    monkeypatch.setattr(ls.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(ls, "find_ollama_bin", lambda: None)
    monkeypatch.setattr(ls, "find_brew", lambda: "/opt/homebrew/bin/brew")
    monkeypatch.setattr(ls, "_run_streamed", _fake_run)
    ok, _ = ls.run_local_ai_setup(_sample_report())
    assert ok is False
    assert seen[0]["HOMEBREW_NO_INSTALL_CLEANUP"] == "1"


def test_failed_setup_is_diagnosed_from_a_fresh_check(monkeypatch, tmp_path: Path) -> None:
    import udom.ui.views.local_setup as ui_ls

    after = replace(_sample_report(("model:phi4-mini",)), ollama_bin="/bin/ollama")
    checks = [_sample_report(), after]
    diagnosed: list[LocalRequirementReport] = []

    def _fake_loop(screen, settings, report, phase, error, **kwargs):
        diagnosed.append(report)
        return "failed", error

    monkeypatch.setattr(ui_ls, "check_local_ai_requirements", lambda h, m: checks.pop(0))
    monkeypatch.setattr(ui_ls, "_install_with_ui", lambda s, r: (False, "did not start"))
    monkeypatch.setattr(ui_ls, "_troubleshoot_loop", _fake_loop)
    agy = _StubAgy(AIResponse(data=None, raw="", model="m", latency_s=0.1, error="offline"))
    cfg = tmp_path / "settings.json"
    run_local_setup_wizard(
        BufferScreen(106, 30, keys=["y"]), load_settings(cfg), agy_backend=agy, settings_path=cfg
    )
    assert diagnosed == [after]
