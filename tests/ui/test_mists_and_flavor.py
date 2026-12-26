"""Tests for Mists wait screen, timeout fallback, and AI flavor blending."""

from __future__ import annotations

import asyncio

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.level import Level
from udom.ui.screen import BufferScreen
from udom.ui.views.mists import blend_fallback_flavor, wait_or_fallback


def test_wait_or_fallback_ready_and_timeout() -> None:
    scr = BufferScreen(80, 25)
    polls = 0

    def ready_on_2() -> str | None:
        nonlocal polls
        polls += 1
        return "ai_map" if polls >= 2 else None

    val, fb = wait_or_fallback(
        scr,
        "Crypt D2",
        ready_on_2,
        lambda: "fallback_map",
        timeout_s=5.0,
        step_s=0.5,
        sleep_fn=lambda _: None,
    )
    assert val == "ai_map" and fb is False
    assert "Mists of the Unwritten" in scr.render_text()

    val2, fb2 = wait_or_fallback(
        scr,
        "Crypt D3",
        lambda: None,
        lambda: "fallback_map",
        timeout_s=1.0,
        step_s=0.5,
        sleep_fn=lambda _: None,
    )
    assert val2 == "fallback_map" and fb2 is True


def test_blend_fallback_flavor() -> None:
    lvl = Level(
        id="d:1",
        kind="dungeon",
        name="Plain Crypt",
        danger=1,
        width=10,
        height=10,
        terrain=["floor"] * 100,
    )

    class FakeAI:
        async def generate(self, req: AIRequest) -> AIResponse:
            return AIResponse(
                data={
                    "name": "Vault of Salt Echoes",
                    "description": "Wet stone.",
                    "feeling": "Cold tide murmurs.",
                },
                raw="{}",
                model="mock",
                latency_s=0.1,
            )

    ok = asyncio.run(
        blend_fallback_flavor(lvl, FakeAI(), BudgetManager(), "Salt world", "Seek bell")
    )
    assert ok is True
    assert lvl.name == "Vault of Salt Echoes"
    assert lvl.feeling == "Cold tide murmurs."
