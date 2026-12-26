"""Story Director: chooses frontier content with rest/tension pacing and reuse (M6.4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from udom.story.state import StoryState


@dataclass(frozen=True)
class DirectorBrief:
    """Guidance passed to map/entity generators for one frontier slot."""

    theme: str
    purpose: str
    mood: str
    danger: int
    has_altar: bool = False
    is_town: bool = False
    threads_advanced: list[str] = field(default_factory=list)
    reused_entities: list[str] = field(default_factory=list)
    hook: str = ""
    god_id: str | None = None


class StoryDirector:
    """Plans frontier briefs balancing pacing, story threads, altars, and entity reuse."""

    def __init__(self) -> None:
        self.recent_tensions: list[float] = []
        self.locations_since_altar: int = 0
        self.total_slots: int = 0
        self.reused_slots: int = 0

    def reuse_ratio(self) -> float:
        if self.total_slots == 0:
            return 0.0
        return round(self.reused_slots / self.total_slots, 3)

    def _suggest_rest(self) -> bool:
        return len(self.recent_tensions) >= 2 and all(t >= 0.65 for t in self.recent_tensions[-2:])

    def plan_frontier(
        self,
        story_state: StoryState,
        player_danger: int,
        *,
        chronicle: list[dict[str, Any]] | None = None,
    ) -> DirectorBrief:
        """Produce the next frontier brief derived from active story threads and pacing."""
        self.total_slots += 1
        active = story_state.active_threads()
        wants_rest = self._suggest_rest()
        has_altar = self.locations_since_altar >= 3
        if has_altar:
            self.locations_since_altar = 0
        else:
            self.locations_since_altar += 1

        reused: list[str] = []
        threads_adv: list[str] = []
        hook = ""
        god_id: str | None = None

        if active:
            top = sorted(active, key=lambda t: float(t.get("tension", 0.0)), reverse=True)[0]
            threads_adv.append(str(top["id"]))
            for eid in top.get("involved", ())[:3]:
                reused.append(str(eid))
            hooks = top.get("hooks", ())
            if hooks:
                hook = str(hooks[0])
        if not reused and story_state.npcs:
            first_npc = next(iter(story_state.npcs))
            reused.append(first_npc)
        if not reused and story_state.gods:
            god_id = next(iter(story_state.gods))
            reused.append(god_id)
        if has_altar and story_state.gods and god_id is None:
            god_id = next(iter(story_state.gods))

        if reused:
            self.reused_slots += 1

        if not hook and chronicle:
            recent = chronicle[-1]
            hook = f"Echoes of: {recent.get('summary', '')}"

        if wants_rest:
            tension = 0.2
            mood = "quiet"
            purpose = "rest_town"
            danger = max(0, player_danger - 1)
            is_town = True
        else:
            top_tension = (
                float(active[0].get("tension", 0.55)) if active else 0.45
            )
            tension = min(1.0, max(0.55, top_tension))
            mood = story_state.tone
            purpose = "advance_thread" if threads_adv else "exploration"
            danger = max(1, player_danger)
            is_town = False

        self.recent_tensions.append(tension)
        if len(self.recent_tensions) > 10:
            self.recent_tensions = self.recent_tensions[-10:]

        return DirectorBrief(
            theme=story_state.world_name,
            purpose=purpose,
            mood=mood,
            danger=danger,
            has_altar=has_altar,
            is_town=is_town,
            threads_advanced=threads_adv,
            reused_entities=reused,
            hook=hook,
            god_id=god_id,
        )
