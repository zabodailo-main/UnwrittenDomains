"""Ask the model for voices that suit the creatures of a world."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from udom.rules.client import RulesInterface
from udom.sound import news
from udom.sound.ai import SoundAI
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

    def __init__(self, ai: SoundAI) -> None:
        self.ai = ai
        self._asked: set[str] = set()
        self._creatures: list[dict[str, Any]] = []

    @property
    def pending(self) -> bool:
        """Whether the model is making voices."""
        return self.ai.pending and self.ai.kind == KIND

    def _open(self, state: GameState, rules: RulesInterface) -> list[dict[str, Any]]:
        known = _stored(state) or {}
        return [t for t in rules.define().get("monster_templates", ()) if t["id"] not in known]

    def label(self, state: GameState, rules: RulesInterface) -> str:
        """Say where the voices of this world come from."""
        if self.pending:
            return "the AI is making them"
        made = sum(clean_voice(v) is not None for v in (_stored(state) or {}).values())
        whole = len(rules.define().get("monster_templates", ()))
        return f"{made} of {whole} made by the AI" if made else "built in"

    def request(self, state: GameState, rules: RulesInterface) -> str:
        """Ask for the voices that are missing because the player wants them."""
        if self.ai.pending:
            return "The AI is still at work."
        if stopped := self.ai.stopped():
            return stopped
        if not self.ai.ready(state):
            return "The AI is not available now."
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        kept = {k: v for k, v in (_stored(state) or {}).items() if clean_voice(v)}
        state.world_concept[VOICES_KEY] = kept
        if not self._open(state, rules):
            return "Every creature already has its own voice."
        self._asked.discard(state.run_id)
        self.ensure_started(state, rules)
        return "The AI makes the voices while you play."

    def ensure_started(self, state: GameState, rules: RulesInterface) -> None:
        """Ask about creatures without a voice, at most once per session."""
        if state.run_id in self._asked or _stored(state) is None or not self.ai.ready(state):
            return
        creatures = self._open(state, rules)[:_MOST]
        if not creatures:
            return
        self._asked.add(state.run_id)
        self._creatures = creatures
        concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
        self.ai.ask(
            state,
            KIND,
            world_name=str(concept.get("name") or state.world_name),
            tech_era=str(concept.get("tech_era") or "unknown"),
            creatures="\n".join(
                f"{t['id']}: {t['name']} ({', '.join(t.get('tags', ()))})"
                + (f" - {t['desc']}" if t.get("desc") else "")
                for t in creatures
            ),
        )

    def collect(self, state: GameState) -> bool:
        """Store a finished answer in the world and return whether there was a useful one."""
        entries = (self.ai.take(state, KIND) or {}).get("voices")
        if not isinstance(entries, list):
            return False
        said = {_key(e.get("id")): clean_voice(e) for e in entries if isinstance(e, dict)}
        fresh = {
            t["id"]: said.get(_key(t["id"])) or said.get(_key(t["name"])) or {}
            for t in self._creatures
        }
        if not any(fresh.values()):
            return False
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        state.world_concept[VOICES_KEY] = {**(_stored(state) or {}), **fresh}
        news.tell_voices(state, [t["name"] for t in self._creatures if fresh[t["id"]]])
        return True
