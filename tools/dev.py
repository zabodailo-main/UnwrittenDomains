"""Stdlib task runner mirroring Makefile targets (for hosts without GNU make)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
VENV_PY = VENV / "bin" / "python"
VENV_PIP = VENV / "bin" / "pip"
VENV_UDOM = VENV / "bin" / "udom"
VENV_PYTEST = VENV / "bin" / "pytest"
VENV_RUFF = VENV / "bin" / "ruff"
MIN_PYTHON = (3, 12)


def _run(cmd: list[str]) -> int:
    completed = subprocess.run(cmd, cwd=ROOT)
    return completed.returncode


def _push(extra: list[str]) -> int:
    """Push the current commit to ``main``, but only if lint and all tests pass."""
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True
    )
    if status.returncode or status.stdout.strip():
        print("Commit or stash your changes first: the tests must see what is pushed.",
              file=sys.stderr)
        return 1
    if _run(["git", "fetch", "--quiet", "origin", "main"]):
        return 1
    if _run(["git", "merge-base", "--is-ancestor", "FETCH_HEAD", "HEAD"]):
        print("origin/main has commits you don't have. Pull first.", file=sys.stderr)
        return 1
    return (
        run_target("lint", [])
        or run_target("test", ["-q"])
        or _run(["git", "push", *extra, "origin", "HEAD:main"])
    )


def run_target(target: str, extra: list[str]) -> int:
    """Execute one named development target."""
    if target == "setup":
        if sys.version_info < MIN_PYTHON:
            print(
                f"Python 3.12+ is required, but this is {sys.version.split()[0]}. "
                "On macOS: brew install python@3.12, then rerun with python3.12.",
                file=sys.stderr,
            )
            return 1
        skip_local = "--no-local-ai" in extra or os.environ.get("UDOM_SKIP_LOCAL_AI") == "1"
        pip_extra = [a for a in extra if a != "--no-local-ai"]
        if not VENV.is_dir():
            rc = _run([sys.executable, "-m", "venv", str(VENV)])
            if rc != 0:
                return rc
        rc = _run([str(VENV_PIP), "install", "-e", ".[dev]", *pip_extra])
        if rc != 0:
            return rc
        if not skip_local:
            return _run([str(VENV_PY), "tools/install_local_ai.py", "--best-effort"])
        return 0
    if target == "update":
        rc = _run(["git", "pull", "--ff-only"])
        if rc != 0:
            return rc
        return run_target("setup", extra)
    if target == "local-ai":
        return _run([str(VENV_PY), "tools/install_local_ai.py", *extra])
    if target == "bench-local":
        return _run([str(VENV_PY), "tools/bench_local_ai.py", *extra])
    if target == "play":
        return _run([str(VENV_UDOM), *extra])
    if target == "test":
        return _run([str(VENV_PYTEST), *extra])
    if target == "test-changed":
        return _run([str(VENV_PY), "tools/changed_tests.py", *extra])
    if target == "push":
        return _push(extra)
    if target == "lint":
        return _run([str(VENV_RUFF), "check", "src", "tests", "tools", *extra])
    if target == "fmt":
        rc = _run([str(VENV_RUFF), "format", "src", "tests", "tools", *extra])
        if rc != 0:
            return rc
        return _run([str(VENV_RUFF), "check", "--fix", "src", "tests", "tools"])
    if target == "sim":
        return _run([str(VENV_UDOM), "--sim", *extra])
    if target == "spike-agy":
        return _run([str(VENV_PY), "tools/spike_agy.py", *extra])
    if target == "review-ui":
        return _run([str(VENV_PY), "tools/review_ui.py", *extra])
    raise ValueError(f"Unknown target: {target}")


TARGETS = (
    "setup",
    "update",
    "local-ai",
    "bench-local",
    "play",
    "test",
    "test-changed",
    "push",
    "lint",
    "fmt",
    "sim",
    "spike-agy",
    "review-ui",
)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``python3 tools/dev.py <target> [args...]``."""
    parser = argparse.ArgumentParser(
        prog="dev.py",
        description="Run Unwritten Domains dev tasks (mirrors Makefile).",
    )
    parser.add_argument("target", choices=TARGETS, help="Task target to run.")
    parser.add_argument("args", nargs=argparse.REMAINDER, help="Extra arguments forwarded.")
    ns = parser.parse_args(argv)
    extra = ns.args[1:] if ns.args and ns.args[0] == "--" else ns.args
    return run_target(ns.target, extra)


if __name__ == "__main__":
    raise SystemExit(main())
