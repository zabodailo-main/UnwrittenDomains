"""Prayer pipeline proposing, staging, validating, and applying declarative JSON law patches."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest, role_is_off
from udom.gen.validators.patch import validate_law_patch
from udom.gm.adjudicator import _call_provider
from udom.gods.codex import CodexEntry
from udom.gods.pantheon import get_god, rival_gods
from udom.gods.piety import PietyTracker
from udom.gods.religion import piety_tier, short_god_name
from udom.rules.client import RulesInterface
from udom.rules.content import CONTENT_NAME
from udom.rules.contract import run_contract_on_dir
from udom.rules.laws import write_law_json
from udom.rules.manifest import build_manifest, write_manifest
from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState

REFUSAL_MESSAGE = "The heavens will not bend so far."

OFFLINE_BOONS: dict[str, dict[str, Any]] = {
    "ward": {
        "action": "add",
        "law_id": "sanctuary_ward",
        "title": "The Law of the Sanctuary Ward",
        "text": "Those who step lightly recover a breath of life.",
        "mechanics": "Heals +1 HP at the end of every 10th turn when hurt.",
        "god_reply": "May stone and vow keep your blood within you.",
        "piety_cost": 10,
        "rules": [
            {
                "hook": "on_turn",
                "priority": 40,
                "when": {"turn_mod": 10, "actor_hp_below_max": True},
                "effect": {"type": "heal", "who": "actor", "amount": 1, "stat": "hp"},
            }
        ],
    },
    "keen": {
        "action": "add",
        "law_id": "keen_steel",
        "title": "The Law of Keen Steel",
        "text": "An honest strike bites deeper when the blade is blessed.",
        "mechanics": "Adds +1 physical damage on damaging melee hits.",
        "god_reply": "Go forth; may your edge never turn.",
        "piety_cost": 12,
        "rules": [
            {
                "hook": "melee",
                "priority": 60,
                "when": {"result_has_op": "damage"},
                "effect": {"type": "damage", "who": "target", "amount": 1, "kind": "physical"},
            }
        ],
    },
    "step": {
        "action": "add",
        "law_id": "pilgrim_pace",
        "title": "The Law of the Pilgrim's Pace",
        "text": "The faithful move briskly along unwritten roads.",
        "mechanics": "Grants +5 speed to actors.",
        "god_reply": "The road shortens before steadfast feet.",
        "piety_cost": 10,
        "rules": [
            {
                "hook": "speed",
                "priority": 50,
                "when": {},
                "effect": {"type": "add_value", "delta": 5},
            }
        ],
    },
}


@dataclass
class PrayerResult:
    """Outcome of praying at an altar."""

    accepted: bool
    message: str
    new_version: int | None = None
    new_rules_dir: Path | None = None
    law_id: str = ""
    errors: list[str] = field(default_factory=list)
    used_ai: bool = False


def select_offline_boon(prayer_text: str, god_id: str) -> dict[str, Any]:
    """Choose a curated offline declarative boon matching keywords in ``prayer_text``."""
    low = prayer_text.lower()
    if any(k in low for k in ("blade", "sword", "strike", "damage", "strength", "kill")):
        base = OFFLINE_BOONS["keen"]
    elif any(k in low for k in ("fast", "speed", "haste", "swift", "step", "run")):
        base = OFFLINE_BOONS["step"]
    else:
        base = OFFLINE_BOONS["ward"]
    return {
        **base,
        "god": god_id,
        "rules": json.loads(json.dumps(base["rules"])),
    }


def stage_law_patch(
    source_rules_dir: Path,
    versions_root: Path,
    patch: dict[str, Any],
    *,
    sanitized_id: str,
    new_version: int,
    god_id: str | None = None,
) -> Path:
    """Copy laws and content pack into staging ``v{new_version}``, apply patch, write manifest."""
    staging = Path(versions_root) / f"v{new_version}"
    if staging.exists():
        shutil.rmtree(staging)
    laws_dst = staging / "laws"
    laws_dst.mkdir(parents=True, exist_ok=True)
    src_laws = Path(source_rules_dir) / "laws"
    if src_laws.is_dir():
        for jf in sorted(src_laws.glob("law_*.json")):
            shutil.copy2(jf, laws_dst / jf.name)
    content = Path(source_rules_dir) / CONTENT_NAME
    if content.is_file():
        shutil.copy2(content, staging / CONTENT_NAME)

    action = str(patch["action"]).lower()
    law_file = laws_dst / f"law_{sanitized_id}.json"
    if action == "remove":
        if law_file.is_file():
            law_file.unlink()
    else:
        law_obj = {
            "id": sanitized_id,
            "title": str(patch.get("title", sanitized_id)),
            "text": str(patch.get("text", "")),
            "mechanics": str(patch.get("mechanics", "")),
            "god": patch.get("god", god_id),
            "great": False,
            "rules": list(patch.get("rules", ())),
        }
        write_law_json(laws_dst, law_obj)

    manifest = build_manifest(
        staging,
        version=new_version,
        parent=max(0, new_version - 1),
        created_by="prayer",
    )
    write_manifest(staging, manifest)
    return staging


def pray_at_altar(
    state: GameState,
    god_id: str,
    prayer_text: str,
    rules: RulesInterface,
    *,
    source_rules_dir: Path,
    versions_root: Path,
    tracker: PietyTracker | None = None,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    model: str = "",
) -> PrayerResult:
    """Execute the full prayer flow: guardrails -> stage JSON -> contract -> commit."""
    pt = tracker or PietyTracker(rules.define())
    ok, reason = pt.can_pray(state, god_id)
    if not ok:
        state.add_message(reason)
        return PrayerResult(False, reason, errors=[reason])

    active_laws = rules.laws_metadata()
    god = get_god(state.pantheon, god_id) or {"id": god_id, "name": god_id}
    patch: dict[str, Any] | None = None
    used_ai = False

    can_call_ai = (
        provider is not None
        and not state.offline_mode
        and not role_is_off(provider, "law_patch")
        and (budget is None or budget.can_spend("law_patch"))
    )
    if can_call_ai and provider is not None:
        prompt = render_prompt(
            "law_patch",
            god=json.dumps(god, sort_keys=True),
            active_laws=json.dumps(active_laws, sort_keys=True),
            prayer_text=prayer_text.strip(),
        )
        req = AIRequest(
            role="law_patch",
            kind="law_patch",
            schema_id="law_patch",
            prompt=prompt,
            model=model,
            max_latency_s=60.0,
        )
        try:
            resp = _call_provider(provider, req)
            if budget is not None:
                budget.record("law_patch", resp.usage)
            if isinstance(resp.data, dict) and resp.data.get("action"):
                patch = resp.data
                used_ai = True
        except Exception:
            patch = None

    if patch is None:
        patch = select_offline_boon(prayer_text, god_id)

    guard = validate_law_patch(patch, active_laws, god_id=god_id)
    if not guard.ok:
        pt.mark_prayed(god_id, state.turn, halved=True)
        state.add_message(REFUSAL_MESSAGE)
        return PrayerResult(
            False,
            REFUSAL_MESSAGE,
            law_id=guard.sanitized_id,
            errors=guard.errors,
            used_ai=used_ai,
        )

    new_version = int(state.rules_version) + 1
    staging = stage_law_patch(
        source_rules_dir,
        versions_root,
        patch,
        sanitized_id=guard.sanitized_id,
        new_version=new_version,
        god_id=god_id,
    )

    contract = run_contract_on_dir(staging, fuzz_iters=20)
    if not contract.ok:
        shutil.rmtree(staging, ignore_errors=True)
        pt.mark_prayed(god_id, state.turn, halved=True)
        state.add_message(REFUSAL_MESSAGE)
        return PrayerResult(
            False,
            REFUSAL_MESSAGE,
            law_id=guard.sanitized_id,
            errors=contract.failures[:8],
            used_ai=used_ai,
        )

    # Accept: commit rules version, Codex entry, piety cost, rival wrath, and chronicle.
    raw_cost = max(0, int(patch.get("piety_cost", 10) or 10))
    before_piety = int(state.piety.get(god_id, 0))
    cur_tier = piety_tier(before_piety)
    if raw_cost > 0 and cur_tier.rank >= 3:
        piety_cost = max(4, int(round(raw_cost * 0.6)))
    elif raw_cost > 0 and cur_tier.rank >= 2:
        piety_cost = max(5, int(round(raw_cost * 0.75)))
    else:
        piety_cost = raw_cost
    if piety_cost:
        after_piety = pt.adjust(state, god_id, -piety_cost)
    else:
        after_piety = before_piety
    for rid in rival_gods(state.pantheon, god_id):
        pt.adjust(state, rid, -4)
    pt.mark_prayed(god_id, state.turn, halved=False)
    disc = f", tier discount from {raw_cost}" if piety_cost < raw_cost else ""
    state.add_message(
        f"Prayer to {short_god_name(god)} ({cur_tier.label}): "
        f"favor {before_piety:+d}->{after_piety:+d} (cost -{piety_cost}{disc})",
        importance="math",
    )

    old_law = next((lw for lw in active_laws if lw.get("id") == guard.sanitized_id), None)
    state.rules_version = new_version
    state.rules_dir = str(staging)
    entry = CodexEntry(
        version=new_version,
        action=str(patch["action"]).lower(),
        law_id=guard.sanitized_id,
        title=str(patch.get("title", guard.sanitized_id)),
        turn=state.turn,
        god_id=god_id,
        old_text=str(old_law.get("text", "")) if old_law else "",
        new_text=str(patch.get("text", "")),
        mechanics=str(patch.get("mechanics", "")),
    )
    state.codex_history.append(entry.to_dict())

    reply = str(patch.get("god_reply") or "The world bends slightly to your prayer.")
    state.add_message(reply, importance="high")
    append_event(
        state,
        "pray",
        f"Prayed to {god.get('name', god_id)}: {prayer_text.strip()[:100]}",
        actors=[f"e:{state.player_id}", f"god:{god_id}"],
        weight=0.85,
        tags=["pray", god_id],
    )
    append_event(
        state,
        "law_change",
        f"v{new_version}: {entry.action} {entry.title}",
        actors=[f"god:{god_id}"],
        weight=0.95,
        tags=["law_change", entry.action, entry.law_id],
    )
    return PrayerResult(
        True,
        reply,
        new_version=new_version,
        new_rules_dir=staging,
        law_id=guard.sanitized_id,
        used_ai=used_ai,
    )
