"""Codex records tracking active laws, prayer history, pantheon, races, and classes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CodexEntry:
    """History record for a law creation, replacement, or removal."""

    version: int
    action: str  # genesis | add | replace | remove
    law_id: str
    title: str
    turn: int
    god_id: str | None = None
    old_text: str = ""
    new_text: str = ""
    mechanics: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": int(self.version),
            "action": self.action,
            "law_id": self.law_id,
            "title": self.title,
            "turn": int(self.turn),
            "god_id": self.god_id,
            "old_text": self.old_text,
            "new_text": self.new_text,
            "mechanics": self.mechanics,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CodexEntry:
        return cls(
            version=int(data.get("version", 1)),
            action=str(data.get("action", "genesis")),
            law_id=str(data.get("law_id", "")),
            title=str(data.get("title", "")),
            turn=int(data.get("turn", 0)),
            god_id=data.get("god_id"),
            old_text=str(data.get("old_text", "")),
            new_text=str(data.get("new_text", "")),
            mechanics=str(data.get("mechanics", "")),
        )


@dataclass
class Codex:
    """In-world encyclopedia displayed in ``ui/views/codex.py``."""

    laws: list[dict[str, Any]] = field(default_factory=list)
    gods: list[dict[str, Any]] = field(default_factory=list)
    races: list[dict[str, Any]] = field(default_factory=list)
    classes: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    abilities: list[dict[str, Any]] = field(default_factory=list)
    piety: dict[str, int] = field(default_factory=dict)
    patron_god_id: str | None = None
    # Which skill a law's random gift became, by law id.
    picks: dict[str, str] = field(default_factory=dict)

    def record_change(self, entry: CodexEntry) -> None:
        self.history.append(entry.to_dict())

    @classmethod
    def from_game(
        cls,
        rules_def: dict[str, Any],
        laws_meta: list[dict[str, Any]],
        pantheon: list[dict[str, Any]],
        history: list[dict[str, Any]] | None = None,
        *,
        piety: dict[str, int] | None = None,
        patron_god_id: str | None = None,
        picks: dict[str, str] | None = None,
    ) -> Codex:
        return cls(
            laws=list(laws_meta),
            gods=list(pantheon),
            races=list(rules_def.get("races", ())),
            classes=list(rules_def.get("classes", ())),
            history=list(history or ()),
            abilities=list(rules_def.get("abilities", ())),
            piety=dict(piety or {}),
            patron_god_id=patron_god_id,
            picks=dict(picks or {}),
        )
