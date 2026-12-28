#!/usr/bin/env python3
"""Rootless Ollama + local model installer for SteamOS/Linux (~/.local) and macOS."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Sequence
from pathlib import Path

from udom.ai.ollama_backend import (
    DEFAULT_LOCAL_HOST,
    _ollama_env,
    check_ollama_health,
    ensure_local_ollama_running,
    find_ollama_bin,
    is_localhost_url,
)
from udom.config import load_settings

_RELEASES_BASE = "https://github.com/ollama/ollama/releases/latest/download"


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


def _model_present(pulled: Sequence[str], target: str) -> bool:
    low = target.lower()
    return any(
        m.lower() == low or m.lower() == f"{low}:latest" or m.lower().split(":", 1)[0] == low
        for m in pulled
    )


def _download_file(url: str, dest: Path) -> None:
    if shutil.which("curl"):
        subprocess.run(["curl", "-fSL", url, "-o", str(dest)], check=True)
        return
    with urllib.request.urlopen(url, timeout=60.0) as resp, open(dest, "wb") as fh:
        shutil.copyfileobj(resp, fh)


def _extract_archive(archive: Path, target_dir: Path) -> None:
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


def _find_brew() -> str | None:
    for cand in (shutil.which("brew"), "/opt/homebrew/bin/brew", "/usr/local/bin/brew"):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _normalize_extracted_ollama(local_root: Path) -> None:
    """Move flat ``<local_root>/ollama`` into ``<local_root>/bin/ollama`` when needed."""
    flat = local_root / "ollama"
    target = local_root / "bin" / "ollama"
    target.parent.mkdir(parents=True, exist_ok=True)
    if flat.is_file() and not target.is_file():
        shutil.move(str(flat), str(target))
    if target.is_file():
        target.chmod(target.stat().st_mode | 0o111)


def _install_ollama_binary() -> str:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        brew = _find_brew()
        if brew:
            subprocess.run([brew, "install", "ollama"], check=True)
            found = find_ollama_bin()
            if found:
                return found

    url = ollama_download_url()
    local_root = Path.home() / ".local"
    (local_root / "bin").mkdir(parents=True, exist_ok=True)
    (local_root / "lib" / "ollama").mkdir(parents=True, exist_ok=True)
    print(f"Downloading Ollama (rootless into {local_root}) from {url} ...")
    with tempfile.TemporaryDirectory(prefix="udom-ollama-") as tmp:
        archive = Path(tmp) / Path(url).name
        _download_file(url, archive)
        _extract_archive(archive, local_root)
    _normalize_extracted_ollama(local_root)
    found = find_ollama_bin()
    if not found:
        raise RuntimeError(f"Ollama binary not found after extraction under {local_root}")
    return found


def _install_user_service(ollama_bin: str) -> None:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        agents_dir = Path.home() / "Library" / "LaunchAgents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        plist_path = agents_dir / "com.udom.ollama.plist"
        log_path = Path(tempfile.gettempdir()) / "udom-ollama.log"
        plist_path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n'
            "<dict>\n"
            "  <key>Label</key><string>com.udom.ollama</string>\n"
            "  <key>ProgramArguments</key>\n"
            f"  <array><string>{ollama_bin}</string><string>serve</string></array>\n"
            "  <key>RunAtLoad</key><true/>\n"
            "  <key>KeepAlive</key><true/>\n"
            f"  <key>StandardOutPath</key><string>{log_path}</string>\n"
            f"  <key>StandardErrorPath</key><string>{log_path}</string>\n"
            "</dict>\n"
            "</plist>\n",
            encoding="utf-8",
        )
        uid = os.getuid() if hasattr(os, "getuid") else 0
        res = subprocess.run(
            ["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], check=False
        )
        if getattr(res, "returncode", 0) != 0:
            subprocess.run(["launchctl", "load", "-w", str(plist_path)], check=False)
        print(f"Installed macOS LaunchAgent: {plist_path}")
        return

    if sys_name != "linux" or not shutil.which("systemctl"):
        print("User service auto-start is supported on Linux (systemd) and macOS (launchd).")
        return
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path = unit_dir / "udom-ollama.service"
    lib_dir = Path.home() / ".local" / "lib" / "ollama"
    env_line = f'Environment="LD_LIBRARY_PATH={lib_dir}"\n' if lib_dir.is_dir() else ""
    unit_path.write_text(
        "[Unit]\n"
        "Description=Ollama local LLM server for Unwritten Domains\n"
        "After=network.target\n\n"
        "[Service]\n"
        f"{env_line}"
        f"ExecStart={ollama_bin} serve\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=default.target\n",
        encoding="utf-8",
    )
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "enable", "--now", "udom-ollama.service"], check=False)
    print(f"Installed user service: {unit_path}")


def install_local_ai(
    host: str,
    model: str,
    *,
    best_effort: bool = False,
    check_only: bool = False,
    install_service: bool = False,
) -> int:
    """Install Ollama (rootless) and pull ``model`` if missing."""
    if os.environ.get("UDOM_SKIP_LOCAL_AI") == "1":
        print("Skipping local AI setup (UDOM_SKIP_LOCAL_AI=1).")
        return 0

    try:
        if not is_localhost_url(host):
            ok, pulled, err = check_ollama_health(host, timeout_s=2.0)
            if ok:
                has_m = _model_present(pulled, model)
                print(
                    f"Remote Ollama online at {host} | models={pulled} | "
                    f"{model}: {'ready' if has_m else 'missing'}"
                )
                return 0
            msg = f"Remote Ollama unreachable at {host}: {err}"
            print(msg if best_effort else f"ERROR: {msg}", file=sys.stderr)
            return 0 if best_effort else 1

        ollama_bin = find_ollama_bin()
        if check_only:
            ok, pulled, err = check_ollama_health(host, timeout_s=1.0)
            status = "online" if ok else f"offline ({err})"
            has_m = _model_present(pulled, model) if ok else False
            print(
                f"Ollama bin: {ollama_bin or '(missing)'} | server ({host}): {status} | "
                f"model {model}: {'ready' if has_m else 'missing'}"
            )
            return 0 if (ollama_bin and ok and has_m) else 1

        if not ollama_bin:
            ollama_bin = _install_ollama_binary()
            print(f"Installed Ollama at {ollama_bin}")

        if install_service:
            _install_user_service(ollama_bin)

        ok, pulled, err = ensure_local_ollama_running(host, wait_s=5.0)
        if not ok:
            raise RuntimeError(f"Ollama daemon did not start on {host}: {err}")

        if not _model_present(pulled, model):
            print(f"Pulling local model {model!r} (~2.5-3.3 GB) ...")
            subprocess.run([ollama_bin, "pull", model], check=True, env=_ollama_env())
            print(f"Model {model!r} ready.")
        else:
            print(
                f"Local Ollama ready: bin={ollama_bin} host={host} "
                f"model={model} (already pulled)"
            )
        print("Tip: run `python3 tools/bench_local_ai.py` to measure cold vs warm latency.")
        return 0
    except Exception as exc:
        if best_effort:
            print(
                f"Warning: local AI setup skipped ({exc}). "
                f"Retry later with `python3 tools/dev.py local-ai`.",
                file=sys.stderr,
            )
            return 0
        print(f"ERROR: local AI setup failed: {exc}", file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    settings = load_settings()
    lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    default_host = str(lai.get("host") or DEFAULT_LOCAL_HOST)
    default_model = str(lai.get("model") or "phi4-mini")

    parser = argparse.ArgumentParser(
        description="Install Ollama rootlessly (~/.local) and pull a local GM model."
    )
    parser.add_argument("--model", default=default_model, help="Ollama model tag to pull.")
    parser.add_argument("--host", default=default_host, help="Ollama server URL.")
    parser.add_argument(
        "--best-effort",
        action="store_true",
        help="Warn and exit 0 on offline/network errors (used by setup/update).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Report status without installing or pulling.",
    )
    parser.add_argument(
        "--install-service",
        action="store_true",
        help="Install a systemd --user service for Ollama on Linux.",
    )
    args = parser.parse_args(argv)
    return install_local_ai(
        args.host,
        args.model,
        best_effort=args.best_effort,
        check_only=args.check,
        install_service=args.install_service,
    )


if __name__ == "__main__":
    raise SystemExit(main())
