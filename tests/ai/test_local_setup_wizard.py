"""Tests for runtime local LLM pre-flight check, agy consultation, and setup wizard."""

from __future__ import annotations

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
    monkeypatch.setattr(
        ls, "ensure_local_ollama_running", lambda h, wait_s=1.2: (True, ["phi4-mini:latest"], "")
    )
    ready = check_local_ai_requirements("http://localhost:11434", "phi4-mini")
    assert ready.needs_setup is False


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
