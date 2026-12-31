"""Ask the model for voices that suit the creatures of a world."""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.rules.client import RulesInterface
from udom.sound.library import VOICES_KEY
from udom.sound.synth import clean_voice

if TYPE_CHECKING:
    from udom.engine.game import GameState

KIND = "creature_voices"
_MOST = 40  # Creatures in one request.


def _key(text: Any) -> str:
    """Return ``text`` without what models like to change: case, spaces and underscores."""
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def _stored(state: GameState) -> Mapping[str, Any] | None:
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    found = concept.get(VOICES_KEY)
    return found if isinstance(found, Mapping) else None


class CreatureVoices:
    """Background request for the voices of a world. The answer is saved with it.

    Only worlds that want voices get them: new ones, and older ones when the player asks. A
    creature the model left out is stored without a voice, so that it isn't asked for again.
    """

    def __init__(
        self, provider: AIProvider | None = None, budget: BudgetManager | None = None
    ) -> None:
        self.provider = provider
        self.budget = budget
        self._asked: set[str] = set()
        self._result: tuple[str, dict[str, dict[str, Any]]] | None = None
        self.thread: threading.Thread | None = None

    @property
    def pending(self) -> bool:
        """Whether the model is still at work."""
        return self.thread is not None and self.thread.is_alive()

    def _open(self, state: GameState, rules: RulesInterface) -> list[dict[str, Any]]:
        known = _stored(state) or {}
        return [t for t in rules.define().get("monster_templates", ()) if t["id"] not in known]

    def _possible(self, state: GameState) -> bool:
        return (
            self.provider is not None
            and not state.offline_mode
            and (self.budget is None or self.budget.can_spend("content"))
        )

    def label(self, state: GameState, rules: RulesInterface) -> str:
        """Say where the voices of this world come from."""
        if self.pending:
            return "the AI is making them"
        made = sum(clean_voice(v) is not None for v in (_stored(state) or {}).values())
        whole = len(rules.define().get("monster_templates", ()))
        return f"{made} of {whole} made by the AI" if made else "built in"

    def request(self, state: GameState, rules: RulesInterface, *, model: str | None = None) -> str:
        """Ask for the voices that are missing because the player wants them."""
        if self.pending:
            return "The AI is still at work."
        if not self._possible(state):
            return "The AI is not available now."
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        kept = {k: v for k, v in (_stored(state) or {}).items() if clean_voice(v)}
        state.world_concept[VOICES_KEY] = kept
        if not self._open(state, rules):
            return "Every creature already has its own voice."
        self._asked.discard(state.run_id)
        self.ensure_started(state, rules, model=model)
        return "The AI makes the voices while you play."

    def ensure_started(
        self, state: GameState, rules: RulesInterface, *, model: str | None = None
    ) -> None:
        """Ask about creatures without a voice, at most once per session."""
        if (
            state.run_id in self._asked
            or _stored(state) is None
            or self.pending
            or not self._possible(state)
        ):
            return
        creatures = self._open(state, rules)[:_MOST]
        provider, budget = self.provider, self.budget
        if not creatures or provider is None:
            return
        run_id = state.run_id
        self._asked.add(run_id)
        concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
        req = AIRequest(
            role="content",
            kind=KIND,
            schema_id=KIND,
            prompt=render_prompt(
                KIND,
                world_name=str(concept.get("name") or state.world_name),
                tech_era=str(concept.get("tech_era") or "unknown"),
                creatures="\n".join(
                    f"{t['id']}: {t['name']} ({', '.join(t.get('tags', ()))})"
                    + (f" - {t['desc']}" if t.get("desc") else "")
                    for t in creatures
                ),
            ),
            model=model,
            max_latency_s=180.0,
        )

        def _worker() -> None:
            try:
                resp = asyncio.run(provider.generate(req))
                if budget is not None:
                    budget.record("content", resp.usage)
            except Exception:
                return
            entries = resp.data.get("voices") if isinstance(resp.data, dict) else None
            if resp.error is not None or not isinstance(entries, list):
                return
            said = {_key(e.get("id")): clean_voice(e) for e in entries if isinstance(e, dict)}
            given = {
                t["id"]: said.get(_key(t["id"])) or said.get(_key(t["name"])) or {}
                for t in creatures
            }
            if any(given.values()):
                self._result = (run_id, given)

        self.thread = threading.Thread(target=_worker, name="udom-voices", daemon=True)
        self.thread.start()

    def collect(self, state: GameState) -> bool:
        """Store a finished answer in the world and return whether there was one."""
        if self._result is None or self._result[0] != state.run_id:
            return False
        fresh, self._result = self._result[1], None
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        state.world_concept[VOICES_KEY] = {**(_stored(state) or {}), **fresh}
        return True
