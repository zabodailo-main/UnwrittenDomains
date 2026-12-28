"""Mocked unit tests for tools/install_local_ai.py and dev.py update/local-ai targets."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from udom.ai import ollama_backend as ob
from udom.ai.ollama_backend import is_localhost_url

_ROOT = Path(__file__).resolve().parents[2]


def _load_tool(name: str):
    path = _ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_tool_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_download_urls_and_localhost_detection() -> None:
    inst = _load_tool("install_local_ai")
    assert inst.ollama_download_url("Linux", "x86_64").endswith("ollama-linux-amd64.tar.zst")
    assert inst.ollama_download_url("Linux", "aarch64").endswith("ollama-linux-arm64.tar.zst")
    assert inst.ollama_download_url("Darwin", "arm64").endswith("ollama-darwin.tgz")

    assert is_localhost_url("http://localhost:11434") is True
    assert is_localhost_url("http://127.0.0.1:11434") is True
    assert is_localhost_url("http://[::1]:11434") is True
    assert is_localhost_url("http://mac.local:11434") is False
    assert is_localhost_url("http://192.168.1.50:11434") is False


def test_install_local_ai_skip_remote_and_existing(monkeypatch) -> None:
    inst = _load_tool("install_local_ai")
    monkeypatch.setenv("UDOM_SKIP_LOCAL_AI", "1")
    assert inst.install_local_ai("http://localhost:11434", "phi4-mini") == 0
    monkeypatch.delenv("UDOM_SKIP_LOCAL_AI", raising=False)

    # Remote host checks health only, never installs locally.
    monkeypatch.setattr(
        inst, "check_ollama_health", lambda host, timeout_s=2.0: (True, ["phi4-mini"], "")
    )
    monkeypatch.setattr(
        inst,
        "_install_ollama_binary",
        lambda: (_ for _ in ()).throw(AssertionError("should not install for remote host")),
    )
    assert inst.install_local_ai("http://192.168.1.10:11434", "phi4-mini") == 0

    # Local binary + model already present -> no download and no pull.
    monkeypatch.setattr(inst, "find_ollama_bin", lambda: "/home/deck/.local/bin/ollama")
    monkeypatch.setattr(
        inst,
        "ensure_local_ollama_running",
        lambda host, wait_s=5.0: (True, ["phi4-mini:latest"], ""),
    )
    pulled_cmds: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, check=False, env=None: pulled_cmds.append(list(cmd))
    )
    assert inst.install_local_ai("http://localhost:11434", "phi4-mini") == 0
    assert pulled_cmds == []


def test_install_local_ai_pull_and_best_effort_failure(monkeypatch) -> None:
    inst = _load_tool("install_local_ai")
    monkeypatch.delenv("UDOM_SKIP_LOCAL_AI", raising=False)
    monkeypatch.setattr(inst, "find_ollama_bin", lambda: "/home/deck/.local/bin/ollama")
    monkeypatch.setattr(
        inst, "ensure_local_ollama_running", lambda host, wait_s=5.0: (True, [], "")
    )
    pulled_cmds: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "run", lambda cmd, check=False, env=None: pulled_cmds.append(list(cmd))
    )
    assert inst.install_local_ai("http://localhost:11434", "phi4-mini") == 0
    assert pulled_cmds == [["/home/deck/.local/bin/ollama", "pull", "phi4-mini"]]

    # Download failure returns 0 when best_effort=True and 1 when strict.
    monkeypatch.setattr(inst, "find_ollama_bin", lambda: None)

    def _boom():
        raise RuntimeError("offline")

    monkeypatch.setattr(inst, "_install_ollama_binary", _boom)
    assert inst.install_local_ai("http://localhost:11434", "phi4-mini", best_effort=True) == 0
    assert inst.install_local_ai("http://localhost:11434", "phi4-mini", best_effort=False) == 1


def test_setup_waits_for_a_slow_first_server_start(monkeypatch) -> None:
    inst = _load_tool("install_local_ai")
    monkeypatch.delenv("UDOM_SKIP_LOCAL_AI", raising=False)
    now = [0.0]

    def _sleep(seconds: float) -> None:
        now[0] += seconds

    def _health(host, timeout_s=1.0):
        return (True, ["phi4-mini"], "") if now[0] > 9 else (False, [], "timed out")

    monkeypatch.setattr(ob, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=_sleep))
    monkeypatch.setattr(ob, "check_ollama_health", _health)
    monkeypatch.setattr(ob, "find_ollama_bin", lambda: "/bin/ollama")
    monkeypatch.setattr(ob, "_spawn_ollama_serve", lambda *_, **__: (True, ""))
    monkeypatch.setattr(inst, "find_ollama_bin", lambda: "/bin/ollama")
    assert inst.install_local_ai("http://localhost:11434", "phi4-mini") == 0
    assert now[0] < 10


def test_macos_and_linux_cross_platform_helpers(monkeypatch, tmp_path: Path) -> None:
    from types import SimpleNamespace

    import udom.ai.ollama_backend as ob

    inst = _load_tool("install_local_ai")

    # macOS discovery finds Homebrew / Ollama.app binary even when not on PATH.
    with monkeypatch.context() as mp:
        mp.setattr(ob.shutil, "which", lambda cmd: None)
        mp.setattr(ob.sys, "platform", "darwin")
        mp.setattr(
            ob.os.path,
            "isfile",
            lambda p: p == "/Applications/Ollama.app/Contents/Resources/ollama",
        )
        mp.setattr(
            ob.os,
            "access",
            lambda p, m: p == "/Applications/Ollama.app/Contents/Resources/ollama",
        )
        assert ob.find_ollama_bin() == "/Applications/Ollama.app/Contents/Resources/ollama"

    # Flat tarball extraction normalizes <root>/ollama -> <root>/bin/ollama.
    local_root = tmp_path / ".local"
    local_root.mkdir()
    flat = local_root / "ollama"
    flat.write_text("#!/bin/sh\n", encoding="utf-8")
    inst._normalize_extracted_ollama(local_root)
    assert not flat.exists()
    assert (local_root / "bin" / "ollama").is_file()

    # macOS LaunchAgent plist generation and Linux systemd --user generation.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    seen_cmds: list[list[str]] = []
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, check=False: (seen_cmds.append(list(cmd)), SimpleNamespace(returncode=0))[1],
    )

    monkeypatch.setattr(inst.platform, "system", lambda: "Darwin")
    inst._install_user_service("/opt/homebrew/bin/ollama")
    plist = tmp_path / "Library" / "LaunchAgents" / "com.udom.ollama.plist"
    assert plist.is_file()
    assert "com.udom.ollama" in plist.read_text(encoding="utf-8")
    assert any(cmd[0] == "launchctl" for cmd in seen_cmds)

    seen_cmds.clear()
    monkeypatch.setattr(inst.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        inst.shutil,
        "which",
        lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None,
    )
    inst._install_user_service(str(local_root / "bin" / "ollama"))
    unit = tmp_path / ".config" / "systemd" / "user" / "udom-ollama.service"
    assert unit.is_file()
    assert "ExecStart=" in unit.read_text(encoding="utf-8")
    assert any(cmd[0] == "systemctl" for cmd in seen_cmds)


def test_dev_py_exposes_update_and_local_ai_targets() -> None:
    dev = _load_tool("dev")
    for name in ("setup", "update", "local-ai", "bench-local"):
        assert name in dev.TARGETS
