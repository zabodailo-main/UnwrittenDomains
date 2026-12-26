"""Main game loop, GameState container, event bus, and background-result draining."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from udom.engine.entities import EntityStore
from udom.engine.rng import RngManager


@dataclass
class GameMessage:
    """A single message in the game log."""

    turn: int
    text: str
    importance: str = "normal"

    def to_dict(self) -> dict[str, Any]:
        return {"turn": self.turn, "text": self.text, "importance": self.importance}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GameMessage:
        return cls(
            turn=int(data["turn"]),
            text=str(data["text"]),
            importance=str(data.get("importance", "normal")),
        )


@dataclass
class GameState:
    """Complete serializable state of a single Unwritten Domains run."""

    run_id: str
    seed: int
    turn: int = 0
    player_id: int = 1
    current_level_id: str = ""
    entities: EntityStore = field(default_factory=EntityStore)
    levels: dict[str, Any] = field(default_factory=dict)
    overworld: Any = None
    rng: RngManager = field(default_factory=lambda: RngManager(0))
    messages: list[GameMessage] = field(default_factory=list)
    chronicle: list[dict[str, Any]] = field(default_factory=list)
    piety: dict[str, int] = field(default_factory=dict)
    alive: bool = True
    cause_of_death: str = ""
    rules_version: int = 0
    world_name: str = "The Old Law"
    player_race: str = ""
    player_class: str = ""
    unread_messages: list[str] = field(default_factory=list)
    next_dungeon_id: int = 1
    next_town_id: int = 1
    near_death_warned: bool = False

    def add_message(self, text: str, importance: str = "normal") -> None:
        """Append a message to the log and unread queue."""
        cleaned = text.strip()
        if not cleaned:
            return
        self.messages.append(GameMessage(turn=self.turn, text=cleaned, importance=importance))
        self.unread_messages.append(cleaned)
        if len(self.messages) > 500:
            self.messages = self.messages[-500:]

    def player(self) -> Any:
        """Return the player entity."""
        return self.entities.require(self.player_id)

    def current_level(self) -> Any:
        """Return the active level."""
        return self.levels[self.current_level_id]
