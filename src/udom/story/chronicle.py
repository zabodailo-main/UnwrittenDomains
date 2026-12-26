"""Chronicle v0: typed append-only character history (STORY_AND_GODS.md §1)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from udom.engine.game import GameState

EVENT_TYPES: frozenset[str] = frozenset(
    {
        "kill",
        "spare",
        "talk",
        "choice",
        "discover",
        "enter",
        "near_death",
        "pray",
        "law_change",
        "quest",
        "betray",
        "gift",
        "theft",
        "death",
        "level_up",
    }
)

_BASE_WEIGHTS: dict[str, float] = {
    "death": 1.0,
    "law_change": 0.95,
    "pray": 0.85,
    "betray": 0.85,
    "near_death": 0.75,
    "choice": 0.70,
    "quest": 0.70,
    "level_up": 0.60,
    "spare": 0.60,
    "discover": 0.55,
    "enter": 0.45,
    "talk": 0.40,
    "gift": 0.40,
    "theft": 0.50,
    "kill": 0.25,
}


def compute_event_weight(
    event_type: str,
    *,
    danger: int = 1,
    is_unique: bool = False,
) -> float:
    """Compute heuristic narrative importance weight in ``[0.0, 1.0]``."""
    base = _BASE_WEIGHTS.get(event_type, 0.30)
    if event_type == "kill":
        base = min(0.95, 0.20 + 0.06 * max(1, danger))
    if is_unique:
        base = max(base, 0.90)
    return max(0.0, min(1.0, round(base, 3)))


def weighted_sum_since(chronicle: Sequence[dict[str, Any]], start_idx: int) -> float:
    """Return total narrative weight accumulated from ``start_idx`` onward."""
    return round(sum(float(ev.get("weight", 0.3)) for ev in chronicle[max(0, start_idx) :]), 3)


@dataclass(frozen=True)
class ChronicleEvent:
    """A single recorded event in a hero's chronicle."""

    turn: int
    type: str
    place: str
    summary: str
    actors: list[str] = field(default_factory=list)
    weight: float = 0.3
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn": int(self.turn),
            "type": str(self.type),
            "actors": [str(a) for a in self.actors],
            "place": str(self.place),
            "summary": str(self.summary)[:200],
            "weight": max(0.0, min(1.0, float(self.weight))),
            "tags": [str(t) for t in self.tags],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChronicleEvent:
        return cls(
            turn=int(data.get("turn", 0)),
            type=str(data.get("type", "event")),
            place=str(data.get("place", "")),
            summary=str(data.get("summary", ""))[:200],
            actors=[str(a) for a in data.get("actors", ())],
            weight=max(0.0, min(1.0, float(data.get("weight", 0.3)))),
            tags=[str(t) for t in data.get("tags", ())],
        )


def append_event(
    state: GameState,
    event_type: str,
    summary: str,
    *,
    actors: Sequence[str] = (),
    weight: float = 0.3,
    tags: Sequence[str] = (),
) -> ChronicleEvent:
    """Create and append a canonical ``ChronicleEvent`` dict to ``state.chronicle``."""
    ev = ChronicleEvent(
        turn=state.turn,
        type=event_type,
        place=state.current_level_id,
        summary=summary[:200],
        actors=list(actors),
        weight=weight,
        tags=list(tags),
    )
    state.chronicle.append(ev.to_dict())
    return ev


def top_highlights(chronicle: Sequence[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
    """Return top chronicle events ordered by weight descending, then recency."""
    ranked = sorted(
        chronicle,
        key=lambda e: (float(e.get("weight", 0.0)), int(e.get("turn", 0))),
        reverse=True,
    )
    return list(ranked[:limit])


def to_jsonl(chronicle: Iterable[dict[str, Any]]) -> str:
    """Serialize chronicle event dicts to JSONL text."""
    lines = [
        json.dumps(ChronicleEvent.from_dict(ev).to_dict(), sort_keys=True, ensure_ascii=False)
        for ev in chronicle
    ]
    return ("\n".join(lines) + "\n") if lines else ""


def parse_jsonl(text: str) -> list[ChronicleEvent]:
    """Parse JSONL text into ``ChronicleEvent`` objects."""
    events: list[ChronicleEvent] = []
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        events.append(ChronicleEvent.from_dict(json.loads(raw)))
    return events
