"""Bubblewrap (``bwrap``) sandbox launcher with rlimits, timeouts, and crash recovery."""

from __future__ import annotations

import os
import select
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from udom.sandbox.protocol import RPCRequest, RPCResponse, decode_response, encode_request

DEFAULT_BWRAP_PATH = "/usr/bin/bwrap"
DEFAULT_PYTHON_PATH = "/usr/bin/python3"


class SandboxError(RuntimeError):
    """Base error for sandbox failures."""


class SandboxTimeoutError(SandboxError):
    """Raised when a sandboxed worker call exceeds its deadline."""


class BwrapUnavailableError(SandboxError):
    """Raised when ``bwrap`` is missing or cannot create namespaces (fail closed)."""


@dataclass(frozen=True)
class BwrapConfig:
    """Configuration for a persistent sandbox worker."""

    bwrap_path: str = DEFAULT_BWRAP_PATH
    python_path: str = DEFAULT_PYTHON_PATH
    call_timeout_s: float = 0.2
    startup_timeout_s: float = 2.0
    max_stderr_bytes: int = 8192


def build_bwrap_cmd(
    runtime_dir: Path,
    rules_dir: Path,
    *,
    bwrap_path: str = DEFAULT_BWRAP_PATH,
    python_path: str = DEFAULT_PYTHON_PATH,
    worker_script: str = "worker.py",
) -> list[str]:
    """Build the verified SteamOS merged-``/usr`` bubblewrap command line."""
    return [
        bwrap_path,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/bin",
        "/sbin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib",
        "/lib64",
        "--ro-bind",
        str(runtime_dir),
        "/opt/udom",
        "--ro-bind",
        str(rules_dir),
        "/rules",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/tmp",
        python_path,
        "-I",
        "-S",
        f"/opt/udom/{worker_script}",
        "/rules",
    ]


def is_bwrap_available(
    bwrap_path: str = DEFAULT_BWRAP_PATH,
    python_path: str = DEFAULT_PYTHON_PATH,
) -> tuple[bool, str]:
    """Probe whether unprivileged ``bwrap --unshare-all`` actually works on this host."""
    if not os.path.isfile(bwrap_path) or not os.access(bwrap_path, os.X_OK):
        return False, f"bwrap binary not found or not executable: {bwrap_path}"
    cmd = [
        bwrap_path,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/bin",
        "/sbin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib",
        "/lib64",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/tmp",
        python_path,
        "-I",
        "-S",
        "-c",
        "print('ok')",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0 or proc.stdout.strip() != "ok":
        detail = (proc.stderr or proc.stdout).strip()[:200]
        return False, f"bwrap probe failed (rc={proc.returncode}): {detail}"
    return True, "ok"


def stage_runtime_dir(target: Path) -> Path:
    """Copy the standalone ``udom_api.py`` and ``worker.py`` into ``target``."""
    target.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parent.parent
    api_src = root / "rules" / "api.py"
    worker_src = root / "sandbox" / "worker.py"
    shutil.copy2(api_src, target / "udom_api.py")
    shutil.copy2(worker_src, target / "worker.py")
    return target


class BwrapLauncher:
    """Manages a persistent ``bwrap`` worker subprocess for one ruleset directory."""

    def __init__(self, rules_dir: Path, config: BwrapConfig | None = None) -> None:
        self.rules_dir = Path(rules_dir).resolve()
        self.config = config or BwrapConfig()
        self._tmpdir = Path(tempfile.mkdtemp(prefix="udom_sbx_"))
        self._runtime_dir = stage_runtime_dir(self._tmpdir / "runtime")
        self._proc: subprocess.Popen[bytes] | None = None
        self._next_id = 1
        self._closed = False
        self._start()

    def _start(self) -> None:
        if self._closed:
            raise SandboxError("BwrapLauncher is closed.")
        cmd = build_bwrap_cmd(
            self._runtime_dir,
            self.rules_dir,
            bwrap_path=self.config.bwrap_path,
            python_path=self.config.python_path,
        )
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise BwrapUnavailableError(f"Failed to launch bwrap: {exc}") from exc

        # Wait for startup readiness with startup timeout.
        try:
            resp = self._exchange("ping", {}, 0, timeout_s=self.config.startup_timeout_s)
            if not resp.ok or resp.result != "pong":
                raise SandboxError(f"Worker startup ping failed: {resp.error or resp.result}")
        except Exception:
            self._kill()
            raise

    def _read_stderr_bounded(self) -> str:
        if self._proc is None or self._proc.stderr is None:
            return ""
        chunks: list[bytes] = []
        total = 0
        fd = self._proc.stderr.fileno()
        while total < self.config.max_stderr_bytes:
            ready, _, _ = select.select([fd], [], [], 0.0)
            if not ready:
                break
            chunk = os.read(fd, min(1024, self.config.max_stderr_bytes - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace").strip()

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def _exchange(
        self,
        fn: str,
        args: dict[str, Any],
        seed: int,
        *,
        timeout_s: float,
    ) -> RPCResponse:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.stdout is None:
            raise SandboxError("Worker process is not running.")
        rid = self._next_id
        self._next_id += 1
        req = RPCRequest(id=rid, fn=fn, args=args, seed=seed)
        payload = encode_request(req).encode("utf-8")
        try:
            proc.stdin.write(payload)
            proc.stdin.flush()
        except BrokenPipeError as exc:
            stderr = self._read_stderr_bounded()
            raise SandboxError(f"Worker pipe broken: {stderr}") from exc

        stdout_fd = proc.stdout.fileno()
        ready, _, _ = select.select([stdout_fd], [], [], timeout_s)
        if not ready:
            raise SandboxTimeoutError(f"Sandbox call {fn!r} timed out after {timeout_s:.3f}s")

        buf = bytearray()
        while True:
            chunk = os.read(stdout_fd, 65536)
            if not chunk:
                stderr = self._read_stderr_bounded()
                rc = proc.poll()
                raise SandboxError(f"Worker exited unexpectedly (rc={rc}): {stderr}")
            nl = chunk.find(b"\n")
            if nl != -1:
                buf.extend(chunk[: nl + 1])
                break
            buf.extend(chunk)
            if len(buf) > 16 * 1024 * 1024:
                raise SandboxError("Worker response exceeded 16 MiB limit.")
            more, _, _ = select.select([stdout_fd], [], [], timeout_s)
            if not more:
                raise SandboxTimeoutError(f"Sandbox call {fn!r} stalled mid-response")

        resp = decode_response(buf.decode("utf-8"))
        if resp.id != rid:
            raise SandboxError(f"RPC id mismatch: expected {rid}, got {resp.id}")
        return resp

    def call(
        self,
        fn: str,
        args: dict[str, Any] | None = None,
        seed: int = 0,
        *,
        timeout_s: float | None = None,
    ) -> Any:
        """Invoke ``fn`` inside the sandbox, killing and restarting on timeout/crash."""
        if self._closed:
            raise SandboxError("BwrapLauncher is closed.")
        if self._proc is None or self._proc.poll() is not None:
            self._kill()
            self._start()
        deadline = self.config.call_timeout_s if timeout_s is None else timeout_s
        try:
            resp = self._exchange(fn, args or {}, seed, timeout_s=deadline)
        except SandboxTimeoutError:
            self._kill()
            self._start()
            raise
        except SandboxError:
            self._kill()
            self._start()
            raise

        if not resp.ok:
            raise SandboxError(resp.error or "Unknown worker error")
        return resp.result

    def close(self) -> None:
        """Terminate the worker subprocess and remove the staged temp runtime dir."""
        if self._closed:
            return
        self._closed = True
        self._kill()
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def __enter__(self) -> BwrapLauncher:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
