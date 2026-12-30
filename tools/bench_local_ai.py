#!/usr/bin/env python3
"""Benchmark cold-start vs warm structured inference on a local Ollama model."""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections.abc import Sequence

from udom.ai.ollama_backend import (
    DEFAULT_LOCAL_HOST,
    OllamaBackend,
    check_ollama_health,
    format_local_model_id,
    pick_default_local_model,
)
from udom.ai.provider import AIRequest
from udom.config import DEFAULT_LOCAL_MODEL

_GM_PROMPT = (
    "You are the Game Master of a terminal roguelike. "
    "Respond strictly as JSON matching the schema with a short reply.\n"
    "Context: Player(hp=80%, floor=1, biome=stone crypt). Nearby: Goblin.\n"
    "Player asks: What do I see?"
)
_FLAVOR_PROMPT = (
    "Write one atmospheric sensory sentence about a damp stone corridor with flickering torches. "
    "Respond strictly as JSON matching the schema."
)


async def _run_bench(host: str, model_tag: str, runs: int) -> int:
    backend = OllamaBackend(host=host, default_model=model_tag, timeout_s=60.0)
    model_id = format_local_model_id(model_tag)
    cases = (
        ("gm_chat", "gm", _GM_PROMPT),
        ("flavor", "flavor", _FLAVOR_PROMPT),
    )
    for label, role, prompt in cases:
        req = AIRequest(
            role=role,
            kind=label,
            schema_id=label,
            prompt=prompt,
            model=model_id,
            max_latency_s=60.0,
        )
        t0 = time.monotonic()
        cold = await backend.generate(req)
        cold_ms = (time.monotonic() - t0) * 1000.0
        if cold.error or cold.data is None:
            print(f"[{label}] cold FAILED ({cold_ms:.0f} ms): {cold.error}", file=sys.stderr)
            return 1
        warm_ms_list: list[float] = []
        tok_s_list: list[float] = []
        for _ in range(max(1, runs)):
            tw = time.monotonic()
            res = await backend.generate(req)
            dt_s = max(1e-6, time.monotonic() - tw)
            if res.error or res.data is None:
                print(f"[{label}] warm FAILED ({dt_s * 1000:.0f} ms): {res.error}", file=sys.stderr)
                return 1
            warm_ms_list.append(dt_s * 1000.0)
            out_tok = int((res.usage or {}).get("output_tokens") or 0)
            if out_tok > 0:
                tok_s_list.append(out_tok / dt_s)
        avg_warm = sum(warm_ms_list) / len(warm_ms_list)
        tok_txt = f", {sum(tok_s_list) / len(tok_s_list):.1f} tok/s" if tok_s_list else ""
        print(
            f"[{label}] model={model_tag} cold={cold_ms:.0f}ms "
            f"warm_avg={avg_warm:.0f}ms ({len(warm_ms_list)} runs{tok_txt})"
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark local Ollama latency for udom.")
    parser.add_argument("--host", default=DEFAULT_LOCAL_HOST, help="Ollama server URL.")
    parser.add_argument("--model", default=DEFAULT_LOCAL_MODEL, help="Ollama model to benchmark.")
    parser.add_argument("--runs", type=int, default=3, help="Warm inference iterations.")
    args = parser.parse_args(argv)

    ok, pulled, err = check_ollama_health(args.host, timeout_s=2.0)
    if not ok:
        print(f"Ollama unreachable at {args.host}: {err}", file=sys.stderr)
        return 1
    if not pulled:
        print(
            f"Ollama is running at {args.host} but no models are pulled. "
            f"Run: ollama pull {args.model}",
            file=sys.stderr,
        )
        return 1
    chosen = pick_default_local_model(pulled, args.model)
    print(f"Ollama online at {args.host} | pulled={pulled} | using={chosen}")
    return asyncio.run(_run_bench(args.host, chosen, args.runs))


if __name__ == "__main__":
    raise SystemExit(main())
