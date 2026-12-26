"""Ruleset materialization, validation orchestration, and stock fallback."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from udom.balance.headless import run_job
from udom.balance.metrics import summarize_duels
from udom.rules.client import STOCK_DIR
from udom.rules.contract import run_contract_on_dir
from udom.rules.gate import check_ruleset_dir
from udom.rules.manifest import build_manifest, write_manifest
from udom.sandbox.bwrap import BwrapUnavailableError

_SAFE_ID = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


@dataclass
class RulesetValidationResult:
    """Result from validating a materialized ruleset directory."""

    ok: bool
    stage: str
    errors: list[str] = field(default_factory=list)


def sanitize_law_id(raw_id: str) -> str:
    """Sanitize a law identifier to lowercase ``[a-z0-9_]+``."""
    clean = re.sub(r"[^a-z0-9_]+", "_", raw_id.strip().lower()).strip("_")
    clean = clean.removeprefix("law_")
    if not clean or not clean[0].isalpha():
        clean = f"law_{clean or 'unnamed'}"
    return clean[:40]


def materialize_ruleset(
    target_dir: Path,
    core_py: str,
    laws: list[dict[str, str]],
    *,
    version: int = 1,
    parent: int | None = None,
    created_by: str = "genesis",
) -> Path:
    """Write ``core.py``, ``laws/law_<id>.py``, and ``manifest.json`` into ``target_dir``."""
    target = Path(target_dir)
    if target.exists():
        shutil.rmtree(target)
    laws_dir = target / "laws"
    laws_dir.mkdir(parents=True, exist_ok=True)
    (target / "core.py").write_text(core_py, encoding="utf-8")
    seen_ids: set[str] = set()
    for law in laws:
        lid = sanitize_law_id(str(law.get("id", "unnamed")))
        if not _SAFE_ID.match(lid) or lid in seen_ids:
            continue
        seen_ids.add(lid)
        (laws_dir / f"law_{lid}.py").write_text(str(law.get("py", "")), encoding="utf-8")
    manifest = build_manifest(target, version=version, parent=parent, created_by=created_by)
    write_manifest(target, manifest)
    return target


def fallback_reskinned_stock(
    target_dir: Path,
    *,
    version: int = 1,
    created_by: str = "stock_fallback",
) -> Path:
    """Copy the trusted stock ruleset into ``target_dir`` and write a fresh manifest."""
    target = Path(target_dir)
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(
        STOCK_DIR, target, ignore=shutil.ignore_patterns("__pycache__", "manifest.json")
    )
    manifest = build_manifest(target, version=version, parent=None, created_by=created_by)
    write_manifest(target, manifest)
    return target


def validate_generated_ruleset(
    rules_dir: Path,
    *,
    fuzz_iters: int = 30,
    run_balance: bool = True,
) -> RulesetValidationResult:
    """Run AST gate -> sandboxed contract tests -> quick balance smoke check."""
    target = Path(rules_dir)
    gate = check_ruleset_dir(target)
    if not gate.ok:
        return RulesetValidationResult(
            ok=False,
            stage="ast_gate",
            errors=[v.format() for v in gate.violations[:12]],
        )

    try:
        contract = run_contract_on_dir(target, fuzz_iters=fuzz_iters)
    except BwrapUnavailableError as exc:
        return RulesetValidationResult(ok=False, stage="sandbox_unavailable", errors=[str(exc)])
    except Exception as exc:
        return RulesetValidationResult(
            ok=False, stage="sandbox_load", errors=[f"{type(exc).__name__}: {exc}"]
        )

    if not contract.ok:
        return RulesetValidationResult(ok=False, stage="contract", errors=contract.failures[:12])

    if run_balance:
        try:
            res = run_job(
                target,
                {"kind": "duels", "bot": "survivor", "player_level": 1, "seeds": list(range(8))},
                allow_stock_inprocess=False,
                timeout_s=20.0,
            )
            summary = summarize_duels(res["results"])
            if summary.win_rate == 0.0:
                return RulesetValidationResult(
                    ok=False,
                    stage="balance_smoke",
                    errors=["Fresh hero lost 8/8 danger-1 duels (0% win rate)."],
                )
        except Exception as exc:
            return RulesetValidationResult(
                ok=False, stage="balance_smoke", errors=[f"{type(exc).__name__}: {exc}"]
            )

    return RulesetValidationResult(ok=True, stage="accepted", errors=[])


def validate_pantheon(data: dict[str, Any]) -> tuple[bool, list[str]]:
    """Basic structural check for a generated pantheon payload."""
    gods = data.get("gods")
    if not isinstance(gods, list) or not (3 <= len(gods) <= 12):
        return False, ["pantheon must contain 3-12 gods"]
    ids: set[str] = set()
    for g in gods:
        if not isinstance(g, dict) or not g.get("id") or not g.get("name"):
            return False, ["each god requires id and name"]
        gid = str(g["id"])
        if gid in ids:
            return False, [f"duplicate god id: {gid!r}"]
        ids.add(gid)
    return True, []
