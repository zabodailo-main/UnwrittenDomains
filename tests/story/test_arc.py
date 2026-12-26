"""Tests for the emergent 5-phase story arc, convergence score, and epilogue."""

from __future__ import annotations

import asyncio

from udom.story.arc import advance_arc, compute_convergence_score, generate_epilogue
from udom.story.state import StoryState


def test_full_arc_progression_and_epilogue_fallback() -> None:
    st = StoryState(
        world_name="Drowned Kingdom",
        premise="Sunken spires rise.",
        threads=[
            {"id": "t1", "status": "active", "tension": 0.9, "involved": ["god:vael", "p:spire"]},
            {"id": "t2", "status": "active", "tension": 0.85, "involved": ["god:vael", "p:spire"]},
            {"id": "t3", "status": "active", "tension": 0.8, "involved": ["p:spire"]},
        ],
    )
    assert st.arc["phase"] == "awakening"
    assert advance_arc(st, player_danger=2, run_length="short") == "rising"
    assert compute_convergence_score(st, player_danger=5, run_length="short") >= 0.60
    assert advance_arc(st, player_danger=5, run_length="short") == "convergence"
    assert advance_arc(st, player_danger=6, run_length="short") == "climax"
    assert advance_arc(st, player_danger=6, run_length="short", climax_completed=True) == "epilogue"

    ep = asyncio.run(
        generate_epilogue(st, [{"turn": 100, "weight": 1.0, "summary": "Seals broken."}])
    )
    assert "Drowned Kingdom" in ep["title"]
    assert ep["epilogue"]
