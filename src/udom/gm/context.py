"""Context packer for GM adjudication and NPC dialogue calls."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.bosses import boss_of
from udom.engine.items import format_item_stats, item_slot
from udom.engine.needs import SKIN_SIPS, sips
from udom.engine.needs import levels as needs_levels
from udom.engine.recognition import is_unknown, seen_as
from udom.engine.skills import player_skill_rows
from udom.gods.piety import deed_label, is_engine_deed
from udom.rules.client import RulesInterface
from udom.rules.content import stat_name
from udom.story.state import StoryState

if TYPE_CHECKING:
    from udom.engine.game import GameState


def _known_stats(item: Any) -> dict[str, float]:
    """Return an item's stats, or none if the hero doesn't recognize it."""
    return {} if is_unknown(item) else {k: float(v) for k, v in item.stats.items()}


def pack_gm_context(
    state: GameState,
    rules: RulesInterface,
    *,
    radius: int = 4,
    story: StoryState | None = None,
    chronicle_limit: int = 8,
) -> dict[str, Any]:
    """Pack a compact, grounded snapshot of the player's surroundings and story state."""
    rdef = rules.define()
    player = state.player()
    level = state.current_level()
    terrain_defs = {str(t["id"]): t for t in rdef.get("terrain", ())}

    px, py = (player.pos[1], player.pos[2]) if player.pos is not None else (0, 0)
    visible_tiles: list[dict[str, Any]] = []
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            tx, ty = px + dx, py + dy
            if not level.in_bounds(tx, ty):
                continue
            idx = level.index(tx, ty)
            if (tx, ty) not in level.visible and (dx, dy) != (0, 0):
                continue
            tid = str(level.terrain[idx])
            visible_tiles.append(
                {
                    "name": str(terrain_defs.get(tid, {}).get("name") or tid.replace("_", " ")),
                    "x": tx,
                    "y": ty,
                    "dx": dx,
                    "dy": dy,
                    "terrain": tid,
                    "glyph": str(terrain_defs.get(tid, {}).get("glyph", "?")),
                }
            )

    adjacent_entities: list[dict[str, Any]] = []
    for ent in state.entities.all():
        if ent.id == player.id or ent.pos is None or ent.pos[0] != level.id:
            continue
        dist = max(abs(ent.pos[1] - px), abs(ent.pos[2] - py))
        if dist <= radius:
            template_id, tags = seen_as(ent)
            entry: dict[str, Any] = {
                "id": ent.id,
                "kind": ent.kind,
                "name": ent.name,
                "template_id": template_id or None,
                "faction": ent.faction,
                "tags": sorted(tags),
                "x": ent.pos[1],
                "y": ent.pos[2],
                "distance": dist,
            }
            if ent.kind == "item":
                entry["slot"] = item_slot(ent, rdef)
                entry["stats"] = _known_stats(ent)
                entry["stats_text"] = format_item_stats(ent, rules_def=rdef, include_slot=True)
            else:
                entry["hp"] = ent.stats.get(str(rdef.get("life_stat", "hp")))
            adjacent_entities.append(entry)
    adjacent_entities.sort(key=lambda e: (int(e["distance"]), int(e["id"])))

    equipped_by_id = {iid: slot for slot, iid in player.equipment.items()}
    inventory: list[dict[str, Any]] = []
    for iid in player.inventory:
        item = state.entities.get(iid)
        if item is None:
            continue
        template_id, tags = seen_as(item)
        inventory.append(
            {
                "id": item.id,
                "name": item.name,
                "template_id": template_id or None,
                "tags": sorted(tags),
                "slot": item_slot(item, rdef),
                "equipped_slot": equipped_by_id.get(item.id),
                "stats": _known_stats(item),
                "stats_text": format_item_stats(
                    item, rules_def=rdef, include_slot=True, include_value=True
                ),
            }
        )

    active_laws = [
        {
            "id": str(meta.get("id", "")),
            "title": str(meta.get("title", "")),
            "text": str(meta.get("text", "")),
            "mechanics": str(meta.get("mechanics", "")),
        }
        for meta in rules.laws_metadata()
    ]

    threads = story.active_threads() if story is not None else list(state.story_threads)
    compact_threads = [
        {
            "id": str(t.get("id", "")),
            "title": str(t.get("title", "")),
            "status": str(t.get("status", "active")),
            "tension": float(t.get("tension", 0.0)),
        }
        for t in threads[:6]
    ]

    recent_chronicle = [
        {
            "turn": int(ev.get("turn", 0)),
            "type": str(ev.get("type", "")),
            "summary": str(ev.get("summary", "")),
        }
        for ev in state.chronicle[-chronicle_limit:]
    ]

    boss = boss_of(state, level.id)
    status_names = {s["id"]: str(s["name"]) for s in rdef.get("statuses", ())}
    return {
        "world_name": state.world_name,
        "rules_version": state.rules_version,
        "turn": state.turn,
        "level_id": level.id,
        "danger": int(getattr(level, "danger", 1)),
        "boss": boss.name if boss is not None else None,
        "player": {
            "id": player.id,
            "name": player.name,
            "race": state.player_race,
            "class": state.player_class,
            "pos": [px, py],
            "stats": {k: float(v) for k, v in player.stats.items()},
            "needs": {k: round(v) for k, v in needs_levels(player).items()},
            "waterskin": f"{sips(player)}/{SKIN_SIPS} drinks",
            "statuses": [status_names.get(s, s) for s in sorted(player.statuses)],
            "skills": [
                {
                    "id": sk["id"],
                    "name": sk["name"],
                    "rank": sk["rank"],
                    "governing_stat": sk["governing_stat"],
                }
                for sk in player_skill_rows(player, rdef, state.world_concept)
            ],
        },
        "visible_tiles": visible_tiles,
        "adjacent_entities": adjacent_entities,
        "inventory": inventory,
        "active_laws": active_laws,
        "active_threads": compact_threads,
        "recent_chronicle": recent_chronicle,
        "piety": {k: int(v) for k, v in sorted(state.piety.items())},
        "gods": [
            {
                "id": g.get("id"),
                "name": g.get("name"),
                "likes": [deed_label(t) for t in g.get("likes", ()) if not is_engine_deed(t)],
                "dislikes": [
                    deed_label(t) for t in g.get("dislikes", ()) if not is_engine_deed(t)
                ],
            }
            for g in state.pantheon
        ],
        "known_terrain_ids": sorted(terrain_defs.keys()),
        "money_name": stat_name(rdef, "gold"),
        "energy_name": stat_name(rdef, "pp"),
    }
