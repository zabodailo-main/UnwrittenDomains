"""Chronicle-delta summarizer updating StoryState with pinned-fact integrity (M6.3)."""

from __future__ import annotations

import json
from typing import Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.story.chronicle import weighted_sum_since
from udom.story.state import StoryState


def should_summarize(
    story_state: StoryState,
    chronicle: list[dict[str, Any]],
    *,
    threshold: float = 25.0,
    location_changed: bool = False,
) -> bool:
    """Return ``True`` when accumulated chronicle weight or a location change triggers summary."""
    if story_state.last_summarized_idx >= len(chronicle):
        return False
    if location_changed:
        return True
    return weighted_sum_since(chronicle, story_state.last_summarized_idx) >= threshold


def apply_story_update(
    story_state: StoryState,
    update: dict[str, Any],
    source_event_idx: int,
) -> tuple[int, list[str]]:
    """Apply validated update deltas to ``story_state`` (pinned facts are strictly append-only)."""
    applied = 0
    rejected: list[str] = []

    for td in update.get("thread_deltas", ()):
        if not isinstance(td, dict) or not td.get("id"):
            continue
        ok = story_state.touch_thread(
            str(td["id"]),
            tension_delta=float(td.get("tension_delta", 0.0)),
            status=td.get("status"),
        )
        if ok:
            applied += 1
        else:
            rejected.append(f"unknown_thread:{td['id']}")

    for pf in update.get("new_pinned_facts", ()):
        if not isinstance(pf, dict) or not pf.get("id") or not pf.get("text"):
            continue
        if story_state.add_pinned_fact(str(pf["id"]), str(pf["text"]), source_event_idx):
            applied += 1
        else:
            rejected.append(f"pinned_fact_exists:{pf['id']}")

    for fd in update.get("faction_deltas", ()):
        fid = fd.get("id")
        if not fid:
            continue
        for fac in story_state.factions:
            if fac.get("id") == fid:
                cur = int(fac.get("stance_to_player", 0))
                fac["stance_to_player"] = max(-100, min(100, cur + int(fd.get("delta", 0))))
                applied += 1
                break

    for md in update.get("npc_memory_deltas", ()):
        nid = str(md.get("npc_id", ""))
        mem = str(md.get("memory", "")).strip()
        if nid in story_state.npcs and mem:
            memories = story_state.npcs[nid].setdefault("memory", [])
            memories.append(mem[:160])
            if len(memories) > 12:
                del memories[:-12]
            applied += 1

    return applied, rejected


async def summarize_chronicle(
    story_state: StoryState,
    chronicle: list[dict[str, Any]],
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
) -> tuple[bool, int]:
    """Summarize unsummarized chronicle events via AI or deterministic fallback."""
    start = story_state.last_summarized_idx
    delta = chronicle[start:]
    if not delta:
        return False, 0

    used_ai = False
    applied = 0
    if provider is not None and budget is not None and budget.can_spend("summarize"):
        prompt = render_prompt(
            "story_update",
            pinned_facts=json.dumps(story_state.pinned_facts[-12:]),
            threads=json.dumps(story_state.active_threads()),
            events=json.dumps(delta[-25:]),
        )
        resp = await provider.generate(
            AIRequest(
                role="summarize",
                kind="story_update",
                schema_id="story_update",
                prompt=prompt,
                context={"from_idx": start, "count": len(delta)},
                max_latency_s=20.0,
            )
        )
        budget.record("summarize", resp.usage)
        if resp.error is None and isinstance(resp.data, dict):
            applied, _ = apply_story_update(story_state, resp.data, len(chronicle) - 1)
            used_ai = True

    if not used_ai:
        # Deterministic fallback: pin high-weight events and nudge active threads slightly.
        for offset, ev in enumerate(delta):
            idx = start + offset
            if float(ev.get("weight", 0.0)) >= 0.85:
                if story_state.add_pinned_fact(f"ev_{idx}", str(ev.get("summary", "")), idx):
                    applied += 1
        if story_state.threads:
            story_state.touch_thread(
                str(story_state.threads[0]["id"]),
                tension_delta=0.05,
                turn=int(delta[-1].get("turn", 0)),
            )

    story_state.last_summarized_idx = len(chronicle)
    return used_ai, applied
