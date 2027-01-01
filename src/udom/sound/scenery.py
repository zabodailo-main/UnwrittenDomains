"""Let the GM add sounds now and then that fit where the hero is."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from udom.sound import news, shelf
from udom.sound.ai import SoundAI
from udom.sound.library import FLAVORS, MADE_KEY, Scene, made_sounds, sound_choices
from udom.sound.synth import clean_sound

if TYPE_CHECKING:
    from udom.engine.game import GameState

KIND = "place_sounds"
MOST_PER_PLACE = 40  # Made by the AI in one world, beside the built-in ones.
# With the shared ones. A place that has so many costs no more tokens.
ENOUGH = 80
_NAMED = 60  # So many known sounds are listed in the prompt.
FIRST_TURNS = 20  # So that a short look at a place costs nothing.
PAUSE_TURNS = 250


class Scenery:
    """Asks for a few new sounds of the place around the hero. The world keeps them."""

    def __init__(self, ai: SoundAI) -> None:
        self.ai = ai
        self._due: dict[str, int] = {}  # When to ask next, by run.
        self._asked_for = ""
        self.on_new: Callable[[], None] | None = None  # Called when the library has grown.

    @property
    def pending(self) -> bool:
        """Whether the model is making sounds."""
        return self.ai.pending and self.ai.kind == KIND

    def label(self, state: GameState, wanted: bool) -> str:
        """Say how many sounds the AI has made for this world."""
        if self.pending:
            return "the AI is making some"
        count = sum(len(made_sounds(state, place)) for place in _stored(state))
        switch = "OFF" if not wanted else "no new ones" if self.ai.stopped() else "ON"
        return f"{switch}, {count} made so far"

    def ensure_started(self, state: GameState, scene: Scene) -> None:
        """Ask when it is time, unless the place has enough sounds."""
        due = self._due.setdefault(state.run_id, state.turn + FIRST_TURNS)
        known = made_sounds(state, scene.place)
        if state.turn < due or len(known) >= MOST_PER_PLACE or not self.ai.ready(state):
            return
        heard = list(dict.fromkeys([*sound_choices(scene, scene.place), *known]))
        if len(heard) >= ENOUGH:
            return
        self._due[state.run_id] = state.turn + PAUSE_TURNS
        self._asked_for = scene.place
        concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
        level = state.current_level()
        seen = {
            who.name
            for who in state.entities.actors_on(level.id)
            if who.id != state.player_id and who.pos and who.pos[1:] in level.visible
        }
        self.ai.ask(
            state,
            KIND,
            world=f"{concept.get('name') or state.world_name}. {concept.get('premise') or ''}",
            tech_era=scene.era,
            tone=str(concept.get("tone") or "unknown"),
            place=f"{scene.place} ({level.name})",
            around=", ".join(f"{land} {share:.0%}" for land, share in scene.lands.items()),
            walls=scene.walls,
            creatures=", ".join(sorted(seen)[:8]) or "nobody",
            flavors=", ".join(FLAVORS),
            known=", ".join(random.sample(heard, min(_NAMED, len(heard)))),
        )

    def collect(self, state: GameState) -> int:
        """Store the sounds of a finished answer and return how many there were."""
        entries = (self.ai.take(state, KIND) or {}).get("sounds")
        place = self._asked_for
        if not isinstance(entries, list) or not place:
            return 0
        fresh: dict[str, Any] = {}
        for entry in entries:
            recipe = clean_sound(entry)
            name = shelf.clean_name(entry.get("name")) if recipe else ""
            if recipe and name:
                fresh[name] = recipe
        if not fresh:
            return 0
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        room = dict(list({**made_sounds(state, place), **fresh}.items())[:MOST_PER_PLACE])
        state.world_concept[MADE_KEY] = {**_stored(state), place: room}
        shelf.add(state.run_id, {"sounds": {place: fresh}})
        news.tell_sounds(state, place, fresh)
        if self.on_new is not None:
            self.on_new()
        return len(fresh)


def _stored(state: GameState) -> Mapping[str, Any]:
    concept = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    found = concept.get(MADE_KEY)
    return found if isinstance(found, Mapping) else {}
