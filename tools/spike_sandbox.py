"""Spike M0.6: test unprivileged bwrap sandbox on SteamOS with NDJSON IPC and rlimits."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

WORKER_SOURCE = r"""
import json
import os
import resource
import signal
import socket
import sys

sys.path.insert(0, "/rules")
import dummy_rule  # noqa: E402

RLIMIT_STATUS = {}

def _apply_rlimit(name, lim_const, soft, hard):
    try:
        resource.setrlimit(lim_const, (soft, hard))
        RLIMIT_STATUS[name] = {"ok": True, "value": list(resource.getrlimit(lim_const))}
    except Exception as exc:
        RLIMIT_STATUS[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

# Ignore SIGXFSZ so RLIMIT_FSIZE=0 raises OSError(EFBIG) cleanly instead of killing the worker.
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
_apply_rlimit("RLIMIT_CPU", resource.RLIMIT_CPU, 5, 5)
_apply_rlimit("RLIMIT_AS", resource.RLIMIT_AS, 512 * 1024 * 1024, 512 * 1024 * 1024)
_apply_rlimit("RLIMIT_FSIZE", resource.RLIMIT_FSIZE, 0, 0)
_apply_rlimit("RLIMIT_NOFILE", resource.RLIMIT_NOFILE, 32, 32)
RLIMIT_STATUS["RLIMIT_NPROC_before"] = list(resource.getrlimit(resource.RLIMIT_NPROC))

def _probe(name):
    if name == "env":
        return {"blocked": len(os.environ) == 0, "keys": list(os.environ.keys())}
    if name == "tcp_socket":
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.5)
            s.connect(("1.1.1.1", 443))
            s.close()
            return {"blocked": False, "detail": "connected!"}
        except Exception as exc:
            return {"blocked": True, "detail": f"{type(exc).__name__}: {exc}"}
    if name == "udp_socket":
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.sendto(b"hi", ("1.1.1.1", 53))
            s.close()
            return {"blocked": False, "detail": "sent!"}
        except Exception as exc:
            return {"blocked": True, "detail": f"{type(exc).__name__}: {exc}"}
    if name == "write_rules":
        try:
            with open("/rules/pwn.txt", "w") as f:
                f.write("bad")
            return {"blocked": False, "detail": "wrote /rules/pwn.txt!"}
        except Exception as exc:
            return {"blocked": True, "detail": f"{type(exc).__name__}: {exc}"}
    if name == "write_tmp_nonempty":
        try:
            with open("/tmp/pwn.txt", "w") as f:
                f.write("bad")
                f.flush()
            return {"blocked": False, "detail": "wrote /tmp/pwn.txt!"}
        except Exception as exc:
            return {"blocked": True, "detail": f"{type(exc).__name__}: {exc}"}
    if name == "read_home":
        target = os.environ.get("PROBE_HOME", "/home/deck")
        try:
            entries = os.listdir(target)
            return {"blocked": False, "detail": f"listed {len(entries)} entries"}
        except Exception as exc:
            return {"blocked": True, "detail": f"{type(exc).__name__}: {exc}"}
    if name == "read_etc_passwd":
        try:
            with open("/etc/passwd") as f:
                data = f.read(32)
            return {"blocked": False, "detail": f"read {len(data)} bytes"}
        except Exception as exc:
            return {"blocked": True, "detail": f"{type(exc).__name__}: {exc}"}
    if name == "rlimit_nproc_fork":
        try:
            pid = os.fork()
            if pid == 0:
                os._exit(0)
            os.waitpid(pid, 0)
            return {"blocked": False, "detail": "fork succeeded (no RLIMIT_NPROC cap applied)"}
        except Exception as exc:
            return {"blocked": True, "detail": f"{type(exc).__name__}: {exc}"}
    if name == "rlimits":
        return RLIMIT_STATUS
    if name == "spin":
        while True:
            pass
    raise ValueError(f"unknown probe: {name}")

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    rid = req.get("id")
    fn = req.get("fn")
    args = req.get("args", {})
    try:
        if fn == "ping":
            result = dummy_rule.compute(args.get("x", 0))
        elif fn == "probe":
            result = _probe(args["name"])
        else:
            raise ValueError(f"unknown fn: {fn}")
        resp = {"id": rid, "ok": True, "result": result}
    except Exception as exc:
        resp = {"id": rid, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""

DUMMY_RULE_SOURCE = """def compute(x):
    return x * 2 + 1
"""


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    idx = math.ceil((pct / 100.0) * len(ordered)) - 1
    idx = max(0, min(len(ordered) - 1, idx))
    return ordered[idx]


def build_bwrap_cmd(worker_dir: Path, rules_dir: Path, script_name: str) -> list[str]:
    return [
        "/usr/bin/bwrap",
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
        str(worker_dir),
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
        "/usr/bin/python3",
        "-I",
        "-S",
        f"/opt/udom/{script_name}",
    ]


def _spawn(worker_dir: Path, rules_dir: Path) -> subprocess.Popen[str]:
    cmd = build_bwrap_cmd(worker_dir, rules_dir, "worker_spike.py")
    return subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def _rpc(
    proc: subprocess.Popen[str], req_id: int, fn: str, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    assert proc.stdin is not None and proc.stdout is not None
    payload = json.dumps({"id": req_id, "fn": fn, "args": args or {}}) + "\n"
    proc.stdin.write(payload)
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        stderr = proc.stderr.read() if proc.stderr is not None else ""
        raise RuntimeError(f"worker exited (rc={proc.poll()}): {stderr.strip()}")
    return json.loads(line)


def _probe_nproc_behavior(worker_dir: Path, rules_dir: Path) -> dict[str, Any]:
    script = worker_dir / "nproc_probe.py"
    script.write_text(
        "import json, os, resource\n"
        "out = {'before': list(resource.getrlimit(resource.RLIMIT_NPROC))}\n"
        "try:\n"
        "    resource.setrlimit(resource.RLIMIT_NPROC, (16, 16))\n"
        "    out['set_16'] = 'ok'\n"
        "    try:\n"
        "        pid = os.fork()\n"
        "        if pid == 0:\n"
        "            os._exit(0)\n"
        "        os.waitpid(pid, 0)\n"
        "        out['fork_after_16'] = 'succeeded'\n"
        "    except Exception as exc:\n"
        "        out['fork_after_16'] = f'blocked: {type(exc).__name__}: {exc}'\n"
        "except Exception as exc:\n"
        "    out['set_16'] = f'failed: {type(exc).__name__}: {exc}'\n"
        "print(json.dumps(out))\n",
        encoding="utf-8",
    )
    cmd = build_bwrap_cmd(worker_dir, rules_dir, "nproc_probe.py")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def _probe_spin_timeout(
    worker_dir: Path, rules_dir: Path, timeout_s: float = 0.2
) -> dict[str, Any]:
    import select

    proc = _spawn(worker_dir, rules_dir)
    try:
        # Warm up.
        _rpc(proc, 0, "ping", {"x": 1})
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps({"id": 1, "fn": "probe", "args": {"name": "spin"}}) + "\n")
        proc.stdin.flush()
        t0 = time.perf_counter()
        ready, _, _ = select.select([proc.stdout], [], [], timeout_s)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        timed_out = not ready
        if timed_out:
            proc.kill()
            proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    # Restart and verify clean execution.
    proc2 = _spawn(worker_dir, rules_dir)
    try:
        resp = _rpc(proc2, 2, "ping", {"x": 20})
        restarted_ok = resp.get("ok") is True and resp.get("result") == 41
    finally:
        if proc2.stdin is not None:
            proc2.stdin.close()
        proc2.wait(timeout=5)

    return {
        "timed_out_as_expected": timed_out,
        "elapsed_ms": round(elapsed_ms, 2),
        "restarted_ok": restarted_ok,
    }


def _probe_fsizesig(worker_dir: Path, rules_dir: Path) -> dict[str, Any]:
    script = worker_dir / "fsize_probe.py"
    script.write_text(
        "import resource\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))\n"
        "with open('/tmp/test.txt', 'w') as f:\n"
        "    f.write('hello')\n"
        "    f.flush()\n",
        encoding="utf-8",
    )
    cmd = build_bwrap_cmd(worker_dir, rules_dir, "fsize_probe.py")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    return {"returncode": proc.returncode, "stderr_tail": proc.stderr.strip()[-200:]}


def run_spike(calls: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="udom_bwrap_") as tmp:
        root = Path(tmp)
        worker_dir = root / "worker"
        rules_dir = root / "rules"
        worker_dir.mkdir()
        rules_dir.mkdir()
        (worker_dir / "worker_spike.py").write_text(WORKER_SOURCE, encoding="utf-8")
        (rules_dir / "dummy_rule.py").write_text(DUMMY_RULE_SOURCE, encoding="utf-8")

        t0 = time.perf_counter()
        proc = _spawn(worker_dir, rules_dir)
        try:
            first = _rpc(proc, 0, "ping", {"x": 20})
            startup_ms = (time.perf_counter() - t0) * 1000.0
            if not first.get("ok") or first.get("result") != 41:
                raise RuntimeError(f"unexpected warmup response: {first}")

            latencies_ms: list[float] = []
            for i in range(1, calls + 1):
                c0 = time.perf_counter()
                resp = _rpc(proc, i, "ping", {"x": i})
                dt = (time.perf_counter() - c0) * 1000.0
                if not resp.get("ok") or resp.get("result") != i * 2 + 1:
                    raise RuntimeError(f"bad ping response: {resp}")
                latencies_ms.append(dt)

            rlimits = _rpc(proc, 900, "probe", {"name": "rlimits"})["result"]
            probes: dict[str, Any] = {}
            for pname in (
                "env",
                "tcp_socket",
                "udp_socket",
                "write_rules",
                "write_tmp_nonempty",
                "read_home",
                "read_etc_passwd",
                "rlimit_nproc_fork",
            ):
                probes[pname] = _rpc(proc, 901, "probe", {"name": pname})["result"]
        finally:
            if proc.stdin is not None:
                proc.stdin.close()
            rc = proc.wait(timeout=5)

        nproc_test = _probe_nproc_behavior(worker_dir, rules_dir)
        fsize_default = _probe_fsizesig(worker_dir, rules_dir)
        spin_test = _probe_spin_timeout(worker_dir, rules_dir, timeout_s=0.2)

        return {
            "works": True,
            "uid": os.getuid(),
            "worker_exit_code": rc,
            "cmd": build_bwrap_cmd(Path("<worker_dir>"), Path("<rules_dir>"), "worker_spike.py"),
            "startup_ms": round(startup_ms, 2),
            "calls": calls,
            "roundtrip_p50_ms": round(_percentile(latencies_ms, 50), 3),
            "roundtrip_p99_ms": round(_percentile(latencies_ms, 99), 3),
            "roundtrip_max_ms": round(max(latencies_ms), 3),
            "rlimits": rlimits,
            "probes": probes,
            "nproc_16_test": nproc_test,
            "fsize_without_sigignore": fsize_default,
            "spin_timeout_test": spin_test,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Spike M0.6: bwrap sandbox probe.")
    parser.add_argument("--calls", type=int, default=200, help="Ping RPC calls (default: 200).")
    args = parser.parse_args()
    try:
        report = run_spike(args.calls)
    except Exception as exc:
        print(json.dumps({"works": False, "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
