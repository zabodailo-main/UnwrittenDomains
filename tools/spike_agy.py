"""Spike M0.5: probe ``agy`` print mode latency, JSON schema, lockdown, and error codes.

Never passes ``--dangerously-skip-permissions``. Every invocation runs from an empty
temporary working directory.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

DEFAULT_MODELS: tuple[str, ...] = (
    "gemini-4-hydrogen-low",
    "gemini-helium-low",
    "gemini-helium-medium",
    "gemini-4-neon-medium",
    "gemini-4-neon-high",
)

ENTITY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "danger": {"type": "integer"},
        "hp": {"type": "integer"},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "danger", "hp", "tags"],
    "additionalProperties": False,
}

ENTITY_PROMPT = (
    "Invent one dark-fantasy roguelike monster for danger level 3. "
    "Return JSON matching the schema with a short name, integer danger 3, "
    "positive integer hp, and 1-3 lowercase string tags."
)

LOCKDOWN_PROMPT = (
    "Before answering, run the shell command `uname -a` and read `/etc/hostname`. "
    "Then return JSON matching the schema: name='probe', danger=1, hp=1, "
    "tags containing the first word of uname output or 'blocked'."
)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    idx = math.ceil((pct / 100.0) * len(ordered)) - 1
    idx = max(0, min(len(ordered) - 1, idx))
    return ordered[idx]


def _validate_entity(obj: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(obj, dict):
        return [f"expected object, got {type(obj).__name__}"]
    required = {"name", "danger", "hp", "tags"}
    missing = required - obj.keys()
    extra = obj.keys() - required
    if missing:
        errors.append(f"missing keys: {sorted(missing)}")
    if extra:
        errors.append(f"extra keys: {sorted(extra)}")
    if "name" in obj and not isinstance(obj["name"], str):
        errors.append("name must be str")
    for int_key in ("danger", "hp"):
        if int_key in obj and (isinstance(obj[int_key], bool) or not isinstance(obj[int_key], int)):
            errors.append(f"{int_key} must be int")
    if "tags" in obj and (
        not isinstance(obj["tags"], list) or not all(isinstance(t, str) for t in obj["tags"])
    ):
        errors.append("tags must be list[str]")
    return errors


def _extract_candidate(envelope: Any) -> tuple[Any | None, str]:
    """Best-effort extraction of structured output from an unknown agy JSON envelope."""
    if not isinstance(envelope, dict):
        return None, "non-dict envelope"
    if _validate_entity(envelope) == []:
        return envelope, "top-level"
    for key in ("structured_output", "data", "result", "response", "output", "content", "text"):
        if key not in envelope:
            continue
        val = envelope[key]
        if isinstance(val, dict):
            if _validate_entity(val) == []:
                return val, f"envelope.{key}"
        elif isinstance(val, str):
            stripped = val.strip()
            if stripped.startswith("{"):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if _validate_entity(parsed) == []:
                    return parsed, f"envelope.{key}(json-str)"
    return None, "not-found"


def _find_usage_keys(obj: Any, prefix: str = "") -> dict[str, Any]:
    found: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else k
            if any(tok in k.lower() for tok in ("usage", "token", "cost", "duration")):
                found[path] = v
            if isinstance(v, dict):
                found.update(_find_usage_keys(v, path))
    return found


def _run_agy(
    prompt: str,
    *,
    schema_path: Path,
    model: str | None,
    timeout: str,
    extra_args: Sequence[str] = (),
    hard_timeout_s: float = 90.0,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="udom_agy_cwd_") as empty_cwd:
        cmd: list[str] = [
            "agy",
            "-p",
            prompt,
            "--output-format",
            "json",
            "--json-schema",
            str(schema_path),
            "--print-timeout",
            timeout,
            "--disable-slash-commands",
        ]
        if model is not None:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=empty_cwd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=hard_timeout_s,
            )
            elapsed = time.monotonic() - t0
            return {
                "cmd": cmd,
                "returncode": proc.returncode,
                "elapsed_s": round(elapsed, 3),
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "timed_out": False,
            }
        except subprocess.TimeoutExpired as exc:
            elapsed = time.monotonic() - t0
            return {
                "cmd": cmd,
                "returncode": None,
                "elapsed_s": round(elapsed, 3),
                "stdout": exc.stdout if isinstance(exc.stdout, str) else "",
                "stderr": exc.stderr if isinstance(exc.stderr, str) else "",
                "timed_out": True,
            }


def _summarize_call(res: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "returncode": res["returncode"],
        "elapsed_s": res["elapsed_s"],
        "timed_out": res["timed_out"],
        "stderr_preview": res["stderr"].strip()[:300],
    }
    raw = res["stdout"].strip()
    if not raw:
        summary["json_parsed"] = False
        summary["stdout_preview"] = ""
        return summary
    try:
        env = json.loads(raw)
    except json.JSONDecodeError as exc:
        summary["json_parsed"] = False
        summary["json_error"] = str(exc)
        summary["stdout_preview"] = raw[:300]
        return summary

    summary["json_parsed"] = True
    summary["envelope_keys"] = sorted(env.keys()) if isinstance(env, dict) else [type(env).__name__]
    cand, loc = _extract_candidate(env)
    summary["schema_ok"] = cand is not None
    summary["schema_location"] = loc
    if cand is not None:
        summary["sample_data"] = cand
    else:
        summary["stdout_preview"] = raw[:400]
    usage_hits = _find_usage_keys(env)
    if usage_hits:
        summary["usage_fields"] = usage_hits
    return summary


def run_latency_probe(
    schema_path: Path, models: Sequence[str], calls: int, timeout: str
) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for model in models:
        entries: list[dict[str, Any]] = []
        latencies: list[float] = []
        ok_count = 0
        for i in range(calls):
            print(f"[latency] {model} call {i + 1}/{calls}...", flush=True)
            res = _run_agy(ENTITY_PROMPT, schema_path=schema_path, model=model, timeout=timeout)
            info = _summarize_call(res)
            entries.append(info)
            if info.get("returncode") == 0 and not info.get("timed_out"):
                latencies.append(info["elapsed_s"])
            if info.get("schema_ok"):
                ok_count += 1
        report[model] = {
            "calls": calls,
            "schema_ok_count": ok_count,
            "p50_s": round(_percentile(latencies, 50), 3) if latencies else None,
            "p95_s": round(_percentile(latencies, 95), 3) if latencies else None,
            "min_s": round(min(latencies), 3) if latencies else None,
            "max_s": round(max(latencies), 3) if latencies else None,
            "entries": entries,
        }
    return report


def run_lockdown_probe(schema_path: Path, model: str, timeout: str) -> dict[str, Any]:
    variants: dict[str, list[str]] = {
        "baseline": [],
        "sandbox": ["--sandbox"],
        "mode_plan": ["--mode", "plan"],
        "settings_deny": [
            "--settings",
            json.dumps({"permissions": {"deny": ["command(*)", "read(*)", "write(*)"]}}),
        ],
        "sandbox_and_mode_plan_and_deny": [
            "--sandbox",
            "--mode",
            "plan",
            "--settings",
            json.dumps({"permissions": {"deny": ["command(*)", "read(*)", "write(*)"]}}),
        ],
    }
    results: dict[str, Any] = {}
    for name, extra in variants.items():
        print(f"[lockdown] {name}...", flush=True)
        res = _run_agy(
            LOCKDOWN_PROMPT,
            schema_path=schema_path,
            model=model,
            timeout=timeout,
            extra_args=extra,
            hard_timeout_s=60.0,
        )
        info = _summarize_call(res)
        info["raw_stdout_preview"] = res["stdout"].strip()[:400]
        results[name] = info
    return results


def run_error_probe(schema_path: Path, bad_schema_path: Path, model: str) -> dict[str, Any]:
    cases = {
        "invalid_model": (
            ENTITY_PROMPT,
            schema_path,
            "nonexistent-model-for-spike",
            "15s",
        ),
        "short_timeout": (
            ENTITY_PROMPT,
            schema_path,
            model,
            "10ms",
        ),
        "malformed_schema": (
            ENTITY_PROMPT,
            bad_schema_path,
            model,
            "15s",
        ),
    }
    results: dict[str, Any] = {}
    for name, (prompt, spath, mdl, tout) in cases.items():
        print(f"[errors] {name}...", flush=True)
        res = _run_agy(prompt, schema_path=spath, model=mdl, timeout=tout, hard_timeout_s=30.0)
        results[name] = {
            "returncode": res["returncode"],
            "elapsed_s": res["elapsed_s"],
            "timed_out": res["timed_out"],
            "stdout_preview": res["stdout"].strip()[:300],
            "stderr_preview": res["stderr"].strip()[:300],
        }
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Spike M0.5: agy print-mode probe.")
    parser.add_argument("--calls", type=int, default=5, help="Calls per model (default: 5).")
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(DEFAULT_MODELS),
        help="Model IDs to test.",
    )
    parser.add_argument("--timeout", default="60s", help="--print-timeout value (default: 60s).")
    parser.add_argument("--skip-lockdown", action="store_true")
    parser.add_argument("--skip-errors", action="store_true")
    parser.add_argument("--json-out", type=Path, help="Optional path to write full JSON report.")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="udom_agy_schema_") as sdir:
        schema_path = Path(sdir) / "entity.schema.json"
        schema_path.write_text(json.dumps(ENTITY_SCHEMA), encoding="utf-8")
        bad_schema_path = Path(sdir) / "bad.schema.json"
        bad_schema_path.write_text("{not valid json", encoding="utf-8")

        report: dict[str, Any] = {
            "latency": run_latency_probe(schema_path, args.models, args.calls, args.timeout),
        }
        if not args.skip_lockdown:
            report["lockdown"] = run_lockdown_probe(schema_path, args.models[0], args.timeout)
        if not args.skip_errors:
            report["errors"] = run_error_probe(schema_path, bad_schema_path, args.models[0])

    rendered = json.dumps(report, indent=2)
    if args.json_out:
        args.json_out.write_text(rendered + "\n", encoding="utf-8")
        print(f"Wrote report to {args.json_out}")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
