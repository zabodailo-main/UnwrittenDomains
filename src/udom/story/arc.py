"""Emergent 5-phase story arc, convergence score, climax trigger, and epilogue (M6.6)."""

from __future__ import annotations

import json
from typing import Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest, role_is_off
from udom.story.chronicle import top_highlights
from udom.story.state import StoryState

ARC_PHASES: tuple[str, ...] = ("awakening", "rising", "convergence", "climax", "epilogue")
TARGET_DANGER_BY_LENGTH: dict[str, int] = {"short": 6, "standard": 10, "long": 14}


def compute_convergence_score(
    story_state: StoryState,
    player_danger: int,
    *,
    run_length: str = "standard",
) -> float:
    """Compute convergence score in ``[0.0, 1.0]`` from tension, shared refs, and danger."""
    active = story_state.active_threads()
    if not active:
        return 0.0
    avg_tension = sum(float(t.get("tension", 0.0)) for t in active) / len(active)
    ref_counts: dict[str, int] = {}
    for t in active:
        for ref in set(t.get("involved", ())):
            ref_counts[str(ref)] = ref_counts.get(str(ref), 0) + 1
    shared_refs = sum(1 for c in ref_counts.values() if c >= 2)
    shared_factor = min(1.0, shared_refs / 2.0)
    target_d = TARGET_DANGER_BY_LENGTH.get(run_length, 10)
    danger_factor = min(1.0, max(0.0, player_danger / max(1, target_d)))
    score = avg_tension * 0.45 + shared_factor * 0.25 + danger_factor * 0.30
    return round(min(1.0, max(0.0, score)), 3)


def advance_arc(
    story_state: StoryState,
    player_danger: int,
    *,
    run_length: str = "standard",
    climax_completed: bool = False,
) -> str:
    """Update ``story_state.arc`` phase and return the active phase name."""
    arc = story_state.arc
    phase = str(arc.get("phase", "awakening"))
    score = compute_convergence_score(story_state, player_danger, run_length=run_length)
    arc["convergence_score"] = score

    if climax_completed or phase == "epilogue":
        arc["phase"] = "epilogue"
        return "epilogue"
    if phase == "awakening" and (player_danger >= 2 or len(story_state.threads) >= 3):
        arc["phase"] = "rising"
    elif phase == "rising" and score >= 0.60:
        arc["phase"] = "convergence"
        arc.setdefault("climax_place", "special:climax")
    elif (
        phase == "convergence" and player_danger >= TARGET_DANGER_BY_LENGTH.get(run_length, 10) - 1
    ):
        arc["phase"] = "climax"
        arc["climax_place"] = arc.get("climax_place") or "special:climax"
    return str(arc["phase"])


async def generate_epilogue(
    story_state: StoryState,
    chronicle: list[dict[str, Any]],
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
) -> dict[str, str]:
    """Generate a closing epilogue for a completed arc, with template fallback."""
    deeds = top_highlights(chronicle, limit=6)
    fallback = {
        "title": f"End of {story_state.world_name}",
        "epilogue": (
            f"The silence settles over {story_state.world_name}. "
            "Every law bent and every oath kept now lingers only in song."
        ),
        "legend_summary": "; ".join(str(d.get("summary", "")) for d in deeds[:3])
        or "A quiet legend.",
    }
    if (
        provider is None
        or role_is_off(provider, "arc")
        or budget is None
        or not budget.can_spend("arc")
    ):
        return fallback
    prompt = render_prompt(
        "epilogue",
        world_name=story_state.world_name,
        premise=story_state.premise,
        deeds=json.dumps([d.get("summary", "") for d in deeds]),
    )
    resp = await provider.generate(
        AIRequest(
            role="arc",
            kind="epilogue",
            schema_id="epilogue",
            prompt=prompt,
            context={"world": story_state.world_name},
            max_latency_s=45.0,
        )
    )
    budget.record("arc", resp.usage)
    if resp.error is None and isinstance(resp.data, dict) and resp.data.get("epilogue"):
        return {
            "title": str(resp.data.get("title", fallback["title"])),
            "epilogue": str(resp.data["epilogue"]),
            "legend_summary": str(resp.data.get("legend_summary", fallback["legend_summary"])),
        }
    return fallback
