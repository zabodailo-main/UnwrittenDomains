"""Declarative JSON ruleset materialization, validation orchestration, and stock fallback."""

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
from udom.rules.laws import load_json_laws, validate_law_dict, write_law_json
from udom.rules.manifest import build_manifest, write_manifest

_SAFE_ID = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


@dataclass
class RulesetValidationResult:
    """Result from validating a materialized declarative JSON ruleset directory."""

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
    laws: list[dict[str, Any]],
    *,
    version: int = 1,
    parent: int | None = None,
    created_by: str = "genesis",
) -> Path:
    """Write ``laws/law_<id>.json`` files and ``manifest.json`` into ``target_dir``."""
    target = Path(target_dir)
    if target.exists():
        shutil.rmtree(target)
    laws_dir = target / "laws"
    laws_dir.mkdir(parents=True, exist_ok=True)
    seen_ids: set[str] = set()
    for law in laws:
        if not isinstance(law, dict):
            continue
        lid = sanitize_law_id(str(law.get("id", "unnamed")))
        if not _SAFE_ID.match(lid) or lid in seen_ids:
            continue
        normalized = {
            "id": lid,
            "title": str(law.get("title", lid)),
            "text": str(law.get("text", "")),
            "mechanics": str(law.get("mechanics", "")),
            "god": law.get("god"),
            "great": bool(law.get("great", False)),
            "rules": list(law.get("rules", ())),
            **({"gifts": law["gifts"]} if law.get("gifts") else {}),
        }
        if validate_law_dict(normalized):
            continue
        seen_ids.add(lid)
        write_law_json(laws_dir, normalized)
    manifest = build_manifest(target, version=version, parent=parent, created_by=created_by)
    write_manifest(target, manifest)
    return target


def fallback_reskinned_stock(
    target_dir: Path,
    *,
    version: int = 1,
    created_by: str = "stock_fallback",
) -> Path:
    """Copy the trusted stock JSON laws into ``target_dir`` and write a fresh manifest."""
    target = Path(target_dir)
    if target.exists():
        shutil.rmtree(target)
    laws_dst = target / "laws"
    laws_dst.mkdir(parents=True, exist_ok=True)
    stock_laws = STOCK_DIR / "laws"
    if stock_laws.is_dir():
        for jf in sorted(stock_laws.glob("law_*.json")):
            shutil.copy2(jf, laws_dst / jf.name)
    manifest = build_manifest(target, version=version, parent=None, created_by=created_by)
    write_manifest(target, manifest)
    return target


def validate_generated_ruleset(
    rules_dir: Path,
    *,
    fuzz_iters: int = 30,
    run_balance: bool = True,
) -> RulesetValidationResult:
    """Run declarative law schema check -> contract tests -> quick balance smoke check."""
    target = Path(rules_dir)
    try:
        load_json_laws(target)
    except ValueError as exc:
        return RulesetValidationResult(ok=False, stage="law_schema", errors=[str(exc)])

    contract = run_contract_on_dir(target, fuzz_iters=fuzz_iters)
    if not contract.ok:
        return RulesetValidationResult(ok=False, stage="contract", errors=contract.failures[:12])

    if run_balance:
        try:
            res = run_job(
                target,
                {"kind": "duels", "bot": "survivor", "player_level": 1, "seeds": list(range(8))},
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
