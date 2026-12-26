"""Binary-search numeric power auto-tuner with adaptive Wilson-CI stopping (BALANCE.md §5)."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from udom.balance.headless import run_job
from udom.balance.metrics import summarize_duels
from udom.rules.client import STOCK_DIR, InProcessRules


@dataclass(frozen=True)
class TuneResult:
    """Outcome of tuning one monster template toward a target win-rate band."""

    accepted: bool
    unfixable: bool
    scale_factor: float
    win_rate: float
    iterations: int
    samples_used: int
    reason: str


def apply_power_scale(
    template: dict[str, Any],
    factor: float,
    rules_def: dict[str, Any],
) -> dict[str, Any]:
    """Scale ``scales_with_power`` stats and ``atk`` respecting ``min``/``max`` bounds."""
    bounds: dict[str, tuple[float, float]] = {}
    scalable: set[str] = {"atk"}
    for sd in rules_def.get("stats", ()):
        sid = str(sd["id"])
        bounds[sid] = (float(sd.get("min", 0)), float(sd.get("max", 99999)))
        if sd.get("scales_with_power"):
            scalable.add(sid)
    new_stats = dict(template.get("stats", {}))
    for k, v in list(new_stats.items()):
        if k in scalable:
            scaled = max(1.0, round(float(v) * factor))
            if k in bounds:
                lo, hi = bounds[k]
                scaled = max(lo, min(hi, scaled))
            new_stats[k] = scaled
    if "hp_max" in new_stats and "hp" in new_stats:
        new_stats["hp"] = new_stats["hp_max"]
    return {**template, "stats": new_stats}


def _eval_monster_scale(
    rules_dir: Path,
    monster_id: str,
    scale_factor: float,
    *,
    bot: str,
    player_level: int,
    min_samples: int,
    max_samples: int,
    seed_base: int,
    band_lo: float,
    band_hi: float,
    allow_stock_inprocess: bool,
) -> tuple[float, float, float, int]:
    """Run adaptive-CI duel eval for ``scale_factor``; return ``(rate, ci_lo, ci_hi, n)``."""
    outcomes: list[dict[str, Any]] = []
    batch = min_samples
    offset = 0
    while offset < max_samples:
        take = min(batch, max_samples - offset)
        seeds = list(range(seed_base + offset, seed_base + offset + take))
        res = run_job(
            rules_dir,
            {
                "kind": "duels",
                "bot": bot,
                "monster_id": monster_id,
                "player_level": player_level,
                "scale_factor": scale_factor,
                "seeds": seeds,
            },
            allow_stock_inprocess=allow_stock_inprocess,
        )
        outcomes.extend(res["results"])
        offset += take
        ds = summarize_duels(outcomes)
        # Early stop when clearly inside or clearly outside band.
        if ds.ci_low >= band_lo and ds.ci_high <= band_hi:
            return ds.win_rate, ds.ci_low, ds.ci_high, ds.n
        if ds.ci_high < band_lo or ds.ci_low > band_hi:
            return ds.win_rate, ds.ci_low, ds.ci_high, ds.n
        batch = min_samples
    ds = summarize_duels(outcomes)
    return ds.win_rate, ds.ci_low, ds.ci_high, ds.n


def tune_monster(
    rules_dir: Path | None,
    monster_id: str,
    *,
    target_band: tuple[float, float] = (0.55, 0.85),
    bot: str = "survivor",
    player_level: int | None = None,
    search_bounds: tuple[float, float] = (0.25, 4.0),
    accept_bounds: tuple[float, float] = (0.5, 2.0),
    max_iters: int = 8,
    min_samples: int = 40,
    max_samples: int = 120,
    seed_base: int = 1000,
    allow_stock_inprocess: bool = False,
) -> TuneResult:
    """Binary-search power scale factor ``f`` so ``bot`` win rate lands in ``target_band``."""
    target = STOCK_DIR.resolve() if rules_dir is None else Path(rules_dir).resolve()
    if player_level is None:
        if target == STOCK_DIR.resolve():
            rdef = InProcessRules().define()
            mon = next((m for m in rdef["monster_templates"] if m["id"] == monster_id), {})
            player_level = max(1, int(mon.get("danger", 1)))
        else:
            player_level = 1

    band_lo, band_hi = target_band
    lo, hi = search_bounds
    acc_lo, acc_hi = accept_bounds
    f = 1.0
    total_samples = 0
    last_rate = 0.0

    for it in range(1, max_iters + 1):
        rate, ci_lo, ci_hi, n = _eval_monster_scale(
            target,
            monster_id,
            f,
            bot=bot,
            player_level=player_level,
            min_samples=min_samples,
            max_samples=max_samples,
            seed_base=seed_base,
            band_lo=band_lo,
            band_hi=band_hi,
            allow_stock_inprocess=allow_stock_inprocess,
        )
        total_samples += n
        last_rate = rate

        if band_lo <= rate <= band_hi:
            in_accept = acc_lo <= f <= acc_hi
            return TuneResult(
                accepted=in_accept,
                unfixable=not in_accept,
                scale_factor=round(f, 4),
                win_rate=round(rate, 4),
                iterations=it,
                samples_used=total_samples,
                reason="ok"
                if in_accept
                else f"scale {f:.2f} outside acceptable [{acc_lo}, {acc_hi}]",
            )

        # Too easy for bot -> increase monster power scale.
        if rate > band_hi:
            lo = f
            f = (f + hi) / 2.0
        # Too hard for bot -> decrease monster power scale.
        else:
            hi = f
            f = (lo + f) / 2.0

    in_accept = acc_lo <= f <= acc_hi and band_lo <= last_rate <= band_hi
    return TuneResult(
        accepted=in_accept,
        unfixable=not in_accept,
        scale_factor=round(f, 4),
        win_rate=round(last_rate, 4),
        iterations=max_iters,
        samples_used=total_samples,
        reason="max_iters reached without landing inside band",
    )


def clone_with_tuned_monster(
    src_rules_dir: Path, monster_id: str, factor: float, rules_def: dict[str, Any]
) -> Path:
    """Copy a ruleset directory (used in tests/debug)."""
    dst = Path(tempfile.mkdtemp(prefix="udom_tuned_"))
    shutil.copytree(src_rules_dir, dst / "rules", ignore=shutil.ignore_patterns("__pycache__"))
    _ = (monster_id, factor, rules_def)
    return dst / "rules"
