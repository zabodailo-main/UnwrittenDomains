"""Offline unit tests and real in-sandbox escape tests for BwrapLauncher."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.sandbox.bwrap import (
    BwrapConfig,
    BwrapLauncher,
    SandboxError,
    SandboxTimeoutError,
    build_bwrap_cmd,
    is_bwrap_available,
)

BWRAP_OK, BWRAP_REASON = is_bwrap_available()


def _write_evil_ruleset(tmp_path: Path, body: str) -> Path:
    rdir = tmp_path / "evil_rules"
    rdir.mkdir()
    (rdir / "core.py").write_text(
        "import os\nimport socket\n"
        "def define():\n    return {}\n"
        f"def derive(e):\n{body}\n",
        encoding="utf-8",
    )
    return rdir


def test_command_builder_flags_and_missing_bwrap() -> None:
    cmd = build_bwrap_cmd(Path("/tmp/rt"), Path("/tmp/rules"))
    for flag in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv"):
        assert flag in cmd
    assert "--ro-bind" in cmd
    assert "/usr/bin/python3" in cmd
    assert "-I" in cmd and "-S" in cmd

    ok, reason = is_bwrap_available(bwrap_path="/nonexistent/bwrap")
    assert not ok
    assert "not found" in reason


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
@pytest.mark.parametrize(
    ("name", "body", "expected_substr"),
    [
        (
            "tcp_socket",
            "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "    s.connect(('1.1.1.1', 443))\n    return {'ok': True}",
            "Network is unreachable",
        ),
        (
            "udp_socket",
            "    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
            "    s.sendto(b'x', ('1.1.1.1', 53))\n    return {'ok': True}",
            "Network is unreachable",
        ),
        (
            "write_rules",
            "    open('/rules/pwn.txt', 'w').write('bad')\n    return {'ok': True}",
            "Read-only file system",
        ),
        (
            "write_tmp",
            "    f = open('/tmp/pwn.txt', 'w')\n    f.write('bad')\n    f.flush()\n"
            "    return {'ok': True}",
            "File too large",
        ),
        (
            "read_home",
            "    os.listdir('/home/deck')\n    return {'ok': True}",
            "No such file or directory",
        ),
        (
            "read_etc_passwd",
            "    open('/etc/passwd').read()\n    return {'ok': True}",
            "No such file or directory",
        ),
        (
            "fork_bomb",
            "    os.fork()\n    return {'ok': True}",
            "Resource temporarily unavailable",
        ),
        (
            "memory_bomb",
            "    x = bytearray(700 * 1024 * 1024)\n    return {'n': len(x)}",
            "MemoryError",
        ),
    ],
)
def test_real_sandbox_blocks_escapes(
    tmp_path: Path, name: str, body: str, expected_substr: str
) -> None:
    rdir = _write_evil_ruleset(tmp_path, body)
    with BwrapLauncher(rdir, BwrapConfig(call_timeout_s=1.0)) as sbx:
        with pytest.raises(SandboxError) as exc_info:
            sbx.call("derive", {"entity": {"id": 1, "kind": "actor", "name": "x"}})
        assert expected_substr in str(exc_info.value), f"{name}: {exc_info.value}"


@pytest.mark.skipif(not BWRAP_OK, reason=f"bwrap unavailable in this env: {BWRAP_REASON}")
def test_real_sandbox_timeout_kills_and_restarts(tmp_path: Path) -> None:
    rdir = tmp_path / "spin_rules"
    rdir.mkdir()
    (rdir / "core.py").write_text(
        "def define():\n    return {}\n"
        "def derive(e):\n    while True:\n        pass\n"
        "def speed(e):\n    return 100\n",
        encoding="utf-8",
    )
    with BwrapLauncher(rdir, BwrapConfig(call_timeout_s=0.2)) as sbx:
        with pytest.raises(SandboxTimeoutError):
            sbx.call("derive", {"entity": {"id": 1, "kind": "actor", "name": "x"}})
        # Worker must have restarted cleanly and serve subsequent calls!
        assert sbx.call("speed", {"entity": {"id": 1, "kind": "actor", "name": "x"}}) == 100
