# Spike M0.6 — `bwrap` sandbox on SteamOS

> **Superseded in part by D-27** ([DECISIONS.md](../DECISIONS.md)): World Laws are now declarative JSON, and the `bwrap` sandbox and AST gate were removed. Mentions of them below are historical.

Date: 2026-12-26 · Host: SteamOS (`VERSION_CODENAME=holo`), Python 3.14.6, bubblewrap 0.12.0, unprivileged user (`uid=1000`).

Script: `tools/spike_sandbox.py` (since removed).

## Summary

- **Works unprivileged on SteamOS:** **YES** (`uid=1000`, exit code `0`).
  - Note: when invoked *inside* the agent's own terminal sandbox, nested `bwrap --unshare-all` fails with `bwrap: Creating new namespace failed: Function not implemented`. Running directly on SteamOS succeeds cleanly.
- **Startup latency** (spawn + first ping RPC): **62.56 ms**.
- **Round-trip NDJSON latency** (200 sequential `ping` calls):
  - **p50:** `0.045 ms`
  - **p99:** `0.177 ms`
  - **max:** `0.387 ms`
  - Far below the M2 target of `< 20 ms` median turn latency.

## Exact `bwrap` command line

SteamOS uses merged-`/usr` symlinks (`/bin -> /usr/bin`, `/sbin -> /usr/bin`, `/lib -> /usr/lib`, `/lib64 -> /usr/lib`). The verified launch command is:

```text
/usr/bin/bwrap
  --unshare-all --die-with-parent --new-session --clearenv
  --ro-bind /usr /usr
  --symlink usr/bin /bin
  --symlink usr/bin /sbin
  --symlink usr/lib /lib
  --symlink usr/lib /lib64
  --ro-bind <worker_dir> /opt/udom
  --ro-bind <rules_dir> /rules
  --proc /proc --dev /dev --tmpfs /tmp
  --chdir /tmp
  /usr/bin/python3 -I -S /opt/udom/worker_spike.py
```

`python3 -I -S` starts cleanly and imports stdlib modules (`json`, `os`, `resource`, `signal`, `socket`, `sys`) as well as `/rules/dummy_rule.py`.

## Isolation probe results

| Probe | Blocked? | Observed result |
|---|---|---|
| TCP socket (`1.1.1.1:443`) | ✅ yes | `OSError: [Errno 101] Network is unreachable` |
| UDP socket (`1.1.1.1:53`) | ✅ yes | `OSError: [Errno 101] Network is unreachable` |
| Write `/rules/pwn.txt` | ✅ yes | `OSError: [Errno 30] Read-only file system` |
| Write `/tmp/pwn.txt` (non-empty, `RLIMIT_FSIZE=0`) | ✅ yes | `OSError: [Errno 27] File too large` |
| List `/home/deck` | ✅ yes | `FileNotFoundError: [Errno 2] No such file or directory` |
| Read `/etc/passwd` | ✅ yes | `FileNotFoundError: [Errno 2] No such file or directory` |
| Environment (`--clearenv`) | note | Only `["PWD", "LC_CTYPE"]` present (no host env vars leaked; `PWD` comes from `--chdir /tmp`, `LC_CTYPE` is set by Python) |
| Infinite loop (`200 ms` timeout) | ✅ yes | Timed out at `200.24 ms`, killed, and restarted worker answered cleanly (`ok: true, result: 41`) |

## rlimit findings

| Limit | Applied value | Status | Notes |
|---|---|---|---|
| `RLIMIT_CPU` | `(5, 5)` | ok | Applied cleanly inside worker |
| `RLIMIT_AS` | `(536870912, 536870912)` (512 MiB) | ok | Applied cleanly inside worker |
| `RLIMIT_FSIZE` | `(0, 0)` | ok | Raises `OSError: [Errno 27] File too large` both with and without ignoring `SIGXFSZ` (Python ignores `SIGXFSZ` by default, exit code `1` with traceback when uncaught) |
| `RLIMIT_NOFILE` | `(32, 32)` | ok | Applied cleanly inside worker |
| `RLIMIT_NPROC` | before: `[59067, 59067]`; tested `(16, 16)` | caveat | `setrlimit(RLIMIT_NPROC, (16, 16))` returned ok, yet a single `os.fork()` still succeeded (`fork_after_16: succeeded`). In M2.4, do **not** assume `RLIMIT_NPROC=16` alone blocks `os.fork()` — verify `RLIMIT_NPROC=0` and/or enforce fork protection via AST gate + seccomp/parent timeout + `bwrap --die-with-parent`. |

## Design inputs for M2

1. Use the exact merged-`/usr` symlink set above in `udom.sandbox.bwrap`.
2. Pass `python3 -I -S` for fast, isolated startup (~63 ms) and persistent NDJSON IPC (~0.045 ms p50).
3. Keep `SIGXFSZ` ignored explicitly (defensive) and apply `RLIMIT_CPU`, `RLIMIT_AS`, `RLIMIT_FSIZE=0`, and `RLIMIT_NOFILE=32` in the worker before loading `/rules`.
4. Add explicit `os.fork()` / fork-bomb test in M2.4 using `RLIMIT_NPROC=0` (or verify exact effective limit) and parent-side timeout kill.
5. In CI/agent sandboxes where nested user namespaces are disallowed, mock/skip live bwrap tests explicitly while keeping the **fail-closed** runtime policy (M2.8).
