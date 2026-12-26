"""Tests for StoryDirector pacing rhythm, altar spacing, and entity reuse."""

from __future__ import annotations

from udom.story.director import StoryDirector
from udom.story.state import StoryState


def test_director_alternates_pacing_and_reuses_entities() -> None:
    st = StoryState(
        world_name="Ashen Steppe",
        threads=[
            {
                "id": "t1",
                "title": "Iron Bell",
                "status": "active",
                "tension": 0.8,
                "involved": ["npc:mara", "god:solen"],
                "hooks": ["Mara waits by the bell."],
            }
        ],
        gods={"god:solen": {"piety": 10}},
    )
    director = StoryDirector()
    briefs = [director.plan_frontier(st, player_danger=3) for _ in range(6)]
    assert any(b.is_town for b in briefs)  # rest pacing kicks in after tension
    assert any(b.has_altar for b in briefs)
    assert director.reuse_ratio() >= 0.40
    assert "Mara" in briefs[0].hook
