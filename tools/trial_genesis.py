"""Live Genesis trial runner: measures real agy acceptance rate for declarative JSON laws."""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from udom.ai.budget import BudgetManager
from udom.ai.cli_backend import CliBackend
from udom.gen.pipeline import run_genesis
from udom.ui.views.genesis import SEED_THEMES, GenesisConfig


async def _run_trials(count: int, max_repairs: int) -> dict:
    backend = CliBackend(max_retries=0)
    results = []
    accepted = 0
    with tempfile.TemporaryDirectory(prefix="udom_genesis_trial_") as td:
        base = Path(td)
        for i in range(count):
            theme = SEED_THEMES[i % len(SEED_THEMES)][0]
            print(f"[trial {i + 1}/{count}] theme={theme}...", flush=True)
            cfg = GenesisConfig(theme=theme, tone="grim", run_length="standard", seed=100 + i)
            budget = BudgetManager()
            res = await run_genesis(
                backend,
                budget,
                cfg,
                base / f"trial_{i}",
                max_repairs=max_repairs,
            )
            ok = not res.used_fallback
            if ok:
                accepted += 1
            entry = {
                "trial": i + 1,
                "theme": theme,
                "accepted": ok,
                "repair_attempts": res.repair_attempts,
                "world_name": res.world_concept.get("name"),
                "gods": len(res.pantheon),
                "errors": res.errors[:4],
                "genesis_tokens": budget.tokens.get("genesis", 0),
            }
            print("  ->", json.dumps(entry), flush=True)
            results.append(entry)
    return {
        "trials": count,
        "accepted": accepted,
        "accept_rate": round(accepted / max(1, count), 3),
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run live Genesis trials via agy.")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--max-repairs", type=int, default=2)
    args = parser.parse_args()
    summary = asyncio.run(_run_trials(args.trials, args.max_repairs))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
