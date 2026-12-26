"""Validation and power-band auto-tuning for AI-generated entity templates (M5.4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from udom.balance.tuner import apply_power_scale, tune_monster


@dataclass
class EntityValidationResult:
    """Validation result for a generated monster, item, or NPC template."""

    ok: bool
    template: dict[str, Any]
    errors: list[str] = field(default_factory=list)
    scale_applied: float = 1.0


def validate_entity_template(
    tpl: dict[str, Any],
    kind: str,
    rules_def: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Validate an entity template against ``define()`` schemas and slot/stat sets."""
    errors: list[str] = []
    if not isinstance(tpl, dict):
        return False, ["template must be a dict"]
    for req in ("id", "name", "glyph", "color"):
        if not isinstance(tpl.get(req), str) or not str(tpl[req]).strip():
            errors.append(f"missing non-empty string field {req!r}")
    if isinstance(tpl.get("glyph"), str) and len(tpl["glyph"]) != 1:
        errors.append("glyph must be a single character")

    if kind == "item":
        slots = set(rules_def.get("slots", ()))
        slot = tpl.get("slot")
        if slot is not None and slot not in slots:
            errors.append(f"unknown equipment slot {slot!r}")
    elif kind in ("monster", "npc"):
        stats = tpl.get("stats", {})
        if not isinstance(stats, dict):
            errors.append("stats must be a dict")
        else:
            life = str(rules_def.get("life_stat", "hp"))
            if float(stats.get(life, 0)) <= 0:
                errors.append(f"actor must have positive {life!r} stat")
    return not errors, errors


def accept_or_tune_entity(
    tpl: dict[str, Any],
    kind: str,
    rules_dir: Path | None,
    rules_def: dict[str, Any],
    *,
    target_danger: int = 1,
    allow_stock_inprocess: bool = False,
) -> EntityValidationResult:
    """Validate an entity template and numerically tune monsters into their danger band."""
    ok, errs = validate_entity_template(tpl, kind, rules_def)
    if not ok:
        return EntityValidationResult(ok=False, template=tpl, errors=errs)

    if kind != "monster":
        return EntityValidationResult(ok=True, template=tpl)

    # Check if monster ID exists in rules_def before running full duel tuner.
    known_ids = {m["id"] for m in rules_def.get("monster_templates", ())}
    if tpl["id"] in known_ids:
        res = tune_monster(
            rules_dir,
            str(tpl["id"]),
            player_level=max(1, target_danger),
            min_samples=20,
            max_samples=40,
            allow_stock_inprocess=allow_stock_inprocess,
        )
        tuned = apply_power_scale(tpl, res.scale_factor, rules_def)
        return EntityValidationResult(
            ok=res.accepted,
            template=tuned,
            errors=[] if res.accepted else [res.reason],
            scale_applied=res.scale_factor,
        )
    return EntityValidationResult(ok=True, template=tpl)
