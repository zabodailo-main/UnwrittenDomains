"""Prayer pipeline proposing, staging, validating, and applying single-law patches."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.engine.ops import apply_ops
from udom.gen.validators.patch import validate_law_patch
from udom.gm.adjudicator import _call_provider
from udom.gods.codex import CodexEntry
from udom.gods.pantheon import get_god, rival_gods
from udom.gods.piety import PietyTracker
from udom.rules.api import ops as api_ops
from udom.rules.client import RulesInterface
from udom.rules.contract import run_contract_on_dir
from udom.rules.gate import check_ruleset_dir
from udom.rules.manifest import build_manifest, write_manifest
from udom.sandbox.bwrap import BwrapUnavailableError, SandboxError, is_bwrap_available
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
        "code": (
            '"""Prayer boon: The Law of the Sanctuary Ward."""\n\n'
            "from __future__ import annotations\n\n"
            "from udom_api import Ctx, ops\n\n"
            "LAW = {\n"
            '    "id": "sanctuary_ward",\n'
            '    "title": "The Law of the Sanctuary Ward",\n'
            '    "text": "Those who step lightly recover a breath of life.",\n'
            '    "mechanics": "Heals +1 HP at the end of every 10th turn when hurt.",\n'
            '    "god": "{god_id}",\n'
            '    "great": False,\n'
            '    "hooks": {"on_turn": 40},\n'
            "}\n\n\n"
            "def on_turn(ctx: Ctx, result: list[dict]) -> list[dict]:\n"
            "    actor = ctx.actor\n"
            "    if actor is None or ctx.turn <= 0 or ctx.turn % 10 != 0:\n"
            "        return result\n"
            '    if actor.stat("hp", 0.0) < actor.stat("hp_max", 0.0):\n'
            '        return [*result, ops.heal(actor.id, 1, "hp")]\n'
            "    return result\n"
        ),
    },
    "keen": {
        "action": "add",
        "law_id": "keen_steel",
        "title": "The Law of Keen Steel",
        "text": "An honest strike bites deeper when the blade is blessed.",
        "mechanics": "Adds +1 physical damage on damaging melee hits.",
        "god_reply": "Go forth; may your edge never turn.",
        "piety_cost": 12,
        "code": (
            '"""Prayer boon: The Law of Keen Steel."""\n\n'
            "from __future__ import annotations\n\n"
            "from udom_api import Ctx, ops\n\n"
            "LAW = {\n"
            '    "id": "keen_steel",\n'
            '    "title": "The Law of Keen Steel",\n'
            '    "text": "An honest strike bites deeper when the blade is blessed.",\n'
            '    "mechanics": "Adds +1 physical damage on damaging melee hits.",\n'
            '    "god": "{god_id}",\n'
            '    "great": False,\n'
            '    "hooks": {"melee": 60},\n'
            "}\n\n\n"
            "def melee(ctx: Ctx, result: list[dict]) -> list[dict]:\n"
            "    actor = ctx.actor\n"
            "    target = ctx.target\n"
            "    if actor is None or target is None:\n"
            "        return result\n"
            '    if not any(op.get("op") == "damage" for op in result):\n'
            "        return result\n"
            '    return [*result, ops.damage(target.id, 1, "physical", actor.id)]\n'
        ),
    },
    "step": {
        "action": "add",
        "law_id": "pilgrim_pace",
        "title": "The Law of the Pilgrim's Pace",
        "text": "The faithful move briskly along unwritten roads.",
        "mechanics": "Grants +5 speed to actors.",
        "god_reply": "The road shortens before steadfast feet.",
        "piety_cost": 10,
        "code": (
            '"""Prayer boon: The Law of the Pilgrim\'s Pace."""\n\n'
            "from __future__ import annotations\n\n"
            "from udom_api import Snapshot\n\n"
            "LAW = {\n"
            '    "id": "pilgrim_pace",\n'
            '    "title": "The Law of the Pilgrim\'s Pace",\n'
            '    "text": "The faithful move briskly along unwritten roads.",\n'
            '    "mechanics": "Grants +5 speed to actors.",\n'
            '    "god": "{god_id}",\n'
            '    "great": False,\n'
            '    "hooks": {"speed": 50},\n'
            "}\n\n\n"
            "def speed(e: Snapshot, value: int) -> int:\n"
            "    return int(value) + 5\n"
        ),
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
    """Choose a curated offline boon matching keywords in ``prayer_text``."""
    low = prayer_text.lower()
    if any(k in low for k in ("blade", "sword", "strike", "damage", "strength", "kill")):
        base = OFFLINE_BOONS["keen"]
    elif any(k in low for k in ("fast", "speed", "haste", "swift", "step", "run")):
        base = OFFLINE_BOONS["step"]
    else:
        base = OFFLINE_BOONS["ward"]
    return {
        **base,
        "code": str(base["code"]).replace("{god_id}", god_id),
    }


def stage_law_patch(
    source_rules_dir: Path,
    versions_root: Path,
    patch: dict[str, Any],
    *,
    sanitized_id: str,
    new_version: int,
) -> Path:
    """Copy ``source_rules_dir`` into staging ``v{new_version}``, apply patch, write manifest."""
    staging = Path(versions_root) / f"v{new_version}"
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(
        Path(source_rules_dir),
        staging,
        ignore=shutil.ignore_patterns("__pycache__", "manifest.json"),
    )
    laws_dir = staging / "laws"
    laws_dir.mkdir(parents=True, exist_ok=True)
    action = str(patch["action"]).lower()
    law_file = laws_dir / f"law_{sanitized_id}.py"
    if action == "remove":
        if law_file.is_file():
            law_file.unlink()
    else:
        law_file.write_text(str(patch["code"]), encoding="utf-8")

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
    model: str = "gemini-4-neon-medium",
    require_sandbox: bool = True,
) -> PrayerResult:
    """Execute the full prayer flow: guardrails -> stage -> AST gate -> contract -> commit."""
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
    )

    gate = check_ruleset_dir(staging)
    if not gate.ok:
        shutil.rmtree(staging, ignore_errors=True)
        pt.mark_prayed(god_id, state.turn, halved=True)
        state.add_message(REFUSAL_MESSAGE)
        return PrayerResult(
            False,
            REFUSAL_MESSAGE,
            law_id=guard.sanitized_id,
            errors=[v.format() for v in gate.violations[:8]],
            used_ai=used_ai,
        )

    bwrap_ok, _ = is_bwrap_available()
    if require_sandbox or bwrap_ok:
        try:
            contract = run_contract_on_dir(staging, fuzz_iters=20)
        except (BwrapUnavailableError, SandboxError) as exc:
            shutil.rmtree(staging, ignore_errors=True)
            pt.mark_prayed(god_id, state.turn, halved=True)
            state.add_message(REFUSAL_MESSAGE)
            return PrayerResult(
                False,
                REFUSAL_MESSAGE,
                law_id=guard.sanitized_id,
                errors=[str(exc)],
                used_ai=used_ai,
            )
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
    piety_cost = max(0, int(patch.get("piety_cost", 10) or 10))
    if piety_cost:
        pt.adjust(state, god_id, -piety_cost)
    for rid in rival_gods(state.pantheon, god_id):
        pt.adjust(state, rid, -4)
    pt.mark_prayed(god_id, state.turn, halved=False)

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


def pray_stock_blessing(
    state: GameState,
    god_id: str,
    prayer_text: str,
    rules: RulesInterface,
    *,
    tracker: PietyTracker | None = None,
) -> PrayerResult:
    """Grant a stock-safe altar blessing without modifying Python rules files.

    Used on hosts without ``bwrap`` (such as macOS) so altar prayers still work
    in AI World + Stock Rules mode without executing generated Python code.
    """
    rdef = rules.define()
    pt = tracker or PietyTracker(rdef)
    ok, reason = pt.can_pray(state, god_id)
    if not ok:
        state.add_message(reason)
        return PrayerResult(False, reason, errors=[reason])

    boon = select_offline_boon(prayer_text, god_id)
    piety_cost = max(0, int(boon.get("piety_cost", 10) or 10))
    pt.adjust(state, god_id, -piety_cost)
    for rid in rival_gods(state.pantheon, god_id):
        pt.adjust(state, rid, -4)
    pt.mark_prayed(god_id, state.turn, halved=False)

    life_stat = str(rdef.get("life_stat", "hp"))
    player = state.player()
    bless_ops = [api_ops.heal(player.id, 12, life_stat)]
    if "pp" in player.stats:
        bless_ops.append(api_ops.heal(player.id, 10, "pp"))
    apply_ops(state, bless_ops, rdef)

    god = get_god(state.pantheon, god_id) or {"id": god_id, "name": god_id}
    reply = str(boon.get("god_reply") or "A quiet grace restores your strength.")
    state.add_message(f"{reply} (Vitality & Spirit restored.)", importance="high")
    append_event(
        state,
        "pray",
        f"Prayed to {god.get('name', god_id)}: {prayer_text.strip()[:100]}",
        actors=[f"e:{state.player_id}", f"god:{god_id}"],
        weight=0.85,
        tags=["pray", god_id],
    )
    return PrayerResult(True, reply, law_id=str(boon.get("law_id", "")))
