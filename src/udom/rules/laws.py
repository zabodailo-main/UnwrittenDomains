"""Declarative JSON World Law schema validation and in-process interpreter."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from udom.rules.api import HOOK_NAMES, VALUE_HOOKS, Ctx, Snapshot, clamp, ops
from udom.rules.gifts import validate_gifts

SAFE_LAW_ID = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
MAX_RULES_PER_LAW = 6

OPS_HOOKS: frozenset[str] = frozenset(h for h in HOOK_NAMES if h not in VALUE_HOOKS)
OPS_EFFECT_TYPES: frozenset[str] = frozenset(
    {"damage", "heal", "mod_stat", "add_status", "remove_status", "grant_xp", "message"}
)
VALUE_EFFECT_TYPES: frozenset[str] = frozenset(
    {"add_value", "mult_value", "skill_bonus", "derive_add"}
)
SNAPSHOT_ONLY_HOOKS: frozenset[str] = frozenset({"speed", "derive"})

VALID_WHEN_KEYS: frozenset[str] = frozenset(
    {
        "actor_has_tag",
        "actor_lacks_tag",
        "target_has_tag",
        "target_lacks_tag",
        "actor_has_status",
        "target_has_status",
        "actor_stat",
        "actor_stat_gte",
        "actor_stat_lte",
        "actor_hp_pct_gt",
        "actor_hp_pct_lt",
        "actor_hp_below_max",
        "target_hp_pct_lt",
        "weapon_has_tag",
        "item_has_tag",
        "terrain_id",
        "ability_id",
        "result_has_op",
        "turn_mod",
        "state_key",
        "state_mod",
        "state_eq",
        "state_min",
        "chance_pct",
    }
)

_STR_WHEN_KEYS = frozenset(
    {
        "actor_has_tag",
        "actor_lacks_tag",
        "target_has_tag",
        "target_lacks_tag",
        "actor_has_status",
        "target_has_status",
        "actor_stat",
        "weapon_has_tag",
        "item_has_tag",
        "terrain_id",
        "ability_id",
        "result_has_op",
        "state_key",
    }
)

_ALLOWED_EFFECTS_BY_HOOK: dict[str, frozenset[str]] = {
    **{h: OPS_EFFECT_TYPES for h in OPS_HOOKS},
    "speed": frozenset({"add_value", "mult_value"}),
    "price": frozenset({"add_value", "mult_value"}),
    "skill_check": frozenset({"skill_bonus"}),
    "derive": frozenset({"derive_add"}),
}


def _is_finite_num(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val)


def _is_int(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, int)


def _validate_when(
    when: Any,
    hook: str,
    prefix: str,
    errors: list[str],
) -> None:
    if when is None:
        return
    if not isinstance(when, dict):
        errors.append(f"{prefix}.when must be a dict")
        return
    for key, val in when.items():
        if key not in VALID_WHEN_KEYS:
            errors.append(f"{prefix}.when has unknown key {key!r}")
            continue
        if key in _STR_WHEN_KEYS:
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{prefix}.when.{key} must be a non-empty string")
        elif key == "actor_hp_below_max":
            if not isinstance(val, bool):
                errors.append(f"{prefix}.when.{key} must be a bool")
        elif key == "chance_pct":
            if hook in SNAPSHOT_ONLY_HOOKS:
                errors.append(f"{prefix}.when.chance_pct is not allowed on hook {hook!r}")
            elif not _is_finite_num(val) or not (0.0 < float(val) <= 100.0):
                errors.append(f"{prefix}.when.chance_pct must be in (0, 100]")
        elif key in ("turn_mod", "state_mod"):
            if not _is_int(val) or val < 1:
                errors.append(f"{prefix}.when.{key} must be an integer >= 1")
        elif key in ("state_eq", "state_min"):
            if not _is_int(val):
                errors.append(f"{prefix}.when.{key} must be an integer")
        elif key in (
            "actor_stat_gte",
            "actor_stat_lte",
            "actor_hp_pct_gt",
            "actor_hp_pct_lt",
            "target_hp_pct_lt",
        ):
            if not _is_finite_num(val):
                errors.append(f"{prefix}.when.{key} must be a finite number")

    if ("actor_stat_gte" in when or "actor_stat_lte" in when) and "actor_stat" not in when:
        errors.append(f"{prefix}.when stat threshold requires 'actor_stat'")
    if (
        "state_mod" in when or "state_eq" in when or "state_min" in when
    ) and "state_key" not in when:
        errors.append(f"{prefix}.when state condition requires 'state_key'")


def _validate_effect(
    effect: Any,
    hook: str,
    prefix: str,
    errors: list[str],
) -> None:
    if not isinstance(effect, dict):
        errors.append(f"{prefix}.effect must be a dict")
        return
    etype = effect.get("type")
    if not isinstance(etype, str) or etype not in (OPS_EFFECT_TYPES | VALUE_EFFECT_TYPES):
        errors.append(f"{prefix}.effect.type unknown: {etype!r}")
        return
    allowed = _ALLOWED_EFFECTS_BY_HOOK.get(hook, frozenset())
    if etype not in allowed:
        errors.append(f"{prefix}.effect.type {etype!r} not valid for hook {hook!r}")
        return

    if etype in OPS_EFFECT_TYPES and etype != "message":
        who = effect.get("who")
        if who not in ("actor", "target"):
            errors.append(f"{prefix}.effect.who must be 'actor' or 'target'")

    if etype in ("damage", "heal", "grant_xp"):
        amt = effect.get("amount")
        if not _is_finite_num(amt) or not (0.0 < float(amt) <= 1000.0):
            errors.append(f"{prefix}.effect.amount must be in (0, 1000]")
    if etype == "damage":
        kind = effect.get("kind")
        if kind is not None and (not isinstance(kind, str) or not kind.strip()):
            errors.append(f"{prefix}.effect.kind must be a non-empty string")
    elif etype == "heal":
        stat = effect.get("stat")
        if stat is not None and (not isinstance(stat, str) or not stat.strip()):
            errors.append(f"{prefix}.effect.stat must be a non-empty string")
    elif etype == "mod_stat":
        stat = effect.get("stat")
        delta = effect.get("delta")
        if not isinstance(stat, str) or not stat.strip():
            errors.append(f"{prefix}.effect.stat must be a non-empty string")
        if not _is_finite_num(delta) or not (-1000.0 <= float(delta) <= 1000.0):
            errors.append(f"{prefix}.effect.delta must be in [-1000, 1000]")
    elif etype in ("add_status", "remove_status"):
        sid = effect.get("status_id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"{prefix}.effect.status_id must be a non-empty string")
        if etype == "add_status":
            turns = effect.get("turns")
            if not _is_int(turns) or not (1 <= turns <= 100):
                errors.append(f"{prefix}.effect.turns must be an integer in [1, 100]")
            if "status_dmg" in effect and effect["status_dmg"] is not None:
                sdmg = effect["status_dmg"]
                if not _is_finite_num(sdmg) or not (0.0 <= float(sdmg) <= 1000.0):
                    errors.append(f"{prefix}.effect.status_dmg must be in [0, 1000]")
    elif etype == "message":
        text = effect.get("text")
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{prefix}.effect.text must be a non-empty string")
    elif etype == "add_value":
        delta = effect.get("delta")
        if not _is_finite_num(delta) or not (-1000.0 <= float(delta) <= 1000.0):
            errors.append(f"{prefix}.effect.delta must be in [-1000, 1000]")
        for bk in ("min_val", "max_val"):
            if bk in effect and effect[bk] is not None and not _is_finite_num(effect[bk]):
                errors.append(f"{prefix}.effect.{bk} must be a finite number")
    elif etype == "mult_value":
        factor = effect.get("factor")
        if not _is_finite_num(factor) or not (0.1 <= float(factor) <= 10.0):
            errors.append(f"{prefix}.effect.factor must be in [0.1, 10.0]")
    elif etype == "skill_bonus":
        delta = effect.get("delta")
        if not _is_finite_num(delta) or not (-1000.0 <= float(delta) <= 1000.0):
            errors.append(f"{prefix}.effect.delta must be in [-1000, 1000]")
    elif etype == "derive_add":
        key = effect.get("key")
        delta = effect.get("delta")
        if not isinstance(key, str) or not key.strip():
            errors.append(f"{prefix}.effect.key must be a non-empty string")
        if not _is_finite_num(delta) or not (-1000.0 <= float(delta) <= 1000.0):
            errors.append(f"{prefix}.effect.delta must be in [-1000, 1000]")


def validate_law_dict(law: dict[str, Any]) -> list[str]:
    """Validate a declarative JSON law dictionary. Returns list of error messages."""
    errors: list[str] = []
    if not isinstance(law, dict):
        return ["law must be a JSON object"]

    lid = law.get("id")
    if not isinstance(lid, str) or not SAFE_LAW_ID.match(lid):
        errors.append(f"invalid law id: {lid!r}")

    for field in ("title", "text", "mechanics"):
        val = law.get(field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"law field {field!r} must be a non-empty string")

    if "god" in law and law["god"] is not None and not isinstance(law["god"], str):
        errors.append("law field 'god' must be a string or null")
    if "great" in law and not isinstance(law["great"], bool):
        errors.append("law field 'great' must be a bool")

    gifts = law.get("gifts")
    if gifts:
        errors.extend(validate_gifts(gifts))
    # A law that gives the hero something needs no rules for the world.
    fewest = 0 if gifts else 1
    rules = law.get("rules")
    if not isinstance(rules, list) or not (fewest <= len(rules) <= MAX_RULES_PER_LAW):
        errors.append(f"law 'rules' must be a list of 1-{MAX_RULES_PER_LAW} rule objects")
        return errors

    for idx, rule in enumerate(rules):
        prefix = f"rules[{idx}]"
        if not isinstance(rule, dict):
            errors.append(f"{prefix} must be a dict")
            continue
        hook = rule.get("hook")
        if not isinstance(hook, str) or hook not in HOOK_NAMES:
            errors.append(f"{prefix}.hook unknown: {hook!r}")
            continue
        prio = rule.get("priority", 50)
        if not _is_finite_num(prio) or not (0.0 <= float(prio) <= 100.0):
            errors.append(f"{prefix}.priority must be in [0, 100]")
        _validate_when(rule.get("when"), hook, prefix, errors)
        _validate_effect(rule.get("effect"), hook, prefix, errors)

    return errors


def law_metadata(law: dict[str, Any]) -> dict[str, Any]:
    """Return Codex/contract metadata summary for a declarative law dict."""
    hooks: dict[str, int] = {}
    for rule in law.get("rules", ()):
        if not isinstance(rule, dict):
            continue
        hook = rule.get("hook")
        if not isinstance(hook, str):
            continue
        prio = int(rule.get("priority", 50))
        if hook not in hooks or prio < hooks[hook]:
            hooks[hook] = prio
    return {
        "id": str(law.get("id", "")),
        "title": str(law.get("title", "")),
        "text": str(law.get("text", "")),
        "mechanics": str(law.get("mechanics", "")),
        "god": law.get("god"),
        "great": bool(law.get("great", False)),
        "hooks": hooks,
        **({"gifts": dict(law["gifts"])} if law.get("gifts") else {}),
    }


def load_json_laws(rules_dir: Path) -> list[dict[str, Any]]:
    """Load and validate all ``laws/law_*.json`` files inside ``rules_dir``."""
    laws_dir = Path(rules_dir) / "laws"
    if not laws_dir.is_dir():
        return []
    laws: list[dict[str, Any]] = []
    for fp in sorted(laws_dir.glob("law_*.json")):
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON in {fp.name}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError(f"{fp.name}: law must be a JSON object")
        errs = validate_law_dict(raw)
        if errs:
            raise ValueError(f"{fp.name}: {'; '.join(errs[:5])}")
        laws.append(raw)
    return laws


def write_law_json(laws_dir: Path, law: dict[str, Any]) -> Path:
    """Validate and write a single declarative law JSON file into ``laws_dir``."""
    errs = validate_law_dict(law)
    if errs:
        raise ValueError(f"Invalid law {law.get('id')!r}: {'; '.join(errs[:5])}")
    target_dir = Path(laws_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    out = target_dir / f"law_{law['id']}.json"
    out.write_text(json.dumps(law, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out


def _matches_when(
    when: dict[str, Any],
    hook_name: str,
    ctx_or_snap: Any,
    result: Any,
) -> bool:
    if not when:
        return True

    if isinstance(ctx_or_snap, Snapshot):
        actor: Snapshot | None = ctx_or_snap
        target: Snapshot | None = None
        ctx: Ctx | None = None
    else:
        ctx = ctx_or_snap
        actor = ctx.actor
        target = ctx.target

    if "actor_has_tag" in when:
        if actor is None or not actor.has_tag(str(when["actor_has_tag"])):
            return False
    if "actor_lacks_tag" in when:
        if actor is None or actor.has_tag(str(when["actor_lacks_tag"])):
            return False
    if "target_has_tag" in when:
        if target is None or not target.has_tag(str(when["target_has_tag"])):
            return False
    if "target_lacks_tag" in when:
        if target is None or target.has_tag(str(when["target_lacks_tag"])):
            return False
    if "actor_has_status" in when:
        if actor is None or not actor.has_status(str(when["actor_has_status"])):
            return False
    if "target_has_status" in when:
        if target is None or not target.has_status(str(when["target_has_status"])):
            return False

    if "actor_stat" in when:
        if actor is None:
            return False
        sval = actor.stat(str(when["actor_stat"]), 0.0)
        if "actor_stat_gte" in when and sval < float(when["actor_stat_gte"]):
            return False
        if "actor_stat_lte" in when and sval > float(when["actor_stat_lte"]):
            return False

    if "actor_hp_pct_gt" in when:
        if actor is None:
            return False
        hp_max = actor.stat("hp_max", 1.0)
        if actor.stat("hp", 0.0) <= hp_max * (float(when["actor_hp_pct_gt"]) / 100.0):
            return False
    if "actor_hp_pct_lt" in when:
        if actor is None:
            return False
        hp_max = actor.stat("hp_max", 1.0)
        if actor.stat("hp", 0.0) >= hp_max * (float(when["actor_hp_pct_lt"]) / 100.0):
            return False
    if when.get("actor_hp_below_max"):
        if actor is None or actor.stat("hp", 0.0) >= actor.stat("hp_max", 0.0):
            return False
    if "target_hp_pct_lt" in when:
        if target is None:
            return False
        hp_max = target.stat("hp_max", 1.0)
        if target.stat("hp", 0.0) >= hp_max * (float(when["target_hp_pct_lt"]) / 100.0):
            return False

    if "weapon_has_tag" in when:
        tag = str(when["weapon_has_tag"])
        tags: set[str] = set()
        if actor is not None:
            main = actor.equipment.get("main_hand", {})
            if isinstance(main, dict):
                tags.update(str(t) for t in main.get("tags", ()))
        if ctx is not None and isinstance(ctx.weapon, dict):
            tags.update(str(t) for t in ctx.weapon.get("tags", ()))
        if tag not in tags:
            return False

    if "item_has_tag" in when:
        tag = str(when["item_has_tag"])
        if ctx is None or not isinstance(ctx.item, dict):
            return False
        if tag not in {str(t) for t in ctx.item.get("tags", ())}:
            return False

    if "terrain_id" in when:
        if ctx is None or ctx.terrain_id != str(when["terrain_id"]):
            return False
    if "ability_id" in when:
        if ctx is None or ctx.ability_id != str(when["ability_id"]):
            return False

    if "result_has_op" in when:
        req_op = str(when["result_has_op"])
        if not isinstance(result, list):
            return False
        if not any(isinstance(op, dict) and op.get("op") == req_op for op in result):
            return False

    if "turn_mod" in when:
        if ctx is None:
            return False
        mod = int(when["turn_mod"])
        if ctx.turn <= 0 or ctx.turn % mod != 0:
            return False

    if "state_key" in when:
        if actor is None:
            return False
        raw_val = actor.state.get(str(when["state_key"]), 0)
        if not _is_finite_num(raw_val):
            return False
        val = int(raw_val)
        if "state_min" in when and val < int(when["state_min"]):
            return False
        if "state_mod" in when:
            eq = int(when.get("state_eq", 0))
            if val % int(when["state_mod"]) != eq:
                return False
        elif "state_eq" in when and val != int(when["state_eq"]):
            return False

    if "chance_pct" in when:
        if ctx is None or hook_name in SNAPSHOT_ONLY_HOOKS:
            return False
        if ctx.rng.random() * 100.0 >= float(when["chance_pct"]):
            return False

    return True


def _apply_effect(
    effect: dict[str, Any],
    hook_name: str,
    ctx_or_snap: Any,
    current: Any,
) -> Any:
    etype = str(effect["type"])
    if isinstance(ctx_or_snap, Snapshot):
        actor: Snapshot | None = ctx_or_snap
        target: Snapshot | None = None
    else:
        actor = ctx_or_snap.actor
        target = ctx_or_snap.target

    if hook_name in OPS_HOOKS:
        if not isinstance(current, list):
            return current
        if etype == "message":
            return [*current, ops.message(str(effect["text"]))]
        who = str(effect["who"])
        recipient = actor if who == "actor" else target
        if recipient is None:
            return current
        if etype == "damage":
            src_id = actor.id if actor is not None else None
            kind = str(effect.get("kind") or "physical")
            return [*current, ops.damage(recipient.id, float(effect["amount"]), kind, src_id)]
        if etype == "heal":
            stat = effect.get("stat")
            return [
                *current,
                ops.heal(recipient.id, float(effect["amount"]), str(stat) if stat else None),
            ]
        if etype == "mod_stat":
            op = ops.mod_stat(recipient.id, str(effect["stat"]), float(effect["delta"]))
            return [*current, op]
        if etype == "add_status":
            data: dict[str, Any] = {}
            if effect.get("status_dmg") is not None:
                data["dmg"] = float(effect["status_dmg"])
            return [
                *current,
                ops.add_status(recipient.id, str(effect["status_id"]), int(effect["turns"]), data),
            ]
        if etype == "remove_status":
            return [*current, ops.remove_status(recipient.id, str(effect["status_id"]))]
        if etype == "grant_xp":
            return [*current, ops.grant_xp(recipient.id, int(effect["amount"]))]
        return current

    if hook_name == "speed":
        val = float(current)
        if etype == "add_value":
            val += float(effect["delta"])
            lo = float(effect["min_val"]) if effect.get("min_val") is not None else 20.0
            hi = float(effect["max_val"]) if effect.get("max_val") is not None else 250.0
            return int(clamp(val, lo, hi))
        if etype == "mult_value":
            return int(clamp(val * float(effect["factor"]), 20.0, 250.0))
        return int(current)

    if hook_name == "price":
        val = float(current)
        if etype == "add_value":
            val += float(effect["delta"])
            lo = float(effect["min_val"]) if effect.get("min_val") is not None else 1.0
            hi = float(effect["max_val"]) if effect.get("max_val") is not None else 1_000_000.0
            return max(1, int(clamp(round(val), lo, hi)))
        if etype == "mult_value":
            return max(1, int(round(val * float(effect["factor"]))))
        return int(current)

    if hook_name == "skill_check" and etype == "skill_bonus":
        if not isinstance(current, dict):
            return current
        margin = int(current.get("margin", 0)) + int(round(float(effect["delta"])))
        updated = dict(current)
        updated["margin"] = margin
        updated["success"] = margin >= 0
        return updated

    if hook_name == "derive" and etype == "derive_add":
        if not isinstance(current, dict):
            return current
        key = str(effect["key"])
        updated = dict(current)
        updated[key] = float(updated.get(key, 0.0)) + float(effect["delta"])
        return updated

    return current


def run_law_hooks(
    laws: list[dict[str, Any]],
    hook_name: str,
    ctx_or_snap: Any,
    result: Any,
) -> Any:
    """Evaluate all declarative law rules matching ``hook_name`` in priority order."""
    entries: list[tuple[float, str, int, dict[str, Any]]] = []
    for law in laws:
        lid = str(law.get("id", ""))
        for ridx, rule in enumerate(law.get("rules", ())):
            if isinstance(rule, dict) and rule.get("hook") == hook_name:
                prio = float(rule.get("priority", 50))
                entries.append((prio, lid, ridx, rule))
    if not entries:
        return result
    entries.sort(key=lambda item: (item[0], item[1], item[2]))
    current = result
    for _, _, _, rule in entries:
        when = rule.get("when") or {}
        if _matches_when(when, hook_name, ctx_or_snap, current):
            current = _apply_effect(rule["effect"], hook_name, ctx_or_snap, current)
    return current
