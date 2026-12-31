"""Prayer pipeline proposing, staging, validating, and applying declarative JSON law patches."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest, role_is_off
from udom.gen.validators.patch import MAX_ACTIVE_LAWS, validate_law_patch
from udom.gen.validators.ruleset import sanitize_law_id
from udom.gm.adjudicator import _call_provider
from udom.gods.codex import CodexEntry
from udom.gods.pantheon import get_god, rival_gods
from udom.gods.piety import PRAYER_RIVAL_LOSS, PietyTracker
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
    "letters": {
        "action": "add",
        "law_id": "open_page",
        "title": "The Law of the Open Page",
        "text": "No page stays shut to the faithful.",
        "mechanics": "You can read, whatever you are.",
        "god_reply": "Look again. The marks are words now.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"skill": "reading", "ranks": 2},
    },
    "lesson": {
        "action": "add",
        "law_id": "hidden_lesson",
        "title": "The Law of the Hidden Lesson",
        "text": "A god teaches in one night what takes others years.",
        "mechanics": "You gain 2 ranks in a random skill.",
        "god_reply": "Sleep. You will wake knowing more.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"skill": "random", "ranks": 2},
    },
    "insight": {
        "action": "add",
        "law_id": "clear_eye",
        "title": "The Law of the Clear Eye",
        "text": "Nothing hides its nature from the faithful.",
        "mechanics": "You recognize unknown things more often.",
        "god_reply": "See things as I see them.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"insight": 20},
    },
    "sight": {
        "action": "add",
        "law_id": "far_lamp",
        "title": "The Law of the Far Lamp",
        "text": "The dark steps back from the faithful.",
        "mechanics": "You see 2 tiles farther.",
        "god_reply": "I will hold the lamp.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"sight": 2},
    },
    "thrift": {
        "action": "add",
        "law_id": "full_bowl",
        "title": "The Law of the Full Bowl",
        "text": "A little bread lasts the faithful long.",
        "mechanics": "You grow hungry and thirsty more slowly.",
        "god_reply": "Eat little and walk far.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"thrift": 30},
    },
    "luck": {
        "action": "add",
        "law_id": "open_hand",
        "title": "The Law of the Open Hand",
        "text": "The road leaves gifts for the faithful.",
        "mechanics": "You find more and better loot.",
        "god_reply": "Look where others don't.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"loot_luck": 15},
    },
    "study": {
        "action": "add",
        "law_id": "hard_road",
        "title": "The Law of the Hard Road",
        "text": "Every fight teaches the faithful something.",
        "mechanics": "You learn more from each kill.",
        "god_reply": "Let your enemies teach you.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"xp_pct": 15},
    },
    "vigor": {
        "action": "add",
        "law_id": "deep_root",
        "title": "The Law of the Deep Root",
        "text": "The faithful are hard to fell.",
        "mechanics": "You have more HP.",
        "god_reply": "Stand like an old tree.",
        "piety_cost": 15,
        "rules": [],
        "gifts": {"hp_max": 10},
    },
    "breath": {
        "action": "add",
        "law_id": "last_breath",
        "title": "The Law of the Last Breath",
        "text": "Death must ask twice for the faithful.",
        "mechanics": "Now and then you survive a deadly blow.",
        "god_reply": "Not yet. Get up.",
        "piety_cost": 25,
        "rules": [],
        "gifts": {"last_breath": 1},
    },
}

# Which words ask for which gift. The first fit counts.
_GIFT_WORDS: tuple[tuple[str, str], ...] = (
    ("letters", r"read|reading|letters|literate|books?|scrolls?"),
    ("insight", r"recogni[sz]e|identify|appraisal|unknown"),
    ("lesson", r"skills?|teach|talent|knowledge|craft"),
    ("study", r"experience|xp|learn|wisdom"),
    ("breath", r"death|dying|die|survive|last breath|resurrect"),
    ("vigor", r"tough|tougher|endurance|vigou?r|hit points|hp"),
    ("sight", r"sight|see|eyes?|darkness|dark"),
    ("thrift", r"hunger|hungry|thirst|thirsty|food|water|starv\w+"),
    ("luck", r"luck|lucky|loot|treasure|fortune"),
)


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
    asked = next((k for k, words in _GIFT_WORDS if re.search(rf"\b(?:{words})\b", low)), "")
    if asked:
        base = OFFLINE_BOONS[asked]
    elif any(k in low for k in ("blade", "sword", "strike", "damage", "strength", "kill")):
        base = OFFLINE_BOONS["keen"]
    elif any(k in low for k in ("fast", "speed", "haste", "swift", "step", "run")):
        base = OFFLINE_BOONS["step"]
    else:
        base = OFFLINE_BOONS["ward"]
    return {
        **base,
        "god": god_id,
        **json.loads(json.dumps({k: base[k] for k in ("rules", "gifts") if k in base})),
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
            **({"gifts": dict(patch["gifts"])} if patch.get("gifts") else {}),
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


_QUEST_OFFLINE_BOONS: tuple[dict[str, Any], ...] = (
    {
        "base_id": "ward",
        "label": "Ward",
        "text": "Those who serve faithfully recover a breath of life.",
        "mechanics": "Heals +1 HP at the end of every 10th turn when hurt.",
        "god_reply": "May my ward knit your flesh on the long road.",
        "rules": [
            {
                "hook": "on_turn",
                "priority": 40,
                "when": {"turn_mod": 10, "actor_hp_below_max": True},
                "effect": {"type": "heal", "who": "actor", "amount": 1, "stat": "hp"},
            }
        ],
    },
    {
        "base_id": "lesson",
        "label": "Lesson",
        "text": "Those who serve learn what no master could teach them.",
        "mechanics": "You gain 2 ranks in a random skill.",
        "god_reply": "You served me well. Now know what I know.",
        "rules": [],
        "gifts": {"skill": "random", "ranks": 2},
    },
    {
        "base_id": "keen",
        "label": "Edge",
        "text": "An oath-bound strike bites deeper when the offering is accepted.",
        "mechanics": "Adds +1 physical damage on damaging melee hits.",
        "god_reply": "Take my sharpness; may your edge never turn.",
        "rules": [
            {
                "hook": "melee",
                "priority": 60,
                "when": {"result_has_op": "damage"},
                "effect": {"type": "damage", "who": "target", "amount": 1, "kind": "physical"},
            }
        ],
    },
    {
        "base_id": "breath",
        "label": "Last Breath",
        "text": "Death must ask twice for a proven servant.",
        "mechanics": "Now and then you survive a deadly blow.",
        "god_reply": "I am not done with you. Get up when you fall.",
        "rules": [],
        "gifts": {"last_breath": 1},
    },
    {
        "base_id": "step",
        "label": "Stride",
        "text": "The consecrated move swiftly along unwritten roads.",
        "mechanics": "Grants +5 speed to actors.",
        "god_reply": "My wind rides behind your heels.",
        "rules": [
            {
                "hook": "speed",
                "priority": 50,
                "when": {},
                "effect": {"type": "add_value", "delta": 5},
            }
        ],
    },
    {
        "base_id": "bargain",
        "label": "Tithe",
        "text": "Merchants soften their terms before the favored.",
        "mechanics": "Multiplies trade prices by 0.9.",
        "god_reply": "Gold bends lightly where my seal is seen.",
        "rules": [
            {
                "hook": "price",
                "priority": 50,
                "when": {},
                "effect": {"type": "mult_value", "factor": 0.9},
            }
        ],
    },
    {
        "base_id": "precision",
        "label": "Clarity",
        "text": "Steady hands answer the call of a witnessing god.",
        "mechanics": "Grants +2 bonus to skill checks.",
        "god_reply": "See clearly, and your craft will hold.",
        "rules": [
            {
                "hook": "skill_check",
                "priority": 50,
                "when": {},
                "effect": {"type": "skill_bonus", "delta": 2},
            }
        ],
    },
    {
        "base_id": "well",
        "label": "Wellspring",
        "text": "Devotion refills the spirit between battles.",
        "mechanics": "Restores +1 PP every 12th turn.",
        "god_reply": "Let a quiet trickle of power remain with you.",
        "rules": [
            {
                "hook": "on_turn",
                "priority": 45,
                "when": {"turn_mod": 12},
                "effect": {"type": "heal", "who": "actor", "amount": 1, "stat": "pp"},
            }
        ],
    },
)


def select_quest_boon(god: dict[str, Any], active_laws: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a personalized declarative World Law reward for a deity quest."""
    god_id = str(god.get("id", "god"))
    gshort = short_god_name(god)
    god_slug = sanitize_law_id(gshort.lower().replace(" ", "_") or god_id)[:20]
    existing = {str(law.get("id", "")) for law in active_laws}
    chosen: dict[str, Any] | None = None
    law_id = ""
    for boon in _QUEST_OFFLINE_BOONS:
        cand = sanitize_law_id(f"{god_slug}_{boon['base_id']}"[:40])
        if cand not in existing:
            chosen = boon
            law_id = cand
            break
    if chosen is None:
        chosen = _QUEST_OFFLINE_BOONS[len(existing) % len(_QUEST_OFFLINE_BOONS)]
        suffix = 2
        while True:
            cand = sanitize_law_id(f"{god_slug}_{chosen['base_id']}_{suffix}"[:40])
            if cand not in existing:
                law_id = cand
                break
            suffix += 1
    return {
        "action": "add",
        "law_id": law_id,
        "title": f"The Law of {gshort}'s {chosen['label']}",
        "text": str(chosen["text"]),
        "mechanics": str(chosen["mechanics"]),
        "god": god_id,
        "god_reply": str(chosen["god_reply"]),
        "piety_cost": 0,
        **json.loads(json.dumps({k: chosen[k] for k in ("rules", "gifts") if k in chosen})),
    }


def _ask_for_law(
    provider: AIProvider,
    budget: BudgetManager | None,
    prompt: str,
    model: str,
    active_laws: list[dict[str, Any]],
    god_id: str,
) -> dict[str, Any] | None:
    """Return the law that the AI proposes. A malformed one gets a second try."""
    patch: dict[str, Any] | None = None
    repair = ""
    for _ in range(2):
        req = AIRequest(
            role="law_patch",
            kind="law_patch",
            schema_id="law_patch",
            prompt=prompt + repair,
            model=model,
            max_latency_s=60.0,
        )
        try:
            resp = _call_provider(provider, req)
            if budget is not None:
                budget.record("law_patch", resp.usage)
        except Exception:
            break
        if not isinstance(resp.data, dict) or not resp.data.get("action"):
            break
        patch = resp.data
        guard = validate_law_patch(patch, active_laws, god_id=god_id)
        if not guard.malformed or not (budget is None or budget.can_spend("law_patch")):
            break
        repair = (
            f"\n\nYour last answer was:\n{json.dumps(patch)}\n\nIt can't be used: "
            f"{'; '.join(guard.errors[:6])}. Return the whole law again with this corrected."
        )
    return patch


def grant_quest_law(
    state: GameState,
    god_id: str,
    reason_text: str,
    rules: RulesInterface,
    *,
    source_rules_dir: Path,
    versions_root: Path,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    model: str = "",
) -> PrayerResult:
    """Grant a deity's declarative World Law as a quest reward without prayer cooldown or cost."""
    active_laws = rules.laws_metadata()
    god = get_god(state.pantheon, god_id) or {"id": god_id, "name": god_id}
    gname = str(god.get("name", god_id))
    if len(active_laws) >= MAX_ACTIVE_LAWS:
        msg = f"{gname} cannot etch another law right now."
        state.add_message(msg)
        return PrayerResult(False, msg, errors=["active law cap reached"])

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
            prayer_text=reason_text.strip(),
        )
        patch = _ask_for_law(provider, budget, prompt, model, active_laws, god_id)
        if patch is not None and patch["action"] != "add":
            patch = None
        used_ai = patch is not None

    if patch is None or not validate_law_patch(patch, active_laws, god_id=god_id).ok:
        patch = select_quest_boon(god, active_laws)
        used_ai = False

    guard = validate_law_patch(patch, active_laws, god_id=god_id)
    if not guard.ok:
        return PrayerResult(False, REFUSAL_MESSAGE, law_id=guard.sanitized_id, errors=guard.errors)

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
    if not contract.ok and used_ai:
        shutil.rmtree(staging, ignore_errors=True)
        patch = select_quest_boon(god, active_laws)
        used_ai = False
        guard = validate_law_patch(patch, active_laws, god_id=god_id)
        if not guard.ok:
            return PrayerResult(
                False, REFUSAL_MESSAGE, law_id=guard.sanitized_id, errors=guard.errors
            )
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
        return PrayerResult(
            False,
            REFUSAL_MESSAGE,
            law_id=guard.sanitized_id,
            errors=contract.failures[:8],
            used_ai=used_ai,
        )

    state.rules_version = new_version
    state.rules_dir = str(staging)
    entry = CodexEntry(
        version=new_version,
        action="add",
        law_id=guard.sanitized_id,
        title=str(patch.get("title", guard.sanitized_id)),
        turn=state.turn,
        god_id=god_id,
        old_text="",
        new_text=str(patch.get("text", "")),
        mechanics=str(patch.get("mechanics", "")),
    )
    state.codex_history.append(entry.to_dict())
    reply = str(patch.get("god_reply") or f"{gname} etches a new law into the world.")
    state.add_message(reply, importance="high")
    append_event(
        state,
        "law_change",
        f"v{new_version}: add {entry.title} (quest reward)",
        actors=[f"god:{god_id}"],
        weight=0.95,
        tags=["law_change", "add", entry.law_id, "quest"],
    )
    return PrayerResult(
        True,
        reply,
        new_version=new_version,
        new_rules_dir=staging,
        law_id=guard.sanitized_id,
        used_ai=used_ai,
    )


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
        patch = _ask_for_law(provider, budget, prompt, model, active_laws, god_id)
        used_ai = patch is not None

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
        pt.adjust(state, rid, -PRAYER_RIVAL_LOSS)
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
