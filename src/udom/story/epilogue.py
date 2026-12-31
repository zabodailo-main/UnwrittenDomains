"""Closing words of the narrator for a hero who died, written while the grave is shown."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest, role_is_off
from udom.story.chronicle import top_highlights

if TYPE_CHECKING:
    from udom.engine.game import GameState

_ROLE = "flavor"
_MAX_CHARS = 900


def epilogue_request(state: GameState) -> AIRequest:
    """Return the request for the story's end, with what is known about the hero."""
    concept = state.world_concept or {}
    hero = state.entities.get(state.player_id)
    level = state.levels.get(state.current_level_id)
    deeds = [str(ev.get("summary", "")) for ev in top_highlights(state.chronicle, limit=8)]
    return AIRequest(
        role=_ROLE,
        kind="epilogue",
        schema_id="epilogue",
        prompt=render_prompt(
            "epilogue",
            world_name=str(concept.get("name") or state.world_name),
            premise=str(concept.get("premise") or "(unknown)")[:600],
            tone=str(concept.get("tone") or "grim"),
            hero=hero.name if hero is not None else "the wanderer",
            kin=f"{state.player_race} {state.player_class}",
            level=int(hero.stats.get("level", 1)) if hero is not None else 1,
            place=str(getattr(level, "name", "") or "the wilds"),
            cause=state.cause_of_death or "unknown",
            deeds=json.dumps(deeds, ensure_ascii=False),
        ),
        max_latency_s=45.0,
    )


class Epilogue:
    """Asks for the closing words in the background. Without an answer there are none."""

    def __init__(self, provider: AIProvider | None, budget: BudgetManager | None) -> None:
        self._provider = provider
        self._budget = budget
        self.thread: threading.Thread | None = None
        self.title = ""
        self.text = ""

    @property
    def pending(self) -> bool:
        """Whether the narrator is still writing."""
        return self.thread is not None and self.thread.is_alive()

    def start(self, state: GameState) -> None:
        """Send the request, unless the AI is off, offline or out of calls."""
        provider, budget = self._provider, self._budget
        if (
            provider is None
            or state.offline_mode
            or role_is_off(provider, _ROLE)
            or (budget is not None and not budget.can_spend(_ROLE))
        ):
            return
        req = epilogue_request(state)

        def _worker() -> None:
            try:
                resp = asyncio.run(provider.generate(req))
            except Exception:
                return
            if budget is not None:
                budget.record(_ROLE, resp.usage)
            if resp.error is None and isinstance(resp.data, dict):
                self._take(resp.data)

        self.thread = threading.Thread(target=_worker, name="udom-epilogue", daemon=True)
        self.thread.start()

    def _take(self, data: dict[str, Any]) -> None:
        from udom.ui.views.genesis import check_content_ceiling

        title = " ".join(str(data.get("title") or "").split())
        text = str(data.get("epilogue") or "").strip()
        if text and len(text) <= _MAX_CHARS and check_content_ceiling(f"{title} {text}")[0]:
            self.title, self.text = title, text
