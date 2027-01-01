"""Free-text action adjudication returning and applying validated outcome ops."""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.engine.ops import VALID_OPS, OpApplyResult, apply_ops
from udom.engine.skills import collect_available_skills
from udom.gm.compact import fit, slim
from udom.gm.context import pack_gm_context
from udom.rules.api import Ctx
from udom.rules.api import Rng as ApiRng
from udom.rules.client import RulesInterface, snapshot_entity
from udom.story.chronicle import append_event
from udom.story.state import StoryState

if TYPE_CHECKING:
    from udom.engine.game import GameState

GM_EXTRA_OPS: frozenset[str] = frozenset(
    {
        "check",
        "start_dialogue",
        "faction",
        "quest_update",
        "thread_touch",
        "transform_terrain",
        "impossible",
    }
)
ALLOWED_GM_OPS: frozenset[str] = VALID_OPS | GM_EXTRA_OPS
MAX_GM_OPS = 10
MAX_GM_CALLS_PER_TURN = 2
MIN_GM_INTERVAL_S = 1.0

_KEYWORD_SKILL_RULES: tuple[tuple[tuple[str, ...], str, int], ...] = (
    (
        ("persuade", "convince", "bargain", "bribe", "plead", "negotiate", "lie", "bluff"),
        "persuasion",
        12,
    ),
    (("intimidate", "threaten", "roar", "scare", "demand"), "str", 13),
    (
        ("climb", "jump", "leap", "force", "break", "smash", "pry", "push", "lift", "kick"),
        "athletics",
        12,
    ),
    (("sneak", "hide", "steal", "dodge", "slip"), "stealth", 12),
    (("pick", "lock", "disarm"), "lockpicking", 12),
    (("bandage", "treat", "heal", "splint"), "first_aid", 12),
    (("forage", "hunt", "camp", "shelter"), "survival", 12),
    (("scavenge", "salvage", "rummage"), "scavenging", 12),
    (("inspect", "search", "examine", "listen", "track", "trace"), "perception", 11),
    (("study", "decipher", "read"), "lore", 11),
    (("pray", "bless", "sense", "meditate", "resist", "calm", "chant"), "wil", 11),
)


@dataclass
class GMAdjudicationResult:
    """Result of adjudicating a single free-text GM action."""

    narration: str
    ops_applied: int = 0
    ops_rejected: list[str] = field(default_factory=list)
    checks_run: list[dict[str, Any]] = field(default_factory=list)
    dialogue_npc_id: str | None = None
    used_ai: bool = False
    rate_limited: bool = False


class GMRateLimiter:
    """Simple per-turn and optional wall-clock rate limiter for live GM calls."""

    def __init__(
        self,
        *,
        max_per_turn: int = MAX_GM_CALLS_PER_TURN,
        min_interval_s: float = 0.0,
    ) -> None:
        self.max_per_turn = max(1, int(max_per_turn))
        self.min_interval_s = max(0.0, float(min_interval_s))
        self._last_turn: int | None = None
        self._turn_count: int = 0
        self._last_ts: float = 0.0

    def allow(self, turn: int, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        if self._last_turn == turn and self._turn_count >= self.max_per_turn:
            return False
        if (
            self.min_interval_s > 0
            and self._last_ts > 0
            and (ts - self._last_ts) < self.min_interval_s
        ):
            return False
        return True

    def record(self, turn: int, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        if self._last_turn != turn:
            self._last_turn = turn
            self._turn_count = 0
        self._turn_count += 1
        self._last_ts = ts


def _call_provider(provider: AIProvider, req: AIRequest) -> Any:
    """Invoke ``provider.generate(req)`` supporting both async and sync backends."""
    res = provider.generate(req)
    if inspect.isawaitable(res):
        return asyncio.run(res)
    return res


def classify_action_skill(action_text: str) -> tuple[str, int]:
    """Deterministic keyword-to-skill mapping for offline GM checks."""
    low = action_text.lower()
    for keywords, stat_key, dc in _KEYWORD_SKILL_RULES:
        if any(kw in low for kw in keywords):
            return stat_key, dc
    return "wil", 11


def _name_checked_skill(math: str, state: GameState, rules: RulesInterface) -> str:
    """Call the skill in a check's math what it is called in this world."""
    for skill in collect_available_skills(rules.define(), state.world_concept):
        math = math.replace(f"Check {skill['id']}:", f"Check {skill['name']}:", 1)
    return math


def fallback_adjudicate(action_text: str, danger: int = 1) -> dict[str, Any]:
    """Produce a safe, deterministic offline ``gm_outcome`` using an engine skill check."""
    cleaned = action_text.strip()
    stat_key, base_dc = classify_action_skill(cleaned)
    dc = max(8, min(20, base_dc + max(0, (int(danger) - 1) // 3)))
    return {
        "narration": f"You attempt to {cleaned.rstrip('.')}.",
        "ops": [
            {
                "op": "check",
                "stat_or_skill": stat_key,
                "difficulty": dc,
                "on_success": [
                    {
                        "op": "message",
                        "text": "The attempt succeeds.",
                    }
                ],
                "on_failure": [
                    {
                        "op": "message",
                        "text": "The attempt falls short.",
                    }
                ],
            }
        ],
    }


def _danger_bounds(danger: int) -> tuple[float, float]:
    d = max(1, int(danger))
    return float(12 + 4 * d), float(10 + 3 * d)


def _clamp_numeric_op(op: dict[str, Any], danger: int) -> dict[str, Any]:
    max_dmg, max_heal = _danger_bounds(danger)
    out = dict(op)
    name = out.get("op")
    if name == "damage" and isinstance(out.get("amount"), (int, float)):
        out["amount"] = max(0.0, min(max_dmg, float(out["amount"])))
    elif name == "heal" and isinstance(out.get("amount"), (int, float)):
        out["amount"] = max(0.0, min(max_heal, float(out["amount"])))
    return out


def apply_gm_ops(
    state: GameState,
    raw_ops: Sequence[Any],
    rules: RulesInterface,
    *,
    story: StoryState | None = None,
    result: GMAdjudicationResult | None = None,
    _depth: int = 0,
) -> GMAdjudicationResult:
    """Validate and execute closed GM outcome ops, always rolling ``check`` via engine rules."""
    out = result or GMAdjudicationResult(narration="")
    if _depth > 2:
        out.ops_rejected.append("nested check depth exceeded")
        return out
    rdef = rules.define()
    level = state.current_level()
    danger = int(getattr(level, "danger", 1))
    known_terrain = {str(t["id"]) for t in rdef.get("terrain", ())}
    player = state.player()
    capped = list(raw_ops)[:MAX_GM_OPS]
    if len(raw_ops) > MAX_GM_OPS:
        out.ops_rejected.append(f"truncated {len(raw_ops) - MAX_GM_OPS} ops over max {MAX_GM_OPS}")

    for raw_op in capped:
        if not isinstance(raw_op, dict):
            out.ops_rejected.append("op must be a dict")
            continue
        name = str(raw_op.get("op", ""))
        if name not in ALLOWED_GM_OPS:
            out.ops_rejected.append(f"disallowed gm op: {name!r}")
            continue

        if name == "impossible":
            reason = str(raw_op.get("reason") or raw_op.get("text") or "That cannot be done here.")
            state.add_message(reason[:200])
            out.ops_applied += 1
            continue

        if name == "check":
            stat_or_skill = str(raw_op.get("stat_or_skill") or "wil")
            dc = max(1, min(35, int(raw_op.get("difficulty", 12))))
            snap = snapshot_entity(player, state.entities)
            ctx = Ctx(
                rng=ApiRng(state.rng.stream("gm_check").fork_seed("check")),
                turn=state.turn,
                actor=snap,
                stat_or_skill=stat_or_skill,
                difficulty=dc,
            )
            chk = rules.skill_check(ctx)
            ok = bool(chk.get("success", False))
            margin = int(chk.get("margin", 0))
            chk_math = str(chk.get("math", "") or "")
            if chk.get("luck"):
                state.add_message(str(chk["luck"]), "important")
            if chk_math:
                chk_math = _name_checked_skill(chk_math, state, rules)
                state.add_message(chk_math, importance="math")
            out.checks_run.append(
                {
                    "stat_or_skill": stat_or_skill,
                    "difficulty": dc,
                    "success": ok,
                    "margin": margin,
                    "math": chk_math,
                }
            )
            out.ops_applied += 1
            branch = raw_op.get("on_success" if ok else "on_failure") or []
            if isinstance(branch, list) and branch:
                apply_gm_ops(state, branch, rules, story=story, result=out, _depth=_depth + 1)
            continue

        if name == "start_dialogue":
            npc_id = raw_op.get("npc_id")
            if isinstance(npc_id, str) and npc_id:
                out.dialogue_npc_id = npc_id
                out.ops_applied += 1
            else:
                out.ops_rejected.append("start_dialogue requires npc_id")
            continue

        if name == "faction":
            fid = str(raw_op.get("faction_id") or "")
            delta = raw_op.get("delta", 0)
            if not fid or not isinstance(delta, (int, float)):
                out.ops_rejected.append("faction requires faction_id and numeric delta")
                continue
            clamped_delta = max(-25, min(25, int(delta)))
            if story is not None:
                found = False
                for fac in story.factions:
                    if fac.get("id") == fid:
                        fac["rep"] = max(-100, min(100, int(fac.get("rep", 0)) + clamped_delta))
                        found = True
                        break
                if not found:
                    story.factions.append({"id": fid, "rep": clamped_delta})
            out.ops_applied += 1
            continue

        if name == "quest_update":
            qid = str(raw_op.get("quest_id") or "")
            status = str(raw_op.get("quest_status") or "updated")
            if not qid:
                out.ops_rejected.append("quest_update requires quest_id")
                continue
            qstate = player.state.setdefault("quests", {})
            if isinstance(qstate, dict):
                qstate[qid] = status
            out.ops_applied += 1
            continue

        if name == "thread_touch":
            tid = str(raw_op.get("thread_id") or "")
            delta = float(raw_op.get("tension_delta", 0.1))
            if not tid:
                out.ops_rejected.append("thread_touch requires thread_id")
                continue
            clamped_t = max(-0.5, min(0.5, delta))
            if story is not None:
                story.touch_thread(tid, tension_delta=clamped_t, turn=state.turn)
            for th in state.story_threads:
                if th.get("id") == tid:
                    th["tension"] = max(0.0, min(1.0, float(th.get("tension", 0.0)) + clamped_t))
                    th["last_touched_turn"] = state.turn
            out.ops_applied += 1
            continue

        if name == "transform_terrain":
            pos = raw_op.get("pos")
            new_tid = str(raw_op.get("terrain") or "")
            if (
                not isinstance(pos, (list, tuple))
                or len(pos) != 2
                or not all(isinstance(v, int) and not isinstance(v, bool) for v in pos)
            ):
                out.ops_rejected.append("transform_terrain requires [int, int] pos")
                continue
            if new_tid not in known_terrain:
                out.ops_rejected.append(f"unknown terrain id: {new_tid!r}")
                continue
            tx, ty = int(pos[0]), int(pos[1])
            if not level.in_bounds(tx, ty):
                out.ops_rejected.append(f"transform_terrain out of bounds: ({tx}, {ty})")
                continue
            level.terrain[level.index(tx, ty)] = new_tid
            out.ops_applied += 1
            continue

        # Base engine op: clamp danger-bounded damage/heal before delegating to apply_ops.
        bounded_op = _clamp_numeric_op(raw_op, danger)
        res: OpApplyResult = apply_ops(state, [bounded_op], rdef)
        out.ops_applied += res.applied
        if res.xp_granted:
            from udom.engine.actions import check_level_up

            check_level_up(state, state.player(), rules)
        for err in res.rejected:
            out.ops_rejected.append(f"{err.op}: {err.reason}")

    return out


def adjudicate_action(
    state: GameState,
    action_text: str,
    rules: RulesInterface,
    *,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    limiter: GMRateLimiter | None = None,
    story: StoryState | None = None,
    model: str = "gemini-helium-low",
) -> GMAdjudicationResult:
    """Adjudicate a free-text player action using AI when allowed, else offline fallback."""
    cleaned = action_text.strip()
    if not cleaned:
        return GMAdjudicationResult(narration="You hesitate and do nothing.")

    if limiter is not None and not limiter.allow(state.turn):
        msg = "The world asks for a moment to catch its breath before judging again."
        state.add_message(msg)
        return GMAdjudicationResult(narration=msg, rate_limited=True)

    level = state.current_level()
    danger = int(getattr(level, "danger", 1))
    payload: dict[str, Any] | None = None
    used_ai = False

    can_call_ai = (
        provider is not None
        and not state.offline_mode
        and (budget is None or budget.can_spend("gm"))
    )
    if can_call_ai and provider is not None:
        ctx = pack_gm_context(state, rules, story=story)
        prompt = fit(
            slim(state, ctx),
            cleaned,
            lambda facts, _talk: render_prompt("gm_outcome", action=cleaned, context=facts),
        )
        req = AIRequest(
            role="gm",
            kind="gm_outcome",
            schema_id="gm_outcome",
            prompt=prompt,
            model=model,
        )
        try:
            resp = _call_provider(provider, req)
            if budget is not None:
                budget.record("gm", resp.usage)
            if isinstance(resp.data, dict) and isinstance(resp.data.get("ops"), list):
                payload = resp.data
                used_ai = True
        except Exception:
            payload = None

    if payload is None:
        payload = fallback_adjudicate(cleaned, danger=danger)

    if limiter is not None:
        limiter.record(state.turn)

    from udom.gm.narrator import clip_prose  # It imports this module.

    narration = clip_prose(str(payload.get("narration") or "You act."), 240)
    state.add_message(narration)
    res = GMAdjudicationResult(narration=narration, used_ai=used_ai)
    apply_gm_ops(state, list(payload.get("ops", ())), rules, story=story, result=res)
    append_event(
        state,
        "choice",
        f"Attempted: {cleaned[:140]}",
        actors=[f"e:{state.player_id}"],
        weight=0.45,
        tags=["gm_action", "ai" if used_ai else "offline"],
    )
    return res
