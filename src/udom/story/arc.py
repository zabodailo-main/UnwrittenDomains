"""Emergent 5-phase story arc, convergence score, and climax trigger (M6.6)."""

from __future__ import annotations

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
