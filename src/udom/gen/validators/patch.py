"""Structural guardrails for prayer-driven declarative single-law patches."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from udom.gen.validators.ruleset import sanitize_law_id
from udom.rules.laws import validate_law_dict

MAX_ACTIVE_LAWS = 12
VALID_PATCH_ACTIONS: frozenset[str] = frozenset({"add", "remove", "replace"})


@dataclass
class PatchValidationResult:
    """Result from checking a proposed LawPatch against world guardrails."""

    ok: bool
    sanitized_id: str = ""
    errors: list[str] = field(default_factory=list)
    malformed: bool = False
    """Whether only the form of the law is wrong, so that asking again can help."""


def validate_law_patch(
    patch: dict[str, Any],
    active_laws: list[dict[str, Any]],
    *,
    god_id: str | None = None,
    max_laws: int = MAX_ACTIVE_LAWS,
) -> PatchValidationResult:
    """Enforce single-law, max-law-cap, great-law, affinity, and declarative schema guardrails."""
    errors: list[str] = []
    malformed = False
    if not isinstance(patch, dict):
        return PatchValidationResult(False, errors=["patch must be a dict"])

    action = str(patch.get("action", "")).strip().lower()
    if action not in VALID_PATCH_ACTIONS:
        errors.append(f"invalid patch action: {action!r}")

    raw_id = str(patch.get("law_id", "")).strip()
    if not raw_id:
        errors.append("law_id is required")
    if raw_id.lower() in ("core", "core.py"):
        errors.append("law patch may never modify core.py")
    lid = sanitize_law_id(raw_id or "unnamed")

    by_id = {str(law.get("id", "")): law for law in active_laws}
    existing = by_id.get(lid)

    if action == "add":
        if existing is not None:
            errors.append(f"law {lid!r} already exists; use 'replace'")
        if len(active_laws) >= max_laws:
            errors.append(f"active law cap reached ({len(active_laws)}/{max_laws})")
    elif action in ("remove", "replace"):
        if existing is None:
            errors.append(f"cannot {action} unknown law {lid!r}")
        else:
            if existing.get("great"):
                errors.append(f"great law {lid!r} cannot be {action}d")
            owner = existing.get("god")
            if owner and god_id and str(owner) != god_id:
                errors.append(f"law {lid!r} belongs to {owner!r}, not {god_id!r}")

    if action in ("add", "replace") and not errors:
        candidate = {
            "id": lid,
            "title": str(patch.get("title", "")).strip() or lid,
            "text": str(patch.get("text", "")).strip() or lid,
            "mechanics": str(patch.get("mechanics", "")).strip() or lid,
            "god": god_id,
            "great": False,
            "rules": patch.get("rules"),
            **({"gifts": patch["gifts"]} if patch.get("gifts") else {}),
        }
        errors.extend(validate_law_dict(candidate))
        malformed = bool(errors)

    return PatchValidationResult(not errors, lid, errors, malformed)
