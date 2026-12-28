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
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from udom.ai.ollama_backend import (
    _ollama_env,
    check_ollama_health,
    ensure_local_ollama_running,
    find_ollama_bin,
    is_localhost_url,
)
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.gm.adjudicator import _call_provider

_RELEASES_BASE = "https://github.com/ollama/ollama/releases/latest/download"
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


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


def find_brew() -> str | None:
    """Return Homebrew path on macOS/Linux when available."""
    for cand in (shutil.which("brew"), "/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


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
        return 3.3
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
    if f"model:{report.model}" in report.missing:
        m_gb = _model_size_gb(report.model)
        disk_gb += m_gb
        steps.append(f"Pull local model '{report.model}' via `ollama pull {report.model}`.")
    if not steps:
        steps.append("Verify local Ollama health and model readiness.")

    disk_est = f"~{disk_gb:.1f} GB needed (download + install); {specs.free_disk_gb:.1f} GB free."
    ram_txt = (
        f"~3.5-5.0 GB while loaded (num_ctx=8192); "
        f"{specs.avail_ram_gb:.1f}/{specs.total_ram_gb:.1f} GB available. "
        "Auto-unloads after 5m idle."
        if specs.total_ram_gb > 0
        else "~3.5-5.0 GB while loaded (num_ctx=8192). Auto-unloads after 5m idle."
    )
    accel = "Apple Silicon Metal/GPU" if specs.os_name.lower() == "darwin" else "CPU/iGPU"
    cpu_txt = (
        f"Uses {specs.cpu_cores} cores via {accel} during short bursts "
        "(expect a few seconds per GM reply on CPU-only hosts)."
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


def _download_file(url: str, dest: Path) -> None:
    if shutil.which("curl"):
        subprocess.run(["curl", "-fsSL", url, "-o", str(dest)], check=True)
        return
    with urllib.request.urlopen(url, timeout=120.0) as resp, open(dest, "wb") as fh:
        shutil.copyfileobj(resp, fh)


def extract_archive(archive: Path, target_dir: Path) -> None:
    """Extract a ``.tgz`` or ``.tar.zst`` Ollama release archive into ``target_dir``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".tgz") or name.endswith(".tar.gz"):
        subprocess.run(["tar", "-xzf", str(archive), "-C", str(target_dir)], check=True)
        return
    if name.endswith(".tar.zst"):
        tar_probe = subprocess.run(
            ["tar", "--zstd", "-tf", str(archive)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if tar_probe.returncode == 0:
            subprocess.run(
                ["tar", "--zstd", "-xf", str(archive), "-C", str(target_dir)], check=True
            )
            return
        if shutil.which("unzstd"):
            raw_tar = archive.with_suffix("")
            subprocess.run(["unzstd", "-f", str(archive), "-o", str(raw_tar)], check=True)
            subprocess.run(["tar", "-xf", str(raw_tar), "-C", str(target_dir)], check=True)
            return
        raise RuntimeError("Need tar with zstd support or `unzstd` to extract Ollama archive.")
    raise RuntimeError(f"Unsupported archive format: {archive.name}")


def _run_streamed(
    cmd: list[str],
    *,
    env: dict[str, str] | None,
    on_progress: Callable[[str], None] | None,
    cancel_event: threading.Event | None,
) -> int:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )
    assert proc.stdout is not None
    try:
        for raw_line in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return -1
            line = _ANSI_RE.sub("", raw_line).replace("\r", "").strip()
            if line and on_progress is not None:
                on_progress(line[-120:])
        return proc.wait()
    finally:
        proc.stdout.close()


def run_local_ai_setup(
    report: LocalRequirementReport,
    *,
    on_progress: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str]:
    """Install missing Ollama binary, start daemon, and pull ``report.model``."""
    emit = on_progress or (lambda _msg: None)
    try:
        ollama_bin = report.ollama_bin or find_ollama_bin()
        if not ollama_bin and not report.daemon_online:
            if cancel_event is not None and cancel_event.is_set():
                return False, "Cancelled."
            sys_name = platform.system().lower()
            brew = find_brew() if sys_name == "darwin" else None
            if brew:
                emit("Installing Ollama via Homebrew...")
                rc = _run_streamed(
                    [brew, "install", "ollama"],
                    env=_ollama_env(),
                    on_progress=emit,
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
                emit(f"Downloading Ollama into {local_root} ...")
                with tempfile.TemporaryDirectory(prefix="udom-ollama-") as tmp:
                    archive = Path(tmp) / Path(url).name
                    _download_file(url, archive)
                    if cancel_event is not None and cancel_event.is_set():
                        return False, "Cancelled."
                    emit("Extracting Ollama archive...")
                    extract_archive(archive, local_root)
                normalize_extracted_ollama(local_root)
                ollama_bin = find_ollama_bin()
            if not ollama_bin:
                return False, "Ollama binary not found after installation."
            emit(f"Installed Ollama at {ollama_bin}")

        if cancel_event is not None and cancel_event.is_set():
            return False, "Cancelled."
        emit(f"Starting Ollama server on {report.host} ...")
        ok, pulled, err = ensure_local_ollama_running(report.host, wait_s=5.0)
        if not ok:
            return False, f"Ollama server did not start on {report.host}: {err}"

        if not model_present(pulled, report.model):
            if not ollama_bin:
                return False, f"Ollama server online but binary missing to pull '{report.model}'."
            emit(f"Pulling local model '{report.model}' ...")
            rc = _run_streamed(
                [ollama_bin, "pull", report.model],
                env=_ollama_env(),
                on_progress=emit,
                cancel_event=cancel_event,
            )
            if rc != 0:
                return False, "Cancelled." if rc < 0 else f"Failed to pull model '{report.model}'."
        emit(f"Local Ollama and '{report.model}' are ready.")
        return True, f"Local Ollama and '{report.model}' are ready."
    except Exception as exc:
        return False, str(exc)
