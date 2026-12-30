"""Runtime local LLM requirement checks, ``agy`` setup consultation, and installation."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from udom.ai.ollama_backend import (
    DEFAULT_LOCAL_CTX,
    SETUP_START_WAIT_S,
    _ollama_env,
    check_ollama_health,
    ensure_local_ollama_running,
    find_local_ollama_serve_pids,
    find_ollama_bin,
    inspect_local_ollama_igpu,
    is_localhost_url,
    ollama_log_path,
    restart_local_ollama,
)
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.config import save_settings
from udom.gm.adjudicator import _call_provider

_RELEASES_BASE = "https://github.com/ollama/ollama/releases/latest/download"
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CLI_PCT_RE = re.compile(r"(\d{1,3})%")
_PROGRESS_INTERVAL_S = 0.15
_DOWNLOAD_CHUNK_BYTES = 256 * 1024


class _SetupCancelled(Exception):
    """Internal signal raised when the user cancels local LLM setup."""


@dataclass(frozen=True)
class SetupProgress:
    """Structured snapshot for the single in-place setup progress bar."""

    stage: str = ""
    stage_index: int = 0
    stage_total: int = 0
    label: str = ""
    detail: str = ""
    completed: int = 0
    total: int = 0
    speed_bps: float = 0.0
    eta_s: float | None = None


def format_bytes(num_bytes: int) -> str:
    """Format a byte count concisely using binary/decimal friendly units."""
    val = float(max(0, num_bytes))
    if val >= 1024**3:
        return f"{val / (1024**3):.2f} GB"
    if val >= 1024**2:
        return f"{val / (1024**2):.1f} MB"
    if val >= 1024:
        return f"{val / 1024:.0f} KB"
    return f"{int(val)} B"


def format_speed(bps: float) -> str:
    """Format bytes/sec transfer speed, or ``""`` when unknown."""
    if bps <= 0:
        return ""
    if bps >= 1024**3:
        return f"{bps / (1024**3):.2f} GB/s"
    if bps >= 1024**2:
        return f"{bps / (1024**2):.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{int(bps)} B/s"


def format_eta(seconds: float | None) -> str:
    """Format remaining seconds concisely, or ``""`` when unknown."""
    if seconds is None or seconds < 0:
        return ""
    secs = int(round(seconds))
    if secs >= 3600:
        h, rem = divmod(secs, 3600)
        m = rem // 60
        return f"{h}h {m}m"
    if secs >= 60:
        m, s = divmod(secs, 60)
        return f"{m}m {s:02d}s"
    return f"{secs}s"


class _SpeedTracker:
    """Rolling transfer-rate estimator over a short monotonic window."""

    def __init__(self, window_s: float = 3.0) -> None:
        self._window_s = window_s
        self._samples: deque[tuple[float, int]] = deque()

    def reset(self) -> None:
        self._samples.clear()

    def update(self, now: float, total_bytes: int) -> float:
        if self._samples and total_bytes < self._samples[-1][1]:
            self._samples.clear()
        self._samples.append((now, total_bytes))
        cutoff = now - self._window_s
        while len(self._samples) > 2 and self._samples[0][0] < cutoff:
            self._samples.popleft()
        if len(self._samples) < 2:
            return 0.0
        dt = self._samples[-1][0] - self._samples[0][0]
        db = self._samples[-1][1] - self._samples[0][1]
        return (db / dt) if (dt > 0.05 and db >= 0) else 0.0


@dataclass(frozen=True)
class HostSpecs:
    """Measured local machine specs used to estimate local LLM impact."""

    os_name: str
    arch: str
    cpu_cores: int
    total_ram_gb: float
    avail_ram_gb: float
    free_disk_gb: float
    is_steamos: bool
    brew_available: bool


@dataclass(frozen=True)
class LocalRequirementReport:
    """Result of checking local Ollama binary, daemon, and model availability."""

    host: str
    model: str
    ollama_bin: str | None
    daemon_online: bool
    pulled_models: tuple[str, ...]
    missing: tuple[str, ...]
    specs: HostSpecs

    @property
    def needs_setup(self) -> bool:
        return bool(self.missing)


@dataclass(frozen=True)
class LocalSetupPlan:
    """Structured pre-flight plan shown to the player before downloading anything."""

    summary: str
    steps: tuple[str, ...]
    disk_impact: str
    ram_impact: str
    cpu_impact: str
    recommendation: str
    consulted_agy: bool = False


@dataclass(frozen=True)
class SmokeTestResult:
    """Result of sending a tiny live JSON probe to local Ollama."""

    ok: bool
    latency_s: float = 0.0
    tokens_per_s: float = 0.0
    accelerator: str = ""
    error: str = ""
    log_tail: str = ""


@dataclass(frozen=True)
class CodeChangeProposal:
    """Structured proposal written to disk and shown when a code logic flaw is found."""

    has_flaw: bool = False
    title: str = ""
    files: tuple[str, ...] = ()
    explanation: str = ""
    proposed_diff_notes: str = ""


@dataclass(frozen=True)
class LocalTroubleshootReport:
    """Structured diagnosis returned by ``agy`` (or local fallback) after a failure."""

    phase: str
    error: str
    diagnosis: str
    likely_cause_type: str
    safe_fix_action: str
    fix_explanation: str
    steps_documented: tuple[str, ...]
    code_change_proposal: CodeChangeProposal
    consulted_agy: bool = False


SAFE_FIX_ACTIONS: frozenset[str] = frozenset(
    {
        "none",
        "restart_ollama_igpu",
        "restart_ollama_cpu",
        "pull_model",
        "reinstall_ollama",
        "disable_local_ai",
    }
)
CAUSE_TYPES: frozenset[str] = frozenset(
    {
        "environment",
        "daemon_config",
        "model_missing",
        "resource_limit",
        "code_flaw",
        "unknown",
    }
)


def find_brew() -> str | None:
    """Return Homebrew path on macOS/Linux when available."""
    for cand in (shutil.which("brew"), "/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def brew_env() -> dict[str, str]:
    """Environment for ``brew install`` that keeps old package versions.

    Installing Ollama can upgrade Python too. Homebrew then deletes the old version, which may
    be the one running the game.
    """
    return {**_ollama_env(), "HOMEBREW_NO_INSTALL_CLEANUP": "1"}


def ollama_download_url(system: str | None = None, machine: str | None = None) -> str:
    """Return the official Ollama archive URL for ``system`` / ``machine``."""
    sys_name = (system or platform.system()).lower()
    arch = (machine or platform.machine()).lower()
    if sys_name == "darwin":
        return f"{_RELEASES_BASE}/ollama-darwin.tgz"
    if sys_name == "linux":
        if arch in ("x86_64", "amd64"):
            return f"{_RELEASES_BASE}/ollama-linux-amd64.tar.zst"
        if arch in ("aarch64", "arm64"):
            return f"{_RELEASES_BASE}/ollama-linux-arm64.tar.zst"
    raise RuntimeError(f"Unsupported platform for automatic Ollama install: {sys_name}/{arch}")


def model_present(pulled: Sequence[str], target: str) -> bool:
    """Return ``True`` when ``target`` matches a pulled Ollama model tag."""
    low = target.lower()
    return any(
        m.lower() == low or m.lower() == f"{low}:latest" or m.lower().split(":", 1)[0] == low
        for m in pulled
    )


def _read_memory_gb() -> tuple[float, float]:
    sys_name = platform.system().lower()
    if sys_name == "linux":
        try:
            total_kb = 0
            avail_kb = 0
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        total_kb = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        avail_kb = int(line.split()[1])
            if total_kb > 0:
                total = round(total_kb / (1024 * 1024), 1)
                avail = round((avail_kb or total_kb) / (1024 * 1024), 1)
                return total, avail
        except (OSError, ValueError, IndexError):
            pass
    if sys_name == "darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "hw.memsize"], stderr=subprocess.DEVNULL, timeout=1.5
            )
            total = round(int(out.decode("utf-8").strip()) / (1024**3), 1)
            return total, round(total * 0.6, 1)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            total = round((pages * page_size) / (1024**3), 1)
            return total, round(total * 0.6, 1)
    except (AttributeError, ValueError, OSError):
        pass
    return 0.0, 0.0


def _detect_steamos() -> bool:
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8", errors="replace").lower()
        return "steamos" in text
    except OSError:
        return False


def probe_host_specs() -> HostSpecs:
    """Safely measure OS, CPU cores, RAM, and free disk space under ``~``."""
    os_name = platform.system() or "Unknown"
    arch = platform.machine() or "unknown"
    cpu_cores = max(1, os.cpu_count() or 1)
    total_ram, avail_ram = _read_memory_gb()
    free_disk = 0.0
    try:
        free_disk = round(shutil.disk_usage(Path.home()).free / (1024**3), 1)
    except OSError:
        pass
    return HostSpecs(
        os_name=os_name,
        arch=arch,
        cpu_cores=cpu_cores,
        total_ram_gb=total_ram,
        avail_ram_gb=avail_ram,
        free_disk_gb=free_disk,
        is_steamos=_detect_steamos(),
        brew_available=find_brew() is not None,
    )


def _install_method_label(specs: HostSpecs) -> str:
    if specs.os_name.lower() == "darwin":
        return (
            "Homebrew (brew install ollama)"
            if specs.brew_available
            else "rootless tarball (~/.local)"
        )
    if specs.is_steamos:
        return "rootless tarball into ~/.local (no sudo, safe on SteamOS read-only root)"
    return "rootless tarball into ~/.local (no sudo)"


def _model_size_gb(model: str) -> float:
    low = model.lower()
    if "phi4-mini" in low:
        return 2.5
    if "qwen3.5:4b" in low or "qwen3:4b" in low:
        return 4.0
    if "gemma4:12b" in low:
        return 7.7
    return 3.0


def check_local_ai_requirements(host: str, model: str) -> LocalRequirementReport:
    """Check whether local Ollama binary, daemon, and ``model`` are ready."""
    specs = probe_host_specs()
    ollama_bin = find_ollama_bin()
    if not is_localhost_url(host):
        ok, pulled, _ = check_ollama_health(host, timeout_s=0.8)
        return LocalRequirementReport(
            host=host,
            model=model,
            ollama_bin=ollama_bin,
            daemon_online=ok,
            pulled_models=tuple(pulled),
            missing=(),
            specs=specs,
        )

    if ollama_bin:
        ok, pulled, _ = ensure_local_ollama_running(host, wait_s=1.2)
    else:
        ok, pulled, _ = check_ollama_health(host, timeout_s=0.6)

    missing: list[str] = []
    if not ollama_bin and not ok:
        missing.append("ollama_binary")
    elif ollama_bin and not ok:
        missing.append("ollama_daemon")
    if ok and ollama_bin:
        needs_igpu_restart, _reason = inspect_local_ollama_igpu()
        if needs_igpu_restart:
            missing.append("ollama_igpu_disabled")
    if not model_present(pulled, model):
        missing.append(f"model:{model}")

    return LocalRequirementReport(
        host=host,
        model=model,
        ollama_bin=ollama_bin,
        daemon_online=ok,
        pulled_models=tuple(pulled),
        missing=tuple(missing),
        specs=specs,
    )


def build_fallback_setup_plan(report: LocalRequirementReport) -> LocalSetupPlan:
    """Build a deterministic pre-flight plan using measured host specs."""
    specs = report.specs
    steps: list[str] = []
    disk_gb = 0.0
    if "ollama_binary" in report.missing:
        if specs.os_name.lower() == "darwin" and specs.brew_available:
            steps.append("Install Ollama using Homebrew (brew install ollama).")
        else:
            steps.append(
                "Download official Ollama archive and extract rootlessly into ~/.local "
                "(no sudo required)."
            )
        disk_gb += 1.5
    if "ollama_binary" in report.missing or "ollama_daemon" in report.missing:
        steps.append(f"Start the local Ollama server in the background on {report.host}.")
    if "ollama_igpu_disabled" in report.missing:
        steps.append(
            "Restart local Ollama server with OLLAMA_IGPU_ENABLE=1 to enable Vulkan iGPU "
            "acceleration (0 GB extra disk)."
        )
    if f"model:{report.model}" in report.missing:
        m_gb = _model_size_gb(report.model)
        disk_gb += m_gb
        steps.append(f"Pull local model '{report.model}' via `ollama pull {report.model}`.")
    if not steps:
        steps.append("Verify local Ollama health and model readiness.")

    disk_est = f"~{disk_gb:.1f} GB needed (download + install); {specs.free_disk_gb:.1f} GB free."
    need = "~10-12 GB" if _model_size_gb(report.model) > 5 else "~3.5-5.0 GB"
    ram_txt = (
        f"{need} while loaded (num_ctx=8192); "
        f"{specs.avail_ram_gb:.1f}/{specs.total_ram_gb:.1f} GB available. "
        "Auto-unloads after 5m idle."
        if specs.total_ram_gb > 0
        else f"{need} while loaded (num_ctx=8192). Auto-unloads after 5m idle."
    )
    accel = "Apple Silicon Metal/GPU" if specs.os_name.lower() == "darwin" else "Vulkan iGPU/CPU"
    cpu_txt = (
        f"Uses {specs.cpu_cores} cores via {accel} during short bursts "
        "(enabling Vulkan iGPU keeps CPU load low on Steam Deck/Linux APUs)."
    )
    enough_disk = specs.free_disk_gb <= 0 or specs.free_disk_gb >= max(5.0, disk_gb + 2.0)
    enough_ram = specs.avail_ram_gb <= 0 or specs.avail_ram_gb >= 5.0
    if enough_disk and enough_ram:
        rec = "Proceed: your machine has comfortable disk and RAM headroom."
    elif not enough_disk:
        rec = "Skip for now: free up at least 5-7 GB of disk space before installing."
    else:
        rec = "Caution: available RAM is tight; close heavy apps or skip and stay on agy."
    return LocalSetupPlan(
        summary=(
            f"Missing {', '.join(report.missing)} for local GM model '{report.model}'. "
            "No files will be downloaded until you proceed."
        ),
        steps=tuple(steps),
        disk_impact=disk_est,
        ram_impact=ram_txt,
        cpu_impact=cpu_txt,
        recommendation=rec,
        consulted_agy=False,
    )


def consult_agy_for_setup_plan(
    report: LocalRequirementReport,
    agy_backend: AIProvider | None = None,
) -> LocalSetupPlan:
    """Ask ``agy`` to review host specs and explain the local LLM setup plan and impact."""
    if agy_backend is None:
        return build_fallback_setup_plan(report)
    prompt = render_prompt(
        "local_ai_plan",
        host=report.host,
        model=report.model,
        install_method=_install_method_label(report.specs),
        missing_json=json.dumps(list(report.missing)),
        host_specs_json=json.dumps(asdict(report.specs), sort_keys=True),
    )
    req = AIRequest(
        role="summarize",
        kind="local_ai_plan",
        schema_id="local_ai_plan",
        prompt=prompt,
        model="gemini-4-hydrogen-low",
        max_latency_s=15.0,
    )
    try:
        resp = _call_provider(agy_backend, req)
    except Exception:
        return build_fallback_setup_plan(report)
    data = resp.data if (resp.error is None and isinstance(resp.data, dict)) else None
    if data is None:
        return build_fallback_setup_plan(report)
    raw_steps = data.get("steps")
    steps = (
        tuple(str(s).strip() for s in raw_steps if str(s).strip())
        if isinstance(raw_steps, list)
        else ()
    )
    summary = str(data.get("summary") or "").strip()
    disk_impact = str(data.get("disk_impact") or "").strip()
    ram_impact = str(data.get("ram_impact") or "").strip()
    cpu_impact = str(data.get("cpu_impact") or "").strip()
    recommendation = str(data.get("recommendation") or "").strip()
    if not (summary and steps and disk_impact and ram_impact and cpu_impact and recommendation):
        return build_fallback_setup_plan(report)
    return LocalSetupPlan(
        summary=summary,
        steps=steps[:6],
        disk_impact=disk_impact,
        ram_impact=ram_impact,
        cpu_impact=cpu_impact,
        recommendation=recommendation,
        consulted_agy=True,
    )


def normalize_extracted_ollama(local_root: Path) -> None:
    """Move flat ``<local_root>/ollama`` into ``<local_root>/bin/ollama`` when needed."""
    flat = local_root / "ollama"
    target = local_root / "bin" / "ollama"
    target.parent.mkdir(parents=True, exist_ok=True)
    if flat.is_file() and not target.is_file():
        shutil.move(str(flat), str(target))
    if target.is_file():
        target.chmod(target.stat().st_mode | 0o111)


def _probe_content_length(url: str) -> int:
    if not shutil.which("curl"):
        return 0
    try:
        res = subprocess.run(
            ["curl", "-fsSLI", url],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=10.0,
            check=False,
        )
    except Exception:
        return 0
    total = 0
    for line in res.stdout.splitlines():
        if line.lower().startswith("content-length:"):
            raw = line.split(":", 1)[1].strip()
            if raw.isdigit():
                total = int(raw)
    return total


def _download_with_curl(
    url: str,
    dest: Path,
    *,
    on_chunk: Callable[[int, int, float], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    total = _probe_content_length(url) if on_chunk is not None else 0
    tracker = _SpeedTracker()
    proc = subprocess.Popen(
        ["curl", "-fsSL", url, "-o", str(dest)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    last_emit = 0.0
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                dest.unlink(missing_ok=True)
                raise _SetupCancelled("Cancelled.")
            now = time.monotonic()
            size = dest.stat().st_size if dest.is_file() else 0
            if on_chunk is not None and (now - last_emit >= _PROGRESS_INTERVAL_S):
                speed = tracker.update(now, size)
                on_chunk(size, total, speed)
                last_emit = now
            time.sleep(0.05)
        rc = proc.wait()
        if rc != 0:
            err_txt = ""
            if proc.stderr is not None:
                err_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
            dest.unlink(missing_ok=True)
            raise RuntimeError(f"curl download failed ({rc}): {err_txt or url}")
        final_size = dest.stat().st_size if dest.is_file() else 0
        if on_chunk is not None:
            speed = tracker.update(time.monotonic(), final_size)
            on_chunk(final_size, max(total, final_size), speed)
        return final_size
    finally:
        if proc.stderr is not None:
            proc.stderr.close()


def _download_file(
    url: str,
    dest: Path,
    *,
    on_chunk: Callable[[int, int, float], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    """Download ``url`` into ``dest`` with optional throttled byte progress and cancellation."""
    req = urllib.request.Request(url, headers={"User-Agent": "udom-local-setup"})
    tracker = _SpeedTracker()
    downloaded = 0
    last_emit = 0.0
    try:
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            headers = getattr(resp, "headers", None)
            raw_len = headers.get("Content-Length") if headers is not None else None
            total = int(raw_len) if (raw_len and str(raw_len).strip().isdigit()) else 0
            with open(dest, "wb") as fh:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise _SetupCancelled("Cancelled.")
                    chunk = resp.read(_DOWNLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if on_chunk is not None:
                        now = time.monotonic()
                        if now - last_emit >= _PROGRESS_INTERVAL_S:
                            speed = tracker.update(now, downloaded)
                            on_chunk(downloaded, total, speed)
                            last_emit = now
        if on_chunk is not None:
            speed = tracker.update(time.monotonic(), downloaded)
            on_chunk(downloaded, max(total, downloaded), speed)
        return downloaded
    except _SetupCancelled:
        dest.unlink(missing_ok=True)
        raise
    except (urllib.error.URLError, OSError):
        dest.unlink(missing_ok=True)
        if shutil.which("curl"):
            return _download_with_curl(
                url, dest, on_chunk=on_chunk, cancel_event=cancel_event
            )
        raise


def _run_tar_verbose(
    cmd: list[str],
    *,
    on_entry: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    count = 0
    last_emit = 0.0
    last_name = ""
    try:
        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise _SetupCancelled("Cancelled.")
            entry = raw_line.strip()
            if not entry:
                continue
            count += 1
            last_name = Path(entry).name or entry
            if on_entry is not None:
                now = time.monotonic()
                if now - last_emit >= _PROGRESS_INTERVAL_S:
                    on_entry(count, last_name)
                    last_emit = now
        rc = proc.wait()
        if rc != 0:
            raise subprocess.CalledProcessError(rc, cmd)
        if on_entry is not None and count:
            on_entry(count, last_name)
        return count
    finally:
        proc.stdout.close()


def extract_archive(
    archive: Path,
    target_dir: Path,
    *,
    on_entry: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    """Extract a ``.tgz`` or ``.tar.zst`` Ollama release archive into ``target_dir``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    streaming = on_entry is not None or cancel_event is not None
    if name.endswith(".tgz") or name.endswith(".tar.gz"):
        if streaming:
            return _run_tar_verbose(
                ["tar", "-xzvf", str(archive), "-C", str(target_dir)],
                on_entry=on_entry,
                cancel_event=cancel_event,
            )
        subprocess.run(["tar", "-xzf", str(archive), "-C", str(target_dir)], check=True)
        return 0
    if name.endswith(".tar.zst"):
        tar_probe = subprocess.run(
            ["tar", "--zstd", "-tf", str(archive)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if tar_probe.returncode == 0:
            if streaming:
                return _run_tar_verbose(
                    ["tar", "--zstd", "-xvf", str(archive), "-C", str(target_dir)],
                    on_entry=on_entry,
                    cancel_event=cancel_event,
                )
            subprocess.run(
                ["tar", "--zstd", "-xf", str(archive), "-C", str(target_dir)], check=True
            )
            return 0
        if shutil.which("unzstd"):
            raw_tar = archive.with_suffix("")
            subprocess.run(["unzstd", "-f", str(archive), "-o", str(raw_tar)], check=True)
            if streaming:
                return _run_tar_verbose(
                    ["tar", "-xvf", str(raw_tar), "-C", str(target_dir)],
                    on_entry=on_entry,
                    cancel_event=cancel_event,
                )
            subprocess.run(["tar", "-xf", str(raw_tar), "-C", str(target_dir)], check=True)
            return 0
        raise RuntimeError("Need tar with zstd support or `unzstd` to extract Ollama archive.")
    raise RuntimeError(f"Unsupported archive format: {archive.name}")


def _pull_model_via_api(
    host: str,
    model: str,
    *,
    on_update: Callable[[SetupProgress], None] | None = None,
    on_milestone: Callable[[str], None] | None = None,
    stage_index: int = 1,
    stage_total: int = 1,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str]:
    """Pull ``model`` via Ollama's streaming ``/api/pull`` NDJSON endpoint."""
    url = f"{host.rstrip('/')}/api/pull"
    payload = json.dumps({"name": model, "stream": True}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    tracker = _SpeedTracker()
    last_emit = 0.0
    last_status = ""
    last_digest = ""
    resp = urllib.request.urlopen(req, timeout=60.0)
    try:
        for raw_line in resp:
            if cancel_event is not None and cancel_event.is_set():
                return False, "Cancelled."
            text = raw_line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                continue
            if obj.get("error"):
                return False, str(obj["error"])
            status = str(obj.get("status") or "").strip()
            digest = str(obj.get("digest") or "").strip()
            raw_total = obj.get("total")
            raw_done = obj.get("completed")
            total = int(raw_total) if isinstance(raw_total, (int, float)) and raw_total > 0 else 0
            completed = (
                int(raw_done) if isinstance(raw_done, (int, float)) and raw_done > 0 else 0
            )
            now = time.monotonic()

            if digest != last_digest:
                tracker.reset()
                last_digest = digest

            status_changed = status != last_status
            if status_changed:
                is_layer_tick = status.startswith("pulling ") and (
                    total > 0 or completed > 0 or digest
                )
                if (
                    on_milestone is not None
                    and status
                    and not is_layer_tick
                    and status != "success"
                ):
                    on_milestone(status.capitalize())
                last_status = status

            if on_update is not None and (
                status_changed or (now - last_emit >= _PROGRESS_INTERVAL_S) or (
                    total > 0 and completed >= total
                )
            ):
                speed = tracker.update(now, completed) if total > 0 else 0.0
                eta = (
                    (total - completed) / speed
                    if (total > 0 and completed < total and speed > 0)
                    else None
                )
                detail = status
                if digest and status.startswith("pulling "):
                    short_d = digest.split(":", 1)[-1][:12]
                    detail = f"layer {short_d}"
                on_update(
                    SetupProgress(
                        stage="pull",
                        stage_index=stage_index,
                        stage_total=stage_total,
                        label=f"Pulling '{model}'",
                        detail=detail,
                        completed=completed,
                        total=total,
                        speed_bps=speed,
                        eta_s=eta,
                    )
                )
                last_emit = now
        return True, f"Pulled '{model}'."
    finally:
        close_fn = getattr(resp, "close", None)
        if callable(close_fn):
            close_fn()


def _run_streamed(
    cmd: list[str],
    *,
    env: dict[str, str] | None,
    on_progress: Callable[[str], None] | None,
    on_update: Callable[[SetupProgress], None] | None = None,
    stage: str = "pull",
    label: str = "",
    stage_index: int = 1,
    stage_total: int = 1,
    cancel_event: threading.Event | None = None,
) -> int:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        env=env,
    )
    assert proc.stdout is not None
    buf = ""
    last_milestone = ""
    last_emit = 0.0

    def _handle_chunk(raw_text: str) -> None:
        nonlocal last_milestone, last_emit
        cleaned = _ANSI_RE.sub("", raw_text).strip()
        if not cleaned:
            return
        m = _CLI_PCT_RE.search(cleaned)
        if m and on_update is not None:
            now = time.monotonic()
            pct = max(0, min(100, int(m.group(1))))
            if now - last_emit >= _PROGRESS_INTERVAL_S or pct >= 100:
                on_update(
                    SetupProgress(
                        stage=stage,
                        stage_index=stage_index,
                        stage_total=stage_total,
                        label=label or cmd[0],
                        detail=cleaned[:80],
                        completed=pct,
                        total=100,
                    )
                )
                last_emit = now
            return
        if cleaned != last_milestone and on_progress is not None:
            on_progress(cleaned[-120:])
            last_milestone = cleaned

    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return -1
            data = proc.stdout.read(4096)
            if not data:
                break
            buf += data.decode("utf-8", errors="replace")
            while True:
                cr = buf.find("\r")
                lf = buf.find("\n")
                if cr < 0 and lf < 0:
                    break
                if cr < 0:
                    idx = lf
                elif lf < 0:
                    idx = cr
                else:
                    idx = min(cr, lf)
                seg, buf = buf[:idx], buf[idx + 1 :]
                _handle_chunk(seg)
        if buf:
            _handle_chunk(buf)
        return proc.wait()
    finally:
        proc.stdout.close()


def run_local_ai_setup(
    report: LocalRequirementReport,
    *,
    on_progress: Callable[[str], None] | None = None,
    on_update: Callable[[SetupProgress], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str]:
    """Install missing Ollama binary, start/restart daemon, and pull ``report.model``."""
    emit = on_progress or (lambda _msg: None)
    update = on_update or (lambda _prog: None)
    try:
        ollama_bin = report.ollama_bin or find_ollama_bin()
        need_bin = not ollama_bin and not report.daemon_online
        need_igpu_restart = "ollama_igpu_disabled" in report.missing
        sys_name = platform.system().lower()
        brew = find_brew() if (need_bin and sys_name == "darwin") else None
        need_pull = not model_present(report.pulled_models, report.model)
        stage_total = (
            (1 if (need_bin and brew) else (2 if need_bin else 0))
            + 1
            + (1 if need_pull else 0)
        )
        stage_idx = 0

        if need_bin:
            if cancel_event is not None and cancel_event.is_set():
                return False, "Cancelled."
            if brew:
                stage_idx += 1
                update(
                    SetupProgress(
                        stage="download",
                        stage_index=stage_idx,
                        stage_total=stage_total,
                        label="Installing Ollama via Homebrew",
                        detail="brew install ollama",
                    )
                )
                emit("Installing Ollama via Homebrew...")
                rc = _run_streamed(
                    [brew, "install", "ollama"],
                    env=brew_env(),
                    on_progress=emit,
                    on_update=update,
                    stage="download",
                    label="Installing Ollama via Homebrew",
                    stage_index=stage_idx,
                    stage_total=stage_total,
                    cancel_event=cancel_event,
                )
                if rc != 0:
                    return False, "Cancelled." if rc < 0 else "Homebrew install failed."
                ollama_bin = find_ollama_bin()
            if not ollama_bin:
                url = ollama_download_url()
                local_root = Path.home() / ".local"
                (local_root / "bin").mkdir(parents=True, exist_ok=True)
                (local_root / "lib" / "ollama").mkdir(parents=True, exist_ok=True)
                stage_idx += 1
                dl_idx = stage_idx
                update(
                    SetupProgress(
                        stage="download",
                        stage_index=dl_idx,
                        stage_total=stage_total,
                        label="Downloading Ollama",
                        detail=f"-> {local_root}",
                    )
                )
                with tempfile.TemporaryDirectory(prefix="udom-ollama-") as tmp:
                    archive = Path(tmp) / Path(url).name

                    def _on_chunk(done_b: int, total_b: int, speed: float) -> None:
                        eta = (
                            (total_b - done_b) / speed
                            if (total_b > 0 and done_b < total_b and speed > 0)
                            else None
                        )
                        update(
                            SetupProgress(
                                stage="download",
                                stage_index=dl_idx,
                                stage_total=stage_total,
                                label="Downloading Ollama",
                                detail=Path(url).name,
                                completed=done_b,
                                total=total_b,
                                speed_bps=speed,
                                eta_s=eta,
                            )
                        )

                    dl_bytes = _download_file(
                        url, archive, on_chunk=_on_chunk, cancel_event=cancel_event
                    )
                    emit(f"[ok] Downloaded Ollama ({format_bytes(dl_bytes)})")
                    if cancel_event is not None and cancel_event.is_set():
                        return False, "Cancelled."

                    stage_idx += 1
                    ex_idx = stage_idx
                    update(
                        SetupProgress(
                            stage="extract",
                            stage_index=ex_idx,
                            stage_total=stage_total,
                            label="Extracting Ollama",
                            detail=str(local_root),
                        )
                    )

                    def _on_entry(count: int, short_name: str) -> None:
                        update(
                            SetupProgress(
                                stage="extract",
                                stage_index=ex_idx,
                                stage_total=stage_total,
                                label="Extracting Ollama",
                                detail=f"{count} files ({short_name})",
                            )
                        )

                    file_count = extract_archive(
                        archive, local_root, on_entry=_on_entry, cancel_event=cancel_event
                    )
                    emit(
                        f"[ok] Extracted Ollama ({file_count} files)"
                        if file_count
                        else "[ok] Extracted Ollama"
                    )
                normalize_extracted_ollama(local_root)
                ollama_bin = find_ollama_bin()
            if not ollama_bin:
                return False, "Ollama binary not found after installation."
            emit(f"[ok] Installed Ollama at {ollama_bin}")

        if cancel_event is not None and cancel_event.is_set():
            return False, "Cancelled."
        stage_idx += 1
        if need_igpu_restart:
            update(
                SetupProgress(
                    stage="server",
                    stage_index=stage_idx,
                    stage_total=stage_total,
                    label="Restarting Ollama with Vulkan iGPU",
                    detail="OLLAMA_IGPU_ENABLE=1",
                )
            )
            ok, pulled, err = restart_local_ollama(
                report.host,
                env_overrides={"OLLAMA_IGPU_ENABLE": "1"},
                wait_s=SETUP_START_WAIT_S,
            )
            if not ok:
                return False, f"Ollama server failed to restart on {report.host}: {err}"
            emit("[ok] Restarted Ollama server with Vulkan iGPU enabled")
        else:
            update(
                SetupProgress(
                    stage="server",
                    stage_index=stage_idx,
                    stage_total=stage_total,
                    label="Starting Ollama server",
                    detail=report.host,
                )
            )
            ok, pulled, err = ensure_local_ollama_running(report.host, wait_s=SETUP_START_WAIT_S)
            if not ok:
                return False, f"Ollama server did not start on {report.host}: {err}"
            emit(f"[ok] Server ready on {report.host}")

        if not model_present(pulled, report.model):
            if not ollama_bin:
                return False, f"Ollama server online but binary missing to pull '{report.model}'."
            pull_idx = min(stage_idx + 1, max(stage_total, stage_idx + 1))
            pull_total = max(stage_total, pull_idx)
            update(
                SetupProgress(
                    stage="pull",
                    stage_index=pull_idx,
                    stage_total=pull_total,
                    label=f"Pulling '{report.model}'",
                    detail="connecting to Ollama API",
                )
            )
            try:
                ok_pull, pull_msg = _pull_model_via_api(
                    report.host,
                    report.model,
                    on_update=update,
                    on_milestone=emit,
                    stage_index=pull_idx,
                    stage_total=pull_total,
                    cancel_event=cancel_event,
                )
            except (urllib.error.URLError, OSError):
                rc = _run_streamed(
                    [ollama_bin, "pull", report.model],
                    env=_ollama_env(),
                    on_progress=emit,
                    on_update=update,
                    stage="pull",
                    label=f"Pulling '{report.model}'",
                    stage_index=pull_idx,
                    stage_total=pull_total,
                    cancel_event=cancel_event,
                )
                ok_pull = rc == 0
                pull_msg = "Cancelled." if rc < 0 else f"Failed to pull model '{report.model}'."
            if not ok_pull:
                return False, pull_msg
            emit(f"[ok] Pulled '{report.model}'")

        update(
            SetupProgress(
                stage="done",
                stage_index=stage_total,
                stage_total=stage_total,
                label="Complete",
                detail=report.model,
                completed=1,
                total=1,
            )
        )
        return True, f"Local Ollama and '{report.model}' are ready."
    except _SetupCancelled:
        return False, "Cancelled."
    except Exception as exc:
        return False, str(exc)


def _udom_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "udom"


def _verification_stamp_path() -> Path:
    return _udom_data_dir() / "local_ai_verified.json"


def read_ollama_log_tail(max_lines: int = 40, log_path: Path | None = None) -> str:
    """Return the sanitized tail of the local Ollama server log."""
    path = log_path if log_path is not None else ollama_log_path()
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "(no Ollama log found)"
    cleaned = _ANSI_RE.sub("", raw)
    lines = [ln.rstrip() for ln in cleaned.splitlines() if ln.strip()]
    return "\n".join(lines[-max(1, max_lines) :]) if lines else "(empty Ollama log)"


def _query_accelerator(host: str, model: str, timeout_s: float = 1.5) -> str:
    url = f"{host.rstrip('/')}/api/ps"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            body = json.loads(r.read().decode("utf-8", errors="replace"))
    except Exception:
        return "unknown"
    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        return "unknown"
    target = model.lower()
    for entry in models:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").lower()
        if not name:
            continue
        if name == target or name == f"{target}:latest" or name.split(":", 1)[0] == target:
            size = int(entry.get("size") or 0)
            vram = int(entry.get("size_vram") or 0)
            if size > 0 and vram > 0:
                pct = int(round((vram / size) * 100))
                if pct >= 98:
                    return "GPU (100% VRAM)"
                return f"Hybrid GPU+CPU ({pct}% VRAM)"
            return "CPU"
    return "unknown"


def verify_local_inference(
    host: str,
    model: str,
    *,
    timeout_s: float = 25.0,
) -> SmokeTestResult:
    """Run a tiny JSON smoke test against ``POST {host}/api/chat`` and inspect accelerator."""
    url = f"{host.rstrip('/')}/api/chat"
    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": 'Reply with JSON: {"ok": true}'}],
            "stream": False,
            "think": False,  # As in play. Qwen would think and leave no answer.
            "format": "json",
            "options": {
                "num_ctx": DEFAULT_LOCAL_CTX,
                "num_predict": 32,
                "temperature": 0.0,
            },
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=max(2.0, float(timeout_s))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        dt = time.monotonic() - t0
        body = json.loads(raw) if raw else {}
        content = str((body.get("message") or {}).get("content") or "").strip()
        if not content:
            return SmokeTestResult(
                ok=False,
                latency_s=dt,
                error="Empty response from local model.",
                log_tail=read_ollama_log_tail(),
            )
        parsed = json.loads(content)
        if not isinstance(parsed, dict):
            return SmokeTestResult(
                ok=False,
                latency_s=dt,
                error="Local model did not return a JSON object.",
                log_tail=read_ollama_log_tail(),
            )
        eval_count = int(body.get("eval_count") or 0)
        eval_ns = int(body.get("eval_duration") or 0)
        tps = (eval_count / (eval_ns / 1e9)) if (eval_count > 0 and eval_ns > 0) else 0.0
        accel = _query_accelerator(host, model)
        return SmokeTestResult(
            ok=True,
            latency_s=dt,
            tokens_per_s=round(tps, 1),
            accelerator=accel,
        )
    except Exception as exc:
        dt = time.monotonic() - t0
        return SmokeTestResult(
            ok=False,
            latency_s=dt,
            error=str(exc),
            log_tail=read_ollama_log_tail(),
        )


def _verification_fingerprint(report: LocalRequirementReport) -> dict[str, Any]:
    igpu_desired = (
        platform.system().lower() == "linux" and os.environ.get("OLLAMA_IGPU_ENABLE") != "0"
    )
    return {
        "host": report.host.rstrip("/"),
        "model": report.model,
        "ollama_bin": report.ollama_bin or "",
        "igpu_desired": igpu_desired,
        "daemon_pids": find_local_ollama_serve_pids(),
    }


def is_local_ai_verified(
    report: LocalRequirementReport,
    *,
    stamp_path: Path | None = None,
) -> bool:
    """Return ``True`` when the exact running daemon, model, and iGPU config passed verification."""
    path = stamp_path if stamp_path is not None else _verification_stamp_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or not data.get("ok"):
        return False
    return data.get("fingerprint") == _verification_fingerprint(report)


def record_local_ai_verified(
    report: LocalRequirementReport,
    smoke: SmokeTestResult,
    *,
    stamp_path: Path | None = None,
) -> None:
    """Persist a successful smoke-test stamp so future startups skip the probe."""
    path = stamp_path if stamp_path is not None else _verification_stamp_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "ok": bool(smoke.ok),
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                    "accelerator": smoke.accelerator,
                    "tokens_per_s": smoke.tokens_per_s,
                    "latency_s": round(smoke.latency_s, 2),
                    "fingerprint": _verification_fingerprint(report),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


def build_fallback_troubleshoot(
    report: LocalRequirementReport,
    phase: str,
    error: str,
    *,
    log_tail: str = "",
) -> LocalTroubleshootReport:
    """Deterministic local diagnostics when ``agy`` is unavailable or invalid."""
    low_err = error.lower()
    low_log = log_tail.lower()
    steps: list[str] = [
        f"Phase: {phase}",
        f"Error: {error}",
        f"Target: {report.model} @ {report.host}",
        f"Binary: {report.ollama_bin or '(missing)'} | Daemon online: {report.daemon_online}",
    ]
    proposal = CodeChangeProposal()

    if "dropping integrated gpu" in low_log or "ollama_igpu_disabled" in report.missing:
        steps.append("Ollama log shows the integrated Vulkan GPU was dropped.")
        return LocalTroubleshootReport(
            phase=phase,
            error=error,
            diagnosis=(
                "Ollama is running on CPU because OLLAMA_IGPU_ENABLE=1 was not set "
                "when the daemon started."
            ),
            likely_cause_type="daemon_config",
            safe_fix_action="restart_ollama_igpu",
            fix_explanation=(
                "Restart local Ollama with OLLAMA_IGPU_ENABLE=1 so it uses the Vulkan iGPU."
            ),
            steps_documented=tuple(steps),
            code_change_proposal=proposal,
            consulted_agy=False,
        )

    if any(tok in low_log for tok in ("vulkan", "vk_", "radv", "gpu hung", "device lost")) and (
        any(tok in low_err for tok in ("500", "timed out", "timeout", "connection"))
        or "error" in low_log
    ):
        steps.append("Detected Vulkan/GPU errors in the recent Ollama log tail.")
        return LocalTroubleshootReport(
            phase=phase,
            error=error,
            diagnosis="Vulkan GPU acceleration appears unstable or crashed during inference.",
            likely_cause_type="daemon_config",
            safe_fix_action="restart_ollama_cpu",
            fix_explanation=(
                "Restart local Ollama with OLLAMA_IGPU_ENABLE=0 to fall back to stable CPU mode."
            ),
            steps_documented=tuple(steps),
            code_change_proposal=proposal,
            consulted_agy=False,
        )

    if "not found" in low_err or "404" in low_err or "not pulled" in low_err:
        steps.append(f"Model '{report.model}' appears missing or incomplete on the daemon.")
        return LocalTroubleshootReport(
            phase=phase,
            error=error,
            diagnosis=f"Local model '{report.model}' is not available in Ollama yet.",
            likely_cause_type="model_missing",
            safe_fix_action="pull_model",
            fix_explanation=f"Pull '{report.model}' via Ollama API and re-verify inference.",
            steps_documented=tuple(steps),
            code_change_proposal=proposal,
            consulted_agy=False,
        )

    if "truncating input prompt" in low_log or "timed out" in low_err or "timeout" in low_err:
        if "truncating input prompt" in low_log:
            steps.append("Ollama log shows input prompt truncation before inference timed out.")
            proposal = CodeChangeProposal(
                has_flaw=True,
                title="Local GM prompt exceeds local context window",
                files=("src/udom/gm/chat.py", "src/udom/ai/ollama_backend.py"),
                explanation=(
                    "Ollama truncated the input prompt before timing out, indicating "
                    "the compacted context or history sent to the local model is still too large."
                ),
                proposed_diff_notes=(
                    "Trim additional verbose fields in _compact_context_for_local() and "
                    "verify estimated tokens stay comfortably below num_ctx (8192)."
                ),
            )
        else:
            steps.append("Smoke test timed out before the local model produced a JSON reply.")
        return LocalTroubleshootReport(
            phase=phase,
            error=error,
            diagnosis="Local inference timed out before returning a valid JSON response.",
            likely_cause_type="code_flaw" if proposal.has_flaw else "resource_limit",
            safe_fix_action="none" if proposal.has_flaw else "restart_ollama_igpu",
            fix_explanation=(
                "Review the saved code change proposal or switch to agy until fixed."
                if proposal.has_flaw
                else "Restart Ollama with OLLAMA_IGPU_ENABLE=1 and retry the smoke test."
            ),
            steps_documented=tuple(steps),
            code_change_proposal=proposal,
            consulted_agy=False,
        )

    if not report.ollama_bin:
        steps.append("Ollama executable could not be found on PATH or ~/.local/bin.")
        return LocalTroubleshootReport(
            phase=phase,
            error=error,
            diagnosis="Local Ollama binary is missing.",
            likely_cause_type="environment",
            safe_fix_action="reinstall_ollama",
            fix_explanation="Download and extract Ollama rootlessly into ~/.local.",
            steps_documented=tuple(steps),
            code_change_proposal=proposal,
            consulted_agy=False,
        )

    return LocalTroubleshootReport(
        phase=phase,
        error=error,
        diagnosis=f"Local LLM check failed during {phase}: {error}",
        likely_cause_type="unknown",
        safe_fix_action="none",
        fix_explanation=(
            "No automated fix identified. You can skip and use agy, or disable local AI."
        ),
        steps_documented=tuple(steps),
        code_change_proposal=proposal,
        consulted_agy=False,
    )


def consult_agy_for_troubleshoot(
    report: LocalRequirementReport,
    phase: str,
    error: str,
    *,
    log_tail: str = "",
    agy_backend: AIProvider | None = None,
) -> LocalTroubleshootReport:
    """Consult ``agy`` to diagnose a local LLM failure and optionally propose a code change."""
    tail = log_tail or read_ollama_log_tail()
    if agy_backend is None:
        return build_fallback_troubleshoot(report, phase, error, log_tail=tail)
    report_payload = {
        "host": report.host,
        "model": report.model,
        "ollama_bin": report.ollama_bin,
        "daemon_online": report.daemon_online,
        "pulled_models": list(report.pulled_models),
        "missing": list(report.missing),
    }
    prompt = render_prompt(
        "local_ai_troubleshoot",
        phase=phase,
        error=error,
        host=report.host,
        model=report.model,
        host_specs_json=json.dumps(asdict(report.specs), sort_keys=True),
        report_json=json.dumps(report_payload, sort_keys=True),
        ollama_log_tail=tail or "(none)",
    )
    req = AIRequest(
        role="summarize",
        kind="local_ai_troubleshoot",
        schema_id="local_ai_troubleshoot",
        prompt=prompt,
        model="gemini-4-hydrogen-low",
        max_latency_s=20.0,
    )
    try:
        resp = _call_provider(agy_backend, req)
    except Exception:
        return build_fallback_troubleshoot(report, phase, error, log_tail=tail)
    data = resp.data if (resp.error is None and isinstance(resp.data, dict)) else None
    if data is None:
        return build_fallback_troubleshoot(report, phase, error, log_tail=tail)

    diagnosis = str(data.get("diagnosis") or "").strip()
    cause = str(data.get("likely_cause_type") or "unknown").strip()
    action = str(data.get("safe_fix_action") or "none").strip()
    fix_exp = str(data.get("fix_explanation") or "").strip()
    raw_steps = data.get("steps_documented")
    steps = (
        tuple(str(s).strip() for s in raw_steps if str(s).strip())[:8]
        if isinstance(raw_steps, list)
        else ()
    )
    if (
        not (diagnosis and fix_exp and steps)
        or cause not in CAUSE_TYPES
        or action not in SAFE_FIX_ACTIONS
    ):
        return build_fallback_troubleshoot(report, phase, error, log_tail=tail)

    cp_raw = data.get("code_change_proposal")
    proposal = CodeChangeProposal()
    if isinstance(cp_raw, dict) and bool(cp_raw.get("has_flaw")):
        raw_files = cp_raw.get("files")
        files = (
            tuple(str(f).strip() for f in raw_files if str(f).strip())[:8]
            if isinstance(raw_files, list)
            else ()
        )
        proposal = CodeChangeProposal(
            has_flaw=True,
            title=str(cp_raw.get("title") or "Code flaw detected").strip(),
            files=files,
            explanation=str(cp_raw.get("explanation") or "").strip(),
            proposed_diff_notes=str(cp_raw.get("proposed_diff_notes") or "").strip(),
        )
    return LocalTroubleshootReport(
        phase=phase,
        error=error,
        diagnosis=diagnosis,
        likely_cause_type=cause,
        safe_fix_action=action,
        fix_explanation=fix_exp,
        steps_documented=steps,
        code_change_proposal=proposal,
        consulted_agy=True,
    )


def save_code_change_proposal(
    proposal: CodeChangeProposal,
    diag: LocalTroubleshootReport,
    report: LocalRequirementReport,
    *,
    base_dir: Path | None = None,
) -> Path:
    """Persist a Markdown code change proposal under ``$XDG_DATA_HOME/udom/proposals/``."""
    out_dir = base_dir if base_dir is not None else (_udom_data_dir() / "proposals")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"local_ai_proposal_{stamp}.md"
    files_md = "\n".join(f"- `{f}`" for f in proposal.files) or "- (unspecified)"
    steps_md = "\n".join(f"- {s}" for s in diag.steps_documented)
    text = (
        f"# Code Change Proposal: {proposal.title or 'Local LLM Runtime Flaw'}\n\n"
        f"- **Generated:** {datetime.now().isoformat(timespec='seconds')}\n"
        f"- **Source:** {'agy' if diag.consulted_agy else 'local fallback diagnostics'}\n"
        f"- **Phase:** `{diag.phase}`\n"
        f"- **Host / Model:** `{report.host}` / `{report.model}`\n"
        f"- **Specs:** `{report.specs.os_name}/{report.specs.arch}`, "
        f"{report.specs.cpu_cores} cores, "
        f"{report.specs.avail_ram_gb:.1f}/{report.specs.total_ram_gb:.1f} GB RAM, "
        f"{report.specs.free_disk_gb:.1f} GB free disk\n\n"
        f"## Error\n\n```\n{diag.error}\n```\n\n"
        f"## Diagnosis\n\n{diag.diagnosis}\n\n"
        f"## Checks & Evidence\n\n{steps_md}\n\n"
        f"## Affected Files\n\n{files_md}\n\n"
        f"## Explanation\n\n{proposal.explanation}\n\n"
        f"## Proposed Changes\n\n{proposal.proposed_diff_notes}\n"
    )
    path.write_text(text, encoding="utf-8")
    return path


def apply_safe_fix_action(
    action: str,
    report: LocalRequirementReport,
    settings: dict[str, Any],
    *,
    settings_path: Path | None = None,
    on_progress: Callable[[str], None] | None = None,
    on_update: Callable[[SetupProgress], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str]:
    """Execute one whitelisted safe runtime remediation action."""
    emit = on_progress or (lambda _msg: None)
    update = on_update or (lambda _prog: None)
    if action == "restart_ollama_igpu":
        update(
            SetupProgress(
                stage="server",
                stage_index=1,
                stage_total=1,
                label="Restarting Ollama with Vulkan iGPU",
                detail="OLLAMA_IGPU_ENABLE=1",
            )
        )
        ok, _models, err = restart_local_ollama(
            report.host,
            env_overrides={"OLLAMA_IGPU_ENABLE": "1"},
            wait_s=SETUP_START_WAIT_S,
        )
        if ok:
            emit("[ok] Restarted Ollama with OLLAMA_IGPU_ENABLE=1")
            return True, "Restarted Ollama with Vulkan iGPU enabled."
        return False, f"Failed to restart Ollama with Vulkan iGPU: {err}"

    if action == "restart_ollama_cpu":
        update(
            SetupProgress(
                stage="server",
                stage_index=1,
                stage_total=1,
                label="Restarting Ollama in CPU mode",
                detail="OLLAMA_IGPU_ENABLE=0",
            )
        )
        ok, _models, err = restart_local_ollama(
            report.host,
            env_overrides={"OLLAMA_IGPU_ENABLE": "0"},
            wait_s=SETUP_START_WAIT_S,
        )
        if ok:
            emit("[ok] Restarted Ollama in CPU mode")
            return True, "Restarted Ollama in CPU mode."
        return False, f"Failed to restart Ollama in CPU mode: {err}"

    if action == "pull_model":
        pull_report = LocalRequirementReport(
            host=report.host,
            model=report.model,
            ollama_bin=report.ollama_bin or find_ollama_bin(),
            daemon_online=report.daemon_online,
            pulled_models=(),
            missing=(f"model:{report.model}",),
            specs=report.specs,
        )
        return run_local_ai_setup(
            pull_report,
            on_progress=emit,
            on_update=update,
            cancel_event=cancel_event,
        )

    if action == "reinstall_ollama":
        reinstall_report = LocalRequirementReport(
            host=report.host,
            model=report.model,
            ollama_bin=None,
            daemon_online=False,
            pulled_models=(),
            missing=("ollama_binary", f"model:{report.model}"),
            specs=report.specs,
        )
        return run_local_ai_setup(
            reinstall_report,
            on_progress=emit,
            on_update=update,
            cancel_event=cancel_event,
        )

    if action == "disable_local_ai":
        lai_mut = settings.setdefault("local_ai", {})
        if isinstance(lai_mut, dict):
            lai_mut["enabled"] = False
        save_settings(settings, path=settings_path)
        emit("[ok] Disabled local AI in settings")
        return True, "Local AI disabled."

    return False, f"No automated fix available for action '{action}'."
