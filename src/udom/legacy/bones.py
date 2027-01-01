"""Weaving fallen heroes into future worlds as ghosts, graves, or rumors."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from udom.engine.level import Level
from udom.engine.rng import Rng
from udom.legacy.legends import LegendEntry
from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState

BONE_KINDS: tuple[str, ...] = ("ghost", "grave", "rumor")


def select_legends_for_world(
    legends: Sequence[LegendEntry],
    rng: Rng,
    *,
    count: int = 3,
) -> list[LegendEntry]:
    """Deterministically select up to ``count`` unique legends using ``rng``."""
    if count <= 0 or not legends:
        return []
    seen: set[str] = set()
    unique: list[LegendEntry] = []
    for entry in legends:
        if entry.run_id not in seen and not entry.won:  # Winners left no bones.
            seen.add(entry.run_id)
            unique.append(entry)
    pool = list(unique)
    rng.shuffle(pool)
    return pool[: min(count, len(pool))]


def _find_open_tile(
    state: GameState,
    level: Level,
    terrain_defs: Mapping[str, dict[str, Any]],
) -> tuple[int, int] | None:
    rng = state.rng.stream("bones")
    candidates: list[tuple[int, int]] = []
    for y in range(1, max(1, level.height - 1)):
        for x in range(1, max(1, level.width - 1)):
            if not level.is_passable(x, y, terrain_defs):
                continue
            if state.entities.actor_at(level.id, x, y) is not None:
                continue
            candidates.append((x, y))
    if not candidates:
        return None
    return rng.choice(candidates)


def weave_legend_into_level(
    state: GameState,
    level: Level,
    legend: LegendEntry,
    rules_def: Mapping[str, Any],
    *,
    kind: str | None = None,
) -> dict[str, Any]:
    """Weave a fallen hero into ``level`` as a ``ghost``, ``grave``, or ``rumor``."""
    terrain_defs = {str(t["id"]): t for t in rules_def.get("terrain", ())}
    rng = state.rng.stream("bones")
    chosen = kind if kind in BONE_KINDS else rng.choice(BONE_KINDS)
    pos = _find_open_tile(state, level, terrain_defs) if chosen in ("ghost", "grave") else None

    if chosen == "ghost" and pos is not None:
        gx, gy = pos
        hp = float(max(12, min(40, 12 + legend.turn // 10)))
        actor = state.entities.create(
            "actor",
            f"Ghost of {legend.player_name}",
            "G",
            "cyan",
            pos=(level.id, gx, gy),
            tags={"undead", "ghost", "legend"},
            stats={"hp": hp, "hp_max": hp, "str": 10.0, "dex": 11.0, "speed": 95.0},
            state={"legend_run_id": legend.run_id, "cause_of_death": legend.cause_of_death},
            faction="hostile",
            ai="wander",
        )
        msg = f"A cold whisper echoes: '{legend.player_name} once walked here...'"
        append_event(
            state,
            "discover",
            f"Encountered the shade of {legend.player_name} ({legend.world_name}).",
            actors=[f"e:{actor.id}"],
            weight=0.65,
            tags=["legend", "ghost", legend.run_id],
        )
        return {"kind": "ghost", "entity_id": actor.id, "pos": [gx, gy], "message": msg}

    if chosen == "grave" and pos is not None:
        gx, gy = pos
        relic = legend.notable_items[0] if legend.notable_items else None
        if relic is not None:
            name = str(relic.get("name", f"{legend.player_name}'s Relic"))
            tpl_id = str(relic.get("template_id", ""))
            glyph = str(relic.get("glyph", "/"))
            color = str(relic.get("color", "yellow"))
            stats = {k: float(v) for k, v in relic.get("stats", {}).items()}
            tags = set(relic.get("tags", ())) | {"legend_relic"}
        else:
            name = f"Grave Marker of {legend.player_name}"
            tpl_id = ""
            glyph = "+"
            color = "grey"
            stats = {"value": 15.0}
            tags = {"legend_grave"}
        item = state.entities.create(
            "item",
            name,
            glyph,
            color,
            pos=(level.id, gx, gy),
            template_id=tpl_id,
            tags=tags,
            stats=stats,
            state={
                "inscription": (
                    f"Here fell {legend.player_name} ({legend.player_race} {legend.player_class}) "
                    f"after {legend.turn} turns: {legend.cause_of_death}."
                ),
                "legend_run_id": legend.run_id,
            },
        )
        msg = f"You sense a weathered grave remembering {legend.player_name}."
        append_event(
            state,
            "discover",
            f"Found a grave of {legend.player_name} in {level.name}.",
            actors=[f"e:{item.id}"],
            weight=0.55,
            tags=["legend", "grave", legend.run_id],
        )
        return {"kind": "grave", "entity_id": item.id, "pos": [gx, gy], "message": msg}

    # Rumor fallback (always safe even if no open tile is available).
    rumor = (
        f"Old tales tell of {legend.player_name}, a {legend.player_race} {legend.player_class} "
        f"lost in {legend.world_name} ({legend.cause_of_death})."
    )
    state.add_message(rumor)
    append_event(
        state,
        "discover",
        rumor[:200],
        weight=0.45,
        tags=["legend", "rumor", legend.run_id],
    )
    return {"kind": "rumor", "entity_id": None, "pos": None, "message": rumor}
