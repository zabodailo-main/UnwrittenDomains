"""Typed quests verifiable deterministically against GameState (STORY_AND_GODS.md §3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from udom.engine.game import GameState

OBJECTIVE_TYPES: frozenset[str] = frozenset(
    {"goto", "kill", "fetch", "talk", "survive", "choose", "deliver", "escort"}
)


@dataclass
class QuestObjective:
    """Single verifiable objective inside a ``Quest``."""

    kind: str
    target: str
    done: bool = False
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "target": self.target,
            "done": self.done,
            "params": dict(self.params),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> QuestObjective:
        return cls(
            kind=str(data["kind"]),
            target=str(data["target"]),
            done=bool(data.get("done", False)),
            params=dict(data.get("params", {})),
        )


@dataclass
class Quest:
    """A quest tied to a story thread with typed engine-verified objectives."""

    id: str
    title: str
    thread_id: str | None
    objectives: list[QuestObjective] = field(default_factory=list)
    status: str = "active"  # active | completed | failed

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "thread_id": self.thread_id,
            "objectives": [o.to_dict() for o in self.objectives],
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Quest:
        return cls(
            id=str(data["id"]),
            title=str(data["title"]),
            thread_id=data.get("thread_id"),
            objectives=[QuestObjective.from_dict(o) for o in data.get("objectives", ())],
            status=str(data.get("status", "active")),
        )


def seed_quest_from_thread(
    thread: dict[str, Any],
    *,
    objective_kind: str = "goto",
    target: str = "dng:1:1",
) -> Quest:
    kind = objective_kind if objective_kind in OBJECTIVE_TYPES else "goto"
    tid = str(thread.get("id", "thread"))
    title = str(thread.get("title", "Unwritten Task"))
    return Quest(
        id=f"q_{tid}",
        title=title,
        thread_id=tid,
        objectives=[QuestObjective(kind=kind, target=target)],
    )


def evaluate_quests(state: GameState, quests: list[Quest]) -> list[str]:
    """Verify quest objectives against live ``GameState``. Returns newly completed quest IDs."""
    completed: list[str] = []
    player = state.entities.get(state.player_id)
    held_templates = {
        state.entities.require(iid).template_id
        for iid in (player.inventory if player is not None else ())
        if state.entities.get(iid) is not None
    }
    chron_types = [
        (ev.get("type"), ev.get("actors", ()), ev.get("summary", "")) for ev in state.chronicle
    ]

    for q in quests:
        if q.status != "active":
            continue
        for obj in q.objectives:
            if obj.done:
                continue
            if obj.kind == "goto" and state.current_level_id == obj.target:
                obj.done = True
            elif obj.kind == "fetch" and obj.target in held_templates:
                obj.done = True
            elif obj.kind == "kill":
                if any(
                    et == "kill" and (f"tpl:{obj.target}" in actors or obj.target in summary)
                    for et, actors, summary in chron_types
                ):
                    obj.done = True
            elif obj.kind == "talk":
                if any(
                    et == "talk" and (obj.target in actors or obj.target in summary)
                    for et, actors, summary in chron_types
                ):
                    obj.done = True
            elif obj.kind == "survive":
                need_turns = int(obj.params.get("turns", 10))
                if state.turn >= need_turns and (
                    not obj.target or state.current_level_id == obj.target
                ):
                    obj.done = True
        if q.objectives and all(o.done for o in q.objectives):
            q.status = "completed"
            completed.append(q.id)
    return completed
