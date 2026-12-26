"""Simulation metrics, Wilson confidence intervals, and balance reporting."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

from udom.balance.headless import run_job
from udom.rules.client import STOCK_DIR

BANDS_PATH = Path(__file__).resolve().parent / "bands.json"


def load_bands(path: Path | None = None) -> dict[str, Any]:
    """Load target balance bands from ``bands.json``."""
    target = BANDS_PATH if path is None else Path(path)
    return dict(json.loads(target.read_text(encoding="utf-8")))


def wilson_interval(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Compute the Wilson score confidence interval ``(lo, hi)`` for a proportion."""
    if n <= 0:
        return 0.0, 1.0
    p = wins / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)
    return max(0.0, center - half), min(1.0, center + half)


@dataclass(frozen=True)
class DuelSummary:
    n: int
    wins: int
    win_rate: float
    ci_low: float
    ci_high: float
    mean_ttk: float
    dpt_dealt_norm: float
    dpt_taken_norm: float


@dataclass(frozen=True)
class SurvivalSummary:
    n: int
    survived: int
    survival_rate: float
    mean_max_danger: float
    mean_level: float
    mean_kills: float


@dataclass(frozen=True)
class SensitivityResult:
    stat_id: str
    base_win_rate: float
    bumped_win_rate: float
    delta: float


@dataclass
class RulesetBalanceReport:
    """Aggregated validation report across race/class pairs and stat sensitivity."""

    pair_survival: dict[str, SurvivalSummary] = field(default_factory=dict)
    class_spread: float = 0.0
    sensitivity: list[SensitivityResult] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    duel_samples: dict[str, DuelSummary] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failures


def summarize_duels(outcomes: list[dict[str, Any]]) -> DuelSummary:
    """Aggregate raw duel outcomes into win rate, CI, TTK, and normalized DPT."""
    n = len(outcomes)
    if n == 0:
        return DuelSummary(0, 0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
    wins = sum(1 for o in outcomes if o.get("won"))
    lo, hi = wilson_interval(wins, n)
    win_turns = [int(o["turns"]) for o in outcomes if o.get("won") and int(o.get("turns", 0)) > 0]
    mean_ttk = (sum(win_turns) / len(win_turns)) if win_turns else 0.0
    total_turns = max(1, sum(max(1, int(o.get("turns", 1))) for o in outcomes))
    dealt = sum(float(o["dmg_dealt"]) / max(1.0, float(o["monster_hp_max"])) for o in outcomes)
    taken = sum(float(o["dmg_taken"]) / max(1.0, float(o["bot_hp_max"])) for o in outcomes)
    return DuelSummary(
        n=n,
        wins=wins,
        win_rate=round(wins / n, 4),
        ci_low=round(lo, 4),
        ci_high=round(hi, 4),
        mean_ttk=round(mean_ttk, 2),
        dpt_dealt_norm=round(dealt / total_turns * n, 4),
        dpt_taken_norm=round(taken / total_turns * n, 4),
    )


def summarize_survival(outcomes: list[dict[str, Any]]) -> SurvivalSummary:
    """Aggregate Explorer full-run outcomes."""
    n = len(outcomes)
    if n == 0:
        return SurvivalSummary(0, 0, 0.0, 0.0, 0.0, 0.0)
    survived = sum(1 for o in outcomes if o.get("reached_target", o.get("survived")))
    return SurvivalSummary(
        n=n,
        survived=survived,
        survival_rate=round(survived / n, 4),
        mean_max_danger=round(sum(int(o.get("max_danger", 1)) for o in outcomes) / n, 2),
        mean_level=round(sum(int(o.get("level_reached", 1)) for o in outcomes) / n, 2),
        mean_kills=round(sum(int(o.get("kills", 0)) for o in outcomes) / n, 2),
    )


def measure_stat_sensitivity(
    rules_dir: Path | None,
    *,
    seeds: list[int],
    bot: str = "survivor",
    monster_id: str | None = None,
    stat_ids: tuple[str, ...] = ("str", "dex", "con", "int", "wil", "cha"),
    player_level: int = 1,
    allow_stock_inprocess: bool = False,
) -> list[SensitivityResult]:
    """Measure change in duel win rate when each base stat is boosted by +10%."""
    base_res = run_job(
        rules_dir,
        {
            "kind": "duels",
            "bot": bot,
            "monster_id": monster_id,
            "player_level": player_level,
            "seeds": seeds,
        },
        allow_stock_inprocess=allow_stock_inprocess,
    )
    base_rate = summarize_duels(base_res["results"]).win_rate
    results: list[SensitivityResult] = []
    for sid in stat_ids:
        bumped = run_job(
            rules_dir,
            {
                "kind": "duels",
                "bot": bot,
                "monster_id": monster_id,
                "player_level": player_level,
                "seeds": seeds,
                "stat_overrides": {sid: 14.0},
            },
            allow_stock_inprocess=allow_stock_inprocess,
        )
        rate = summarize_duels(bumped["results"]).win_rate
        results.append(
            SensitivityResult(
                stat_id=sid,
                base_win_rate=base_rate,
                bumped_win_rate=rate,
                delta=round(rate - base_rate, 4),
            )
        )
    return results


def validate_ruleset_balance(
    rules_dir: Path | None = None,
    *,
    samples_per_pair: int = 8,
    target_danger: int = 5,
    allow_stock_inprocess: bool = False,
    bands_path: Path | None = None,
) -> RulesetBalanceReport:
    """Validate genesis ruleset survival, class spread, and stat sensitivity bands."""
    from udom.rules.client import InProcessRules

    target = STOCK_DIR.resolve() if rules_dir is None else Path(rules_dir).resolve()
    bands = load_bands(bands_path)
    cfg = bands["ruleset_genesis"]

    rdef_res = run_job(
        target,
        {"kind": "duels", "bot": "brute", "seeds": [0]},
        allow_stock_inprocess=allow_stock_inprocess,
    )
    _ = rdef_res
    # Read races/classes safely via RulesClient / InProcessRules.
    if target == STOCK_DIR.resolve():
        rdef = InProcessRules().define()
    else:
        from udom.rules.client import load_rules

        loaded, _ = load_rules(target, is_stock=False)
        try:
            rdef = loaded.define()
        finally:
            close_fn = getattr(loaded, "close", None)
            if callable(close_fn):
                close_fn()

    report = RulesetBalanceReport()
    seeds = list(range(100, 100 + max(1, samples_per_pair)))
    rates: list[float] = []

    for race in rdef.get("races", ()):
        for cls in rdef.get("classes", ()):
            pair = f"{race['id']}/{cls['id']}"
            res = run_job(
                target,
                {
                    "kind": "explorer",
                    "race_id": race["id"],
                    "class_id": cls["id"],
                    "target_danger": target_danger,
                    "seeds": seeds,
                },
                allow_stock_inprocess=allow_stock_inprocess,
            )
            summary = summarize_survival(res["results"])
            report.pair_survival[pair] = summary
            rates.append(summary.survival_rate)
            if not (cfg["survival_min"] <= summary.survival_rate <= cfg["survival_max"]):
                report.failures.append(
                    f"pair {pair} survival {summary.survival_rate:.2f} outside "
                    f"[{cfg['survival_min']:.2f}, {cfg['survival_max']:.2f}]"
                )

    if rates:
        report.class_spread = round(max(rates) - min(rates), 4)
        if report.class_spread > cfg["max_class_spread"]:
            report.failures.append(
                f"class_spread {report.class_spread:.2f} exceeds {cfg['max_class_spread']:.2f}"
            )

    monsters = rdef.get("monster_templates", ())
    mid = monsters[min(3, len(monsters) - 1)]["id"] if monsters else None
    if mid is not None:
        sens = measure_stat_sensitivity(
            target,
            seeds=list(range(200, 224)),
            monster_id=mid,
            player_level=2,
            allow_stock_inprocess=allow_stock_inprocess,
        )
        report.sensitivity = sens
        abs_deltas = [abs(s.delta) for s in sens]
        med = max(0.05, float(median(abs_deltas))) if abs_deltas else 0.05
        cap = cfg["max_stat_sensitivity_ratio"] * med
        for s in sens:
            if abs(s.delta) > cap:
                report.failures.append(
                    f"stat {s.stat_id!r} sensitivity {s.delta:+.2f} exceeds {cap:.2f}"
                )

    return report


def run_stock_sim_summary(*, duels_per_monster: int = 20) -> RulesetBalanceReport:
    """Quick CLI summary of stock ruleset duel win rates and Explorer survival."""
    from udom.rules.client import InProcessRules

    rdef = InProcessRules().define()
    report = RulesetBalanceReport()
    sample_monsters = [
        m for m in rdef.get("monster_templates", ()) if int(m.get("danger", 1)) <= 4
    ][:6]
    for mon in sample_monsters:
        res = run_job(
            STOCK_DIR,
            {
                "kind": "duels",
                "bot": "survivor",
                "monster_id": mon["id"],
                "player_level": max(1, int(mon.get("danger", 1))),
                "seeds": list(range(duels_per_monster)),
            },
            allow_stock_inprocess=True,
        )
        report.duel_samples[f"{mon['id']} (D{mon['danger']})"] = summarize_duels(res["results"])

    for cls in rdef.get("classes", ()):
        res = run_job(
            STOCK_DIR,
            {
                "kind": "explorer",
                "race_id": "human",
                "class_id": cls["id"],
                "target_danger": 5,
                "seeds": list(range(10)),
            },
            allow_stock_inprocess=True,
        )
        report.pair_survival[f"human/{cls['id']}"] = summarize_survival(res["results"])
    return report


def format_report_text(report: RulesetBalanceReport) -> str:
    """Render a readable plain-text balance report."""
    lines = ["=== Unwritten Domains — Balance Report ==="]
    if report.duel_samples:
        lines.append("\nDuels (Survivor bot vs equal-level monster):")
        for label, ds in report.duel_samples.items():
            lines.append(
                f"  {label:<24} win={ds.win_rate * 100:5.1f}% "
                f"[{ds.ci_low * 100:4.1f}-{ds.ci_high * 100:4.1f}%] "
                f"ttk={ds.mean_ttk:4.1f}  n={ds.n}"
            )
    if report.pair_survival:
        lines.append("\nExplorer survival to target danger:")
        for pair, ss in sorted(report.pair_survival.items()):
            lines.append(
                f"  {pair:<20} surv={ss.survival_rate * 100:5.1f}% "
                f"avg_danger={ss.mean_max_danger:.1f}  avg_lvl={ss.mean_level:.1f}  n={ss.n}"
            )
    if report.sensitivity:
        lines.append("\nStat sensitivity (+boosted duel win rate delta):")
        for s in report.sensitivity:
            lines.append(f"  {s.stat_id:<6} delta={s.delta * 100:+5.1f} pp")
    if report.failures:
        lines.append("\nFailures:")
        for f in report.failures:
            lines.append(f"  - {f}")
    else:
        lines.append("\nStatus: OK")
    return "\n".join(lines)
