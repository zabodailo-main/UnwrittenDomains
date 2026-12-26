"""Tests for chronicle summarizer and pinned-fact integrity."""

from __future__ import annotations

import asyncio

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.story.state import StoryState
from udom.story.summarizer import should_summarize, summarize_chronicle


def test_summarizer_triggers_and_protects_pinned_facts() -> None:
    st = StoryState(
        threads=[{"id": "t1", "title": "Bell", "status": "active", "tension": 0.3, "involved": []}],
        factions=[{"id": "guild", "name": "Bell Guild", "stance_to_player": 0}],
        npcs={"npc:mara": {"name": "Mara", "memory": []}},
    )
    st.add_pinned_fact("f1", "The gate is iron.", 0)
    chron = [{"turn": i, "type": "kill", "weight": 0.9, "summary": f"Ev {i}"} for i in range(30)]
    assert should_summarize(st, chron, threshold=25.0)

    class FakeAI:
        async def generate(self, req: AIRequest) -> AIResponse:
            return AIResponse(
                data={
                    "thread_deltas": [{"id": "t1", "tension_delta": 0.2}],
                    "new_pinned_facts": [
                        {"id": "f1", "text": "The gate is wood."},  # must be rejected!
                        {"id": "f2", "text": "Mara witnessed the siege."},
                    ],
                    "faction_deltas": [{"id": "guild", "delta": 15}],
                    "npc_memory_deltas": [{"npc_id": "npc:mara", "memory": "Saw the hero."}],
                },
                raw="{}",
                model="mock",
                latency_s=0.1,
            )

    used_ai, applied = asyncio.run(summarize_chronicle(st, chron, FakeAI(), BudgetManager()))
    assert used_ai and applied >= 3
    assert st.pinned_facts[0]["text"] == "The gate is iron."
    assert any(f["id"] == "f2" for f in st.pinned_facts)
    assert st.factions[0]["stance_to_player"] == 15
    assert "Saw the hero." in st.npcs["npc:mara"]["memory"]
    assert st.last_summarized_idx == 30
    assert not should_summarize(st, chron, threshold=25.0)
