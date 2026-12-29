"""Ask the model once how many hands each weapon of an older world takes."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest
from udom.rules.client import RulesInterface
from udom.rules.content import clean_hands, weapon_templates

if TYPE_CHECKING:
    from udom.engine.game import GameState

KEY = "weapon_hands"


def stored_hands(state: GameState, rules_def: Mapping[str, Any]) -> dict[str, int]:
    """Return the hands the model has already given to this world's weapons."""
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    return clean_hands(concept.get(KEY), rules_def)


class WeaponHands:
    """Background request for worlds made before weapons had hands. The answer is saved.

    Without an answer the stock values stay in use, and the next session asks again.
    """

    def __init__(
        self, provider: AIProvider | None = None, budget: BudgetManager | None = None
    ) -> None:
        self.provider = provider
        self.budget = budget
        self._asked: set[str] = set()
        self._result: tuple[str, dict[str, int]] | None = None
        self.thread: threading.Thread | None = None

    def ensure_started(
        self, state: GameState, rules: RulesInterface, *, model: str | None = None
    ) -> None:
        """Ask about the weapons nobody has decided on yet, at most once per session."""
        rdef, provider, budget = rules.define(), self.provider, self.budget
        known = {**rules.content_hands(), **stored_hands(state, rdef)}
        open_ones = [t for t in weapon_templates(rdef) if t["id"] not in known]
        if (
            not open_ones
            or not rdef.get("themed")
            or state.run_id in self._asked
            or state.offline_mode
            or provider is None
            or (budget is not None and not budget.can_spend("flavor"))
        ):
            return
        run_id = state.run_id
        self._asked.add(run_id)
        concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
        req = AIRequest(
            role="flavor",
            kind=KEY,
            schema_id=KEY,
            prompt=render_prompt(
                KEY,
                world_name=str(concept.get("name") or state.world_name),
                tech_era=str(rdef.get("tech_era") or concept.get("tech_era") or "unknown"),
                weapons="\n".join(
                    f"{t['id']}: {t['name']}" + (f" - {t['desc']}" if t.get("desc") else "")
                    for t in open_ones
                ),
            ),
            model=model,
            max_latency_s=60.0,
        )

        def _worker() -> None:
            try:
                resp = asyncio.run(provider.generate(req))
                if budget is not None:
                    budget.record("flavor", resp.usage)
            except Exception:
                return
            entries = resp.data.get("weapons") if isinstance(resp.data, dict) else None
            if resp.error is not None or not isinstance(entries, list):
                return
            said = {str(e.get("id")): e.get("hands") for e in entries if isinstance(e, dict)}
            given = clean_hands(said, {**rdef, "item_templates": open_ones})
            if given:
                # What the model left out keeps the stock value, so that it isn't asked again.
                stock = {t["id"]: t.get("hands", 1) for t in open_ones}
                self._result = (run_id, {**stock, **given})

        self.thread = threading.Thread(target=_worker, name="udom-weapon-hands", daemon=True)
        self.thread.start()

    def collect(self, state: GameState) -> bool:
        """Store a finished answer in the world and return whether there was one."""
        if self._result is None or self._result[0] != state.run_id:
            return False
        fresh, self._result = self._result[1], None
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        state.world_concept[KEY] = {**(state.world_concept.get(KEY) or {}), **fresh}
        return True
