"""XDG legends.jsonl storage and Hall of Legends loader."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.config import data_dir
from udom.story.chronicle import top_highlights

if TYPE_CHECKING:
    from udom.engine.game import GameState


def legends_path(base_dir: Path | None = None) -> Path:
    """Return path to ``legends.jsonl`` under XDG data dir (or ``base_dir``)."""
    root = data_dir() if base_dir is None else Path(base_dir)
    return root / "legends.jsonl"


@dataclass
class LegendEntry:
    """Compact record of a finished run, persisted in ``legends.jsonl``."""

    run_id: str
    seed: int
    player_name: str
    player_race: str
    player_class: str
    world_name: str
    turn: int
    cause_of_death: str = "Unknown fate"
    rules_version: int = 0
    highlights: list[str] = field(default_factory=list)
    notable_items: list[dict[str, Any]] = field(default_factory=list)
    won: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "seed": int(self.seed),
            "player_name": self.player_name,
            "player_race": self.player_race,
            "player_class": self.player_class,
            "world_name": self.world_name,
            "turn": int(self.turn),
            "cause_of_death": self.cause_of_death,
            "rules_version": int(self.rules_version),
            "highlights": [str(h)[:160] for h in self.highlights[:5]],
            "notable_items": [dict(i) for i in self.notable_items[:3]],
            "won": self.won,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LegendEntry:
        return cls(
            run_id=str(data.get("run_id", "")),
            seed=int(data.get("seed", 0)),
            player_name=str(data.get("player_name", "Wanderer")),
            player_race=str(data.get("player_race", "")),
            player_class=str(data.get("player_class", "")),
            world_name=str(data.get("world_name", "The Old Law")),
            turn=int(data.get("turn", 0)),
            cause_of_death=str(data.get("cause_of_death", "Unknown fate")),
            rules_version=int(data.get("rules_version", 0)),
            highlights=[str(h) for h in data.get("highlights", ())],
            notable_items=[dict(i) for i in data.get("notable_items", ()) if isinstance(i, dict)],
            won=bool(data.get("won", False)),
        )

    @classmethod
    def from_game_state(cls, state: GameState) -> LegendEntry:
        player = state.entities.get(state.player_id)
        pname = player.name if player is not None else "Wanderer"
        hi_events = top_highlights(state.chronicle, limit=5)
        highlights = [str(ev.get("summary", "")) for ev in hi_events if ev.get("summary")]
        notable: list[dict[str, Any]] = []
        if player is not None:
            for iid in player.inventory[:3]:
                item = state.entities.get(iid)
                if item is None:
                    continue
                notable.append(
                    {
                        "name": item.name,
                        "template_id": item.template_id,
                        "glyph": item.glyph,
                        "color": item.color,
                        "tags": sorted(item.tags),
                        "stats": {k: float(v) for k, v in item.stats.items()},
                    }
                )
        return cls(
            run_id=state.run_id,
            seed=state.seed,
            player_name=pname,
            player_race=state.player_race,
            player_class=state.player_class,
            world_name=state.world_name,
            turn=state.turn,
            cause_of_death=state.cause_of_death or "Vanished into the mist",
            rules_version=state.rules_version,
            highlights=highlights,
            notable_items=notable,
            won=state.won,
        )


def export_legend(state: GameState, path: Path | None = None) -> LegendEntry:
    """Append a ``LegendEntry`` derived from ``state`` to ``legends.jsonl``."""
    target = legends_path() if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    entry = LegendEntry.from_game_state(state)
    line = json.dumps(entry.to_dict(), sort_keys=True, ensure_ascii=False) + "\n"
    with target.open("a", encoding="utf-8") as handle:
        handle.write(line)
    return entry


def load_legends(path: Path | None = None) -> list[LegendEntry]:
    """Load all valid ``LegendEntry`` records from ``legends.jsonl`` (newest first)."""
    target = legends_path() if path is None else Path(path)
    if not target.is_file():
        return []
    entries: list[LegendEntry] = []
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("run_id"):
            entries.append(LegendEntry.from_dict(data))
    entries.reverse()
    return entries
