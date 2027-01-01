"""The AI in the background: every request for voices, sounds and tricks of luck goes here.

Sounds are a task of their own (``sound``), with its own model, limit of calls
and count of tokens. One request runs at a time.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest, role_is_off

if TYPE_CHECKING:
    from udom.engine.game import GameState

ROLE = "sound"
_PATIENCE_S = 180.0


class SoundAI:
    """Asks the model of one task, usually ``sound``, and counts what that costs."""

    def __init__(
        self,
        provider: AIProvider | None = None,
        budget: BudgetManager | None = None,
        role: str = ROLE,
    ) -> None:
        self.role = role
        self.provider = provider
        self.budget = budget
        self.stopped: Callable[[], str] = lambda: ""  # Why the world gets nothing new, if so.
        self.kind = ""  # What the last request was for.
        self.thread: threading.Thread | None = None
        self._answers: dict[tuple[str, str], dict[str, Any]] = {}

    @property
    def pending(self) -> bool:
        """Whether the model is still at work."""
        return self.thread is not None and self.thread.is_alive()

    def ready(self, state: GameState) -> bool:
        """Return whether a request can be made now."""
        return (
            self.provider is not None
            and not self.stopped()
            and not self.pending
            and not state.offline_mode
            and not role_is_off(self.provider, self.role)
            and (self.budget is None or self.budget.can_spend(self.role))
        )

    def ask(self, state: GameState, kind: str, **values: str) -> bool:
        """Send the prompt ``kind`` filled with ``values``. Return whether it was sent."""
        provider, budget = self.provider, self.budget
        if provider is None or not self.ready(state):
            return False
        run_id = state.run_id
        request = AIRequest(
            role=self.role,
            kind=kind,
            schema_id=kind,
            prompt=render_prompt(kind, **values),
            max_latency_s=_PATIENCE_S,
        )

        def _worker() -> None:
            try:
                resp = asyncio.run(provider.generate(request))
            except Exception:  # Without an answer, the built-in things stay.
                return
            if budget is not None:
                budget.record(self.role, resp.usage)
            if resp.error is None and isinstance(resp.data, dict):
                self._answers[run_id, kind] = resp.data

        self.kind = kind
        self.thread = threading.Thread(target=_worker, name="udom-sound-ai", daemon=True)
        self.thread.start()
        return True

    def take(self, state: GameState, kind: str) -> dict[str, Any] | None:
        """Return a finished answer for this game once."""
        return self._answers.pop((state.run_id, kind), None)

    def usage(self) -> str:
        """Say how many calls and tokens the sounds of this game have cost."""
        if self.budget is None:
            return "no AI"
        budget = self.budget
        cap, used = int(budget.caps.get(self.role, 0)), budget.used.get(self.role, 0)
        limit = f" of {cap}" if cap > 0 else ""
        text = f"{used}{limit} calls, {budget.tokens.get(self.role, 0):,} tokens"
        for tokens, what in ((budget.cached_tokens, "cached"), (budget.local_tokens, "local")):
            if count := tokens.get(self.role, 0):
                text += f" + {count:,} {what}"
        return text
