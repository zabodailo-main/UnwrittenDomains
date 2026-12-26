"""StoryState schema, append-only pinned facts, and version migration (STORY_AND_GODS.md §2)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STORY_SCHEMA_VERSION = 1


@dataclass
class StoryState:
    """Canonical compact narrative state persisted as ``story_state.json``."""

    premise: str = ""
    tone: str = "grim"
    world_name: str = "The Old Law"
    threads: list[dict[str, Any]] = field(default_factory=list)
    factions: list[dict[str, Any]] = field(default_factory=list)
    npcs: dict[str, dict[str, Any]] = field(default_factory=dict)
    places: dict[str, dict[str, Any]] = field(default_factory=dict)
    gods: dict[str, dict[str, Any]] = field(default_factory=dict)
    pinned_facts: list[dict[str, Any]] = field(default_factory=list)
    arc: dict[str, Any] = field(
        default_factory=lambda: {
            "phase": "awakening",
            "convergence_score": 0.0,
            "antagonist_ref": None,
            "climax_place": None,
        }
    )
    last_summarized_idx: int = 0
    schema_version: int = STORY_SCHEMA_VERSION

    def add_pinned_fact(self, fact_id: str, text: str, source_event: int) -> bool:
        """Append a canonical fact (append-only; refuses overwriting an existing fact ID)."""
        if any(f.get("id") == fact_id for f in self.pinned_facts):
            return False
        self.pinned_facts.append(
            {"id": str(fact_id), "text": str(text)[:240], "source_event": int(source_event)}
        )
        return True

    def touch_thread(
        self,
        thread_id: str,
        *,
        tension_delta: float = 0.0,
        turn: int = 0,
        status: str | None = None,
    ) -> bool:
        for th in self.threads:
            if th.get("id") == thread_id:
                th["tension"] = max(0.0, min(1.0, float(th.get("tension", 0.0)) + tension_delta))
                th["last_touched_turn"] = int(turn)
                if status is not None:
                    th["status"] = status
                return True
        return False

    def active_threads(self) -> list[dict[str, Any]]:
        return [t for t in self.threads if t.get("status") in ("seeded", "active", "converging")]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "premise": self.premise,
            "tone": self.tone,
            "world_name": self.world_name,
            "threads": [dict(t) for t in self.threads],
            "factions": [dict(f) for f in self.factions],
            "npcs": {k: dict(v) for k, v in sorted(self.npcs.items())},
            "places": {k: dict(v) for k, v in sorted(self.places.items())},
            "gods": {k: dict(v) for k, v in sorted(self.gods.items())},
            "pinned_facts": [dict(p) for p in self.pinned_facts],
            "arc": dict(self.arc),
            "last_summarized_idx": int(self.last_summarized_idx),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StoryState:
        migrated = migrate_story_state(data)
        return cls(
            premise=str(migrated.get("premise", "")),
            tone=str(migrated.get("tone", "grim")),
            world_name=str(migrated.get("world_name", "The Old Law")),
            threads=[dict(t) for t in migrated.get("threads", ())],
            factions=[dict(f) for f in migrated.get("factions", ())],
            npcs={str(k): dict(v) for k, v in migrated.get("npcs", {}).items()},
            places={str(k): dict(v) for k, v in migrated.get("places", {}).items()},
            gods={str(k): dict(v) for k, v in migrated.get("gods", {}).items()},
            pinned_facts=[dict(p) for p in migrated.get("pinned_facts", ())],
            arc=dict(
                migrated.get(
                    "arc",
                    {
                        "phase": "awakening",
                        "convergence_score": 0.0,
                        "antagonist_ref": None,
                        "climax_place": None,
                    },
                )
            ),
            last_summarized_idx=int(migrated.get("last_summarized_idx", 0)),
            schema_version=int(migrated.get("schema_version", STORY_SCHEMA_VERSION)),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    @classmethod
    def load(cls, path: Path) -> StoryState:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


def migrate_story_state(data: dict[str, Any]) -> dict[str, Any]:
    """Migrate legacy v0 story state dicts cleanly to ``STORY_SCHEMA_VERSION``."""
    out = dict(data)
    ver = int(out.get("schema_version", 0))
    if ver < 1:
        out.setdefault("factions", [])
        out.setdefault("npcs", {})
        out.setdefault("places", {})
        out.setdefault("gods", {})
        out.setdefault("pinned_facts", [])
        out.setdefault(
            "arc",
            {
                "phase": "awakening",
                "convergence_score": 0.0,
                "antagonist_ref": None,
                "climax_place": None,
            },
        )
        out.setdefault("last_summarized_idx", 0)
        out["schema_version"] = 1
    return out
