"""Tests for AI backstory generation, story thread seeding, and offline fallback."""

from __future__ import annotations

import asyncio

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import new_game
from udom.gen.pipeline import generate_backstory
from udom.rules.client import InProcessRules


def test_backstory_ai_and_offline_fallback() -> None:
    class FakeProvider:
        async def generate(self, req: AIRequest) -> AIResponse:
            return AIResponse(
                data={
                    "backstory": "Mara walked out of the drowned bell-tower.",
                    "starting_situation": "Salt winds warn of rising dead.",
                    "thread_seeds": [
                        {"id": "t1", "title": "The Drowned Bell", "hook": "It rings underwater."},
                        {"id": "t2", "title": "Oath of Salt", "hook": "Find the broken tablet."},
                    ],
                    "starting_location_concept": "Tidehaven Road",
                },
                raw="{}",
                model="mock",
                latency_s=0.1,
            )

    wc = {"name": "Drowned Kingdom"}
    race = {"id": "human", "name": "Human", "desc": "Adaptable"}
    cls = {"id": "fighter", "name": "Fighter", "desc": "Stalwart"}

    ai_bs = asyncio.run(generate_backstory(FakeProvider(), BudgetManager(), wc, race, cls, "Mara"))
    assert "drowned bell-tower" in ai_bs["backstory"]
    assert len(ai_bs["thread_seeds"]) == 2

    rules = InProcessRules()
    state = new_game(
        rules,
        seed=88,
        player_name="Mara",
        world_concept=wc,
        backstory_data=ai_bs,
        offline_mode=False,
    )
    assert state.world_name == "Drowned Kingdom"
    assert len(state.story_threads) == 2
    assert state.story_threads[0]["status"] == "seeded"

    fb = asyncio.run(generate_backstory(None, None, wc, race, cls, "Torin"))
    assert "Torin" in fb["backstory"]
    assert len(fb["thread_seeds"]) >= 2
