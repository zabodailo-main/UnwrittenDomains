"""Closed effect-op set validator and applier (RULES_API.md §4)."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from udom.engine import difficulty
from udom.engine.cues import cue
from udom.engine.entities import Entity
from udom.engine.level import Level

if TYPE_CHECKING:
    from udom.engine.game import GameState

VALID_OPS: frozenset[str] = frozenset(
    {
        "damage",
        "heal",
        "mod_stat",
        "set_stat",
        "add_status",
        "remove_status",
        "move",
        "knockback",
        "spawn",
        "destroy",
        "give_item",
        "take_item",
        "set_state",
        "grant_xp",
        "piety",
        "reveal",
        "message",
        "chronicle",
        "noop",
    }
)


@dataclass(frozen=True)
class OpError:
    """Validation error for a single rejected op."""

    index: int
    op: str
    reason: str


@dataclass
class OpApplyResult:
    """Outcome summary returned by ``apply_ops``."""

    applied: int = 0
    rejected: list[OpError] = field(default_factory=list)
    spawned_ids: list[int] = field(default_factory=list)
    destroyed_ids: list[int] = field(default_factory=list)
    damaged: list[tuple[int, float, int | None]] = field(default_factory=list)
    xp_granted: list[tuple[int, int]] = field(default_factory=list)
    chronicle_events: list[dict[str, Any]] = field(default_factory=list)


def _is_finite_num(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _is_int_like(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_jsonable(value: Any) -> bool:
    try:
        json.dumps(value)
        return True
    except (TypeError, ValueError):
        return False


def _stat_bounds(rules_def: Mapping[str, Any], stat_id: str) -> tuple[float, float] | None:
    for sd in rules_def.get("stats", ()):
        if sd.get("id") == stat_id:
            return float(sd.get("min", -1e9)), float(sd.get("max", 1e9))
    return None


def _max_stat_for(rules_def: Mapping[str, Any], stat_id: str) -> str | None:
    for sd in rules_def.get("stats", ()):
        if sd.get("id") == stat_id:
            return sd.get("max_stat")
    return None


def _terrain_map(rules_def: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in rules_def.get("terrain", ())}


def _valid_status_ids(rules_def: Mapping[str, Any]) -> set[str]:
    return {s["id"] for s in rules_def.get("statuses", ())}


def _valid_templates(rules_def: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    items = {t["id"]: t for t in rules_def.get("item_templates", ())}
    monsters = {t["id"]: t for t in rules_def.get("monster_templates", ())}
    return items, monsters


def _default_spawn(
    state: GameState,
    template_id: str,
    level: Level,
    x: int,
    y: int,
    faction: str | None,
    rules_def: Mapping[str, Any],
) -> Entity | None:
    items, monsters = _valid_templates(rules_def)
    if template_id in monsters:
        tpl = monsters[template_id]
        return state.entities.create(
            "actor",
            str(tpl["name"]),
            str(tpl.get("glyph", "m")),
            str(tpl.get("color", "white")),
            pos=(level.id, x, y),
            template_id=template_id,
            tags=set(tpl.get("tags", ())),
            stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
            faction=faction if faction is not None else tpl.get("faction", "hostile"),
            ai=tpl.get("ai", "chase"),
        )
    if template_id in items:
        tpl = items[template_id]
        return state.entities.create(
            "item",
            str(tpl["name"]),
            str(tpl.get("glyph", "?")),
            str(tpl.get("color", "white")),
            pos=(level.id, x, y),
            template_id=template_id,
            tags=set(tpl.get("tags", ())),
            stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
            state=dict(tpl.get("state", {})),
        )
    return None


def _clamp_stat(entity: Entity, stat_id: str, value: float, rules_def: Mapping[str, Any]) -> float:
    bounds = _stat_bounds(rules_def, stat_id)
    if bounds is not None:
        lo, hi = bounds
        value = max(lo, min(hi, value))
    max_stat = _max_stat_for(rules_def, stat_id)
    if max_stat and max_stat in entity.stats:
        value = min(value, float(entity.stats[max_stat]))
    return value


def _step_toward_away(
    level: Level,
    state: GameState,
    entity: Entity,
    fx: int,
    fy: int,
    distance: int,
    terrain_defs: Mapping[str, dict[str, Any]],
) -> None:
    if entity.pos is None:
        return
    lid, x, y = entity.pos
    if lid != level.id:
        return
    dx = 0 if x == fx else (1 if x > fx else -1)
    dy = 0 if y == fy else (1 if y > fy else -1)
    if dx == 0 and dy == 0:
        return
    for _ in range(max(0, distance)):
        nx, ny = x + dx, y + dy
        if not level.is_passable(nx, ny, terrain_defs):
            break
        if state.entities.actor_at(level.id, nx, ny) is not None:
            break
        x, y = nx, ny
    entity.pos = (lid, x, y)


def validate_op_shape(op: Any) -> str | None:
    """Return an error string if ``op`` is not a structurally valid op dict."""
    if not isinstance(op, dict):
        return "op must be a dict"
    name = op.get("op")
    if not isinstance(name, str) or name not in VALID_OPS:
        return f"unknown op: {name!r}"
    return None


def _status_display_name(rules_def: Mapping[str, Any], status_id: str) -> str:
    """Return the themed display name for ``status_id``, or ``''`` if absent."""
    for entry in rules_def.get("statuses", ()):
        if isinstance(entry, Mapping) and entry.get("id") == status_id:
            return str(entry.get("name", ""))
    return ""


def _tell_scaled(state: GameState, message: Any, before: float, after: float) -> None:
    """Correct the damage that the message of a hit names."""
    old = message.text
    message.text = re.sub(rf"\bfor {before:g}(?![\d.]*\d)", f"for {after:g}", old, count=1)
    if state.unread_messages and state.unread_messages[-1] == old:
        state.unread_messages[-1] = message.text


def _cue_damage(state: GameState, op: dict[str, Any], target_id: int, critical: bool) -> None:
    if target_id == state.player_id:
        cue(state, "ache" if op.get("kind") in ("poison", "bleed") else "hurt")
    else:
        cue(state, "critical" if critical else "hit", state.entities.get(target_id))


def apply_ops(
    state: GameState,
    ops_list: Sequence[Any],
    rules_def: Mapping[str, Any],
    *,
    spawn_factory: Callable[..., Entity | None] | None = None,
) -> OpApplyResult:
    """Validate and apply a sequence of effect ops to ``state``."""
    result = OpApplyResult()
    life_stat = str(rules_def.get("life_stat", "hp"))
    terrain_defs = _terrain_map(rules_def)
    valid_statuses = _valid_status_ids(rules_def)
    known_items, known_monsters = _valid_templates(rules_def)
    piety_cfg = rules_def.get("piety", {})
    piety_min = int(piety_cfg.get("min", -100))
    piety_max = int(piety_cfg.get("max", 100))
    level: Level | None = state.levels.get(state.current_level_id)
    last_batch_msg: Any = None
    pending_status_tag = ""

    for idx, raw_op in enumerate(ops_list):
        shape_err = validate_op_shape(raw_op)
        if shape_err is not None:
            result.rejected.append(
                OpError(idx, str(getattr(raw_op, "get", lambda *_: "?")("op")), shape_err)
            )
            continue

        op_name: str = raw_op["op"]
        msg_count_before = len(state.messages)
        if op_name == "damage":
            hit = difficulty.scale_hit(state, raw_op)
            if hit is not raw_op and last_batch_msg is not None:
                _tell_scaled(state, last_batch_msg, raw_op["amount"], hit["amount"])
            raw_op = hit
        try:
            err = _apply_one(
                state=state,
                level=level,
                op=raw_op,
                op_name=op_name,
                rules_def=rules_def,
                life_stat=life_stat,
                terrain_defs=terrain_defs,
                valid_statuses=valid_statuses,
                known_items=known_items,
                known_monsters=known_monsters,
                piety_min=piety_min,
                piety_max=piety_max,
                spawn_factory=spawn_factory,
                result=result,
            )
        except Exception as exc:  # Defensive: never crash engine on malformed op.
            err = f"exception: {type(exc).__name__}: {exc}"

        if err is not None:
            result.rejected.append(OpError(idx, op_name, err))
        else:
            result.applied += 1
            from udom.ui.views.console import classify_affliction_tag

            if op_name == "message":
                if len(state.messages) > msg_count_before:
                    new_msg = state.messages[-1]
                    if new_msg.importance != "math":
                        last_batch_msg = new_msg
                        if pending_status_tag:
                            if pending_status_tag == "buff":
                                new_msg.tag = "buff"
                            else:
                                new_msg.tag = classify_affliction_tag(
                                    kind=pending_status_tag, text_hint=new_msg.text
                                )
                            pending_status_tag = ""
            elif op_name == "damage":
                if result.damaged and result.damaged[-1][1] > 0:
                    critical = last_batch_msg is not None and "critical" in last_batch_msg.text
                    _cue_damage(state, raw_op, result.damaged[-1][0], critical)
                if (
                    result.damaged
                    and result.damaged[-1][0] == state.player_id
                    and result.damaged[-1][1] > 0
                ):
                    raw_kind = str(raw_op.get("kind", "physical"))
                    hint_parts: list[str] = []
                    if last_batch_msg is not None:
                        hint_parts.append(last_batch_msg.text)
                    if raw_kind == "poison":
                        hint_parts.append(_status_display_name(rules_def, "poisoned"))
                    dmg_tag = classify_affliction_tag(
                        kind=raw_kind, text_hint=" ".join(hint_parts)
                    )
                    if state.messages:
                        state.messages[-1].tag = dmg_tag
                    if (
                        last_batch_msg is not None
                        and len(state.messages) >= 2
                        and state.messages[-2] is last_batch_msg
                    ):
                        last_batch_msg.tag = dmg_tag
                last_batch_msg = None
                pending_status_tag = ""
            elif op_name == "add_status" and raw_op.get("target") == state.player_id:
                sid = str(raw_op.get("status", ""))
                disp = _status_display_name(rules_def, sid)
                stag = classify_affliction_tag(status_id=sid, text_hint=disp)
                if (
                    last_batch_msg is not None
                    and state.messages
                    and state.messages[-1] is last_batch_msg
                    and not last_batch_msg.tag
                ):
                    last_batch_msg.tag = stag
                else:
                    pending_status_tag = stag

    return result


def _apply_one(
    *,
    state: GameState,
    level: Level | None,
    op: dict[str, Any],
    op_name: str,
    rules_def: Mapping[str, Any],
    life_stat: str,
    terrain_defs: Mapping[str, dict[str, Any]],
    valid_statuses: set[str],
    known_items: dict[str, Any],
    known_monsters: dict[str, Any],
    piety_min: int,
    piety_max: int,
    spawn_factory: Callable[..., Entity | None] | None,
    result: OpApplyResult,
) -> str | None:
    if op_name == "noop":
        return None

    if op_name == "message":
        text = op.get("text")
        if not isinstance(text, str):
            return "message text must be str"
        if len(text) > 200:
            return "message text exceeds 200 chars"
        importance = str(op.get("importance", "normal"))
        state.add_message(text, importance=importance)
        return None

    if op_name == "chronicle":
        event_type = op.get("event_type")
        summary = op.get("summary")
        if not isinstance(event_type, str) or not event_type:
            return "chronicle event_type must be non-empty str"
        if not isinstance(summary, str) or not summary:
            return "chronicle summary must be non-empty str"
        weight = op.get("weight", 0.5)
        if not _is_finite_num(weight):
            return "chronicle weight must be finite numeric"
        tags = op.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
            return "chronicle tags must be list[str]"
        event = {
            "turn": state.turn,
            "type": event_type,
            "actors": [],
            "place": state.current_level_id,
            "summary": summary[:200],
            "weight": max(0.0, min(1.0, float(weight))),
            "tags": list(tags),
        }
        state.chronicle.append(event)
        result.chronicle_events.append(event)
        return None

    if op_name == "piety":
        god_id = op.get("god_id")
        delta = op.get("delta")
        if not isinstance(god_id, str) or not god_id:
            return "piety god_id must be non-empty str"
        if not _is_finite_num(delta):
            return "piety delta must be numeric"
        cur = state.piety.get(god_id, 0)
        state.piety[god_id] = max(piety_min, min(piety_max, cur + int(delta)))
        from udom.gods.religion import sync_player_divine_state

        sync_player_divine_state(state)
        return None

    if op_name == "spawn":
        if level is None:
            return "no active level for spawn"
        tpl_id = op.get("template_id")
        pos = op.get("pos")
        if not isinstance(tpl_id, str) or (
            tpl_id not in known_items and tpl_id not in known_monsters
        ):
            return f"unknown template_id: {tpl_id!r}"
        if (
            not isinstance(pos, (list, tuple))
            or len(pos) != 2
            or not _is_int_like(pos[0])
            or not _is_int_like(pos[1])
        ):
            return "spawn pos must be [int, int]"
        x, y = int(pos[0]), int(pos[1])
        if not level.is_passable(x, y, terrain_defs):
            return f"spawn pos ({x}, {y}) is not passable"
        if tpl_id in known_monsters and state.entities.actor_at(level.id, x, y) is not None:
            return f"spawn pos ({x}, {y}) occupied by actor"
        faction = op.get("faction")
        factory = spawn_factory or _default_spawn
        ent = factory(state, tpl_id, level, x, y, faction, rules_def)
        if ent is None:
            return f"spawn failed for {tpl_id!r}"
        result.spawned_ids.append(ent.id)
        return None

    if op_name == "reveal":
        if level is None:
            return "no active level for reveal"
        ent_id = op.get("entity")
        pos = op.get("pos")
        radius = op.get("radius", 0)
        if not _is_int_like(radius) or radius < 0:
            return "reveal radius must be non-negative int"
        if ent_id is not None:
            ent = state.entities.get(int(ent_id)) if _is_int_like(ent_id) else None
            if ent is None or ent.pos is None or ent.pos[0] != level.id:
                return f"reveal target entity missing: {ent_id!r}"
            level.memory.add(level.index(ent.pos[1], ent.pos[2]))
            return None
        if (
            not isinstance(pos, (list, tuple))
            or len(pos) != 2
            or not _is_int_like(pos[0])
            or not _is_int_like(pos[1])
        ):
            return "reveal requires pos or entity"
        cx, cy = int(pos[0]), int(pos[1])
        r = min(int(radius), 30)
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy <= r * r and level.in_bounds(cx + dx, cy + dy):
                    level.memory.add(level.index(cx + dx, cy + dy))
        return None

    # All remaining ops require a valid target entity.
    target_id = op.get("target")
    if not _is_int_like(target_id):
        return "target must be an int entity id"
    target = state.entities.get(target_id)
    if target is None:
        return f"target entity {target_id} does not exist"

    if op_name == "damage":
        amount = op.get("amount")
        if not _is_finite_num(amount) or float(amount) < 0:
            return "damage amount must be non-negative finite number"
        dmg = float(amount)
        cur = float(target.stats.get(life_stat, 0.0))
        target.stats[life_stat] = _clamp_stat(target, life_stat, cur - dmg, rules_def)
        src = op.get("source")
        src_id = int(src) if _is_int_like(src) else None
        result.damaged.append((target.id, dmg, src_id))
        math = op.get("math")
        if not isinstance(math, str) or not math:
            math = f"{target.name} takes {dmg:g} {op.get('kind', 'physical')} damage"
        left = target.stats[life_stat]
        top = f"/{target.stats[f'{life_stat}_max']:g}" if f"{life_stat}_max" in target.stats else ""
        dmg_tag = ""
        if target.id == state.player_id and dmg > 0:
            from udom.ui.views.console import classify_affliction_tag

            raw_kind = str(op.get("kind", "physical"))
            hint = _status_display_name(rules_def, "poisoned") if raw_kind == "poison" else ""
            dmg_tag = classify_affliction_tag(kind=raw_kind, text_hint=hint)
        state.add_message(
            f"{math[:200]} | {life_stat.upper()} {cur:g}->{left:g}{top}",
            importance="math",
            tag=dmg_tag,
        )
        return None

    if op_name == "heal":
        amount = op.get("amount")
        if not _is_finite_num(amount) or float(amount) < 0:
            return "heal amount must be non-negative finite number"
        stat_id = str(op["stat"]) if op.get("stat") is not None else life_stat
        if _stat_bounds(rules_def, stat_id) is None:
            return f"unknown stat: {stat_id!r}"
        cur = float(target.stats.get(stat_id, 0.0))
        target.stats[stat_id] = _clamp_stat(target, stat_id, cur + float(amount), rules_def)
        return None

    if op_name == "mod_stat":
        stat_id = op.get("stat")
        delta = op.get("delta")
        if not isinstance(stat_id, str) or _stat_bounds(rules_def, stat_id) is None:
            return f"unknown stat: {stat_id!r}"
        if not _is_finite_num(delta):
            return "mod_stat delta must be finite numeric"
        cur = float(target.stats.get(stat_id, 0.0))
        target.stats[stat_id] = _clamp_stat(target, stat_id, cur + float(delta), rules_def)
        return None

    if op_name == "set_stat":
        stat_id = op.get("stat")
        value = op.get("value")
        if not isinstance(stat_id, str) or _stat_bounds(rules_def, stat_id) is None:
            return f"unknown stat: {stat_id!r}"
        if not _is_finite_num(value):
            return "set_stat value must be finite numeric"
        target.stats[stat_id] = _clamp_stat(target, stat_id, float(value), rules_def)
        return None

    if op_name == "add_status":
        status = op.get("status")
        turns = op.get("turns")
        if not isinstance(status, str) or (valid_statuses and status not in valid_statuses):
            return f"unknown status: {status!r}"
        if not _is_int_like(turns) or turns <= 0:
            return "add_status turns must be positive int"
        data = op.get("data", {})
        if not isinstance(data, dict) or not _is_jsonable(data):
            return "add_status data must be JSON-serializable dict"
        target.statuses[status] = {"turns_left": int(turns), "data": dict(data)}
        return None

    if op_name == "remove_status":
        status = op.get("status")
        if not isinstance(status, str) or not status:
            return "remove_status status must be non-empty str"
        target.statuses.pop(status, None)
        return None

    if op_name == "move":
        if level is None:
            return "no active level for move"
        pos = op.get("pos")
        if (
            not isinstance(pos, (list, tuple))
            or len(pos) != 2
            or not _is_int_like(pos[0])
            or not _is_int_like(pos[1])
        ):
            return "move pos must be [int, int]"
        nx, ny = int(pos[0]), int(pos[1])
        if not level.is_passable(nx, ny, terrain_defs):
            return f"move destination ({nx}, {ny}) is not passable"
        occupant = state.entities.actor_at(level.id, nx, ny)
        if target.kind == "actor" and occupant is not None and occupant.id != target.id:
            return f"move destination ({nx}, {ny}) occupied by actor {occupant.id}"
        target.pos = (level.id, nx, ny)
        return None

    if op_name == "knockback":
        if level is None:
            return "no active level for knockback"
        from_pos = op.get("from")
        dist = op.get("distance", 1)
        if (
            not isinstance(from_pos, (list, tuple))
            or len(from_pos) != 2
            or not _is_int_like(from_pos[0])
            or not _is_int_like(from_pos[1])
        ):
            return "knockback from must be [int, int]"
        if not _is_int_like(dist) or dist < 0 or dist > 10:
            return "knockback distance must be int in 0..10"
        _step_toward_away(
            level, state, target, int(from_pos[0]), int(from_pos[1]), dist, terrain_defs
        )
        return None

    if op_name == "destroy":
        if target.id == state.player_id:
            return "cannot destroy player entity directly"
        # Clean up references in inventories/equipment.
        for ent in state.entities.all():
            if target.id in ent.inventory:
                ent.inventory.remove(target.id)
            for slot in [s for s, iid in ent.equipment.items() if iid == target.id]:
                del ent.equipment[slot]
        state.entities.remove(target.id)
        result.destroyed_ids.append(target.id)
        return None

    if op_name == "give_item":
        tpl_id = op.get("template_id")
        item_id = op.get("item_id")
        count = op.get("count", 1)
        if not _is_int_like(count) or count <= 0 or count > 20:
            return "give_item count must be int in 1..20"
        if item_id is not None:
            if not _is_int_like(item_id):
                return "give_item item_id must be int"
            item = state.entities.get(item_id)
            if item is None or item.kind != "item":
                return f"item {item_id} not found"
            item.pos = None
            if item.id not in target.inventory:
                target.inventory.append(item.id)
            return None
        if not isinstance(tpl_id, str) or tpl_id not in known_items:
            return f"unknown item template_id: {tpl_id!r}"
        tpl = known_items[tpl_id]
        for _ in range(count):
            created = state.entities.create(
                "item",
                str(tpl["name"]),
                str(tpl.get("glyph", "?")),
                str(tpl.get("color", "white")),
                pos=None,
                template_id=tpl_id,
                tags=set(tpl.get("tags", ())),
                stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
                state=dict(tpl.get("state", {})),
            )
            target.inventory.append(created.id)
            result.spawned_ids.append(created.id)
        return None

    if op_name == "take_item":
        tpl_id = op.get("template_id")
        item_id = op.get("item_id")
        count = op.get("count", 1)
        if not _is_int_like(count) or count <= 0:
            return "take_item count must be positive int"
        if item_id is not None:
            if not _is_int_like(item_id) or item_id not in target.inventory:
                return f"target does not hold item {item_id!r}"
            target.inventory.remove(item_id)
            for slot in [s for s, iid in target.equipment.items() if iid == item_id]:
                del target.equipment[slot]
            state.entities.remove(item_id)
            result.destroyed_ids.append(item_id)
            return None
        if not isinstance(tpl_id, str) or not tpl_id:
            return "take_item requires template_id or item_id"
        removed = 0
        for held_id in list(target.inventory):
            if removed >= count:
                break
            held = state.entities.get(held_id)
            if held is not None and held.template_id == tpl_id:
                target.inventory.remove(held_id)
                for slot in [s for s, iid in target.equipment.items() if iid == held_id]:
                    del target.equipment[slot]
                state.entities.remove(held_id)
                result.destroyed_ids.append(held_id)
                removed += 1
        if removed == 0:
            return f"target has no items matching {tpl_id!r}"
        return None

    if op_name == "set_state":
        key = op.get("key")
        value = op.get("value")
        if not isinstance(key, str) or not key:
            return "set_state key must be non-empty str"
        if not _is_jsonable(value):
            return "set_state value must be JSON-serializable"
        target.state[key] = value
        return None

    if op_name == "grant_xp":
        amount = op.get("amount")
        if not _is_int_like(amount) or amount < 0:
            return "grant_xp amount must be non-negative int"
        cur = float(target.stats.get("xp", 0.0))
        target.stats["xp"] = _clamp_stat(target, "xp", cur + amount, rules_def)
        result.xp_granted.append((target.id, amount))
        return None

    return f"unhandled op: {op_name}"
