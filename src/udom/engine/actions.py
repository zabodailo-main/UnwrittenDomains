"""Player and monster actions calling rules and applying validated effect ops."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine import difficulty, feats
from udom.engine.books import book_problem, read_book
from udom.engine.bosses import drop_unique
from udom.engine.cues import cue
from udom.engine.entities import Entity
from udom.engine.fov import has_line_of_sight
from udom.engine.items import (
    WEAPON_SLOTS,
    _alike,
    ammo_type_label,
    can_shoot_now,
    equipment_with,
    find_matching_ammo,
    format_equip_stat_changes,
    format_item_label,
    format_item_stats,
    held_weapon,
    is_ammo_item,
    is_expended_ammo,
    is_launcher,
    is_self_thrown,
    is_stackable_item,
    is_weapon_ammo,
    item_ammo_type,
    item_hands,
    item_qty,
    item_slot,
    migrate_ranged_slots,
    place_for,
    total_matching_ammo,
    weapon_to_swap_to,
)
from udom.engine.level import Level
from udom.engine.locks import (
    describe_lock,
    is_locked,
    kick,
    lock_beside,
    try_lock,
)
from udom.engine.loot import drop_loot, is_container, take_from_floor
from udom.engine.ops import apply_ops
from udom.engine.recognition import reading_aid, reading_rank, recognize, study
from udom.engine.skills import (
    SCROLL_PCT_PER_RANK,
    SKILL_POINTS_PER_LEVEL,
    STAT_POINTS_PER_LEVEL,
    ability_cost,
    cannot_learn,
    ranged_skill,
    skill_ranks,
)
from udom.gm.chat_subjects import item_taken
from udom.gods.piety import is_engine_deed
from udom.rules.api import Ctx, Rng, chebyshev
from udom.rules.client import RulesInterface, snapshot_entity
from udom.rules.gifts import gift, save_from_death
from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState


@dataclass(frozen=True)
class ActionResult:
    """Outcome of a single attempted action."""

    ok: bool
    cost: int = 100
    reason: str = ""
    transitioned: bool = False


# The reason in the result of a bump that only changed to the melee weapon.
DREW_WEAPON = "drew melee weapon"


def terrain_map(rules_def: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Build a ``terrain_id -> terrain_def`` lookup dict."""
    return {t["id"]: t for t in rules_def.get("terrain", ())}


def _item_template(rules_def: dict[str, Any], template_id: str) -> dict[str, Any] | None:
    for tpl in rules_def.get("item_templates", ()):
        if tpl["id"] == template_id:
            return tpl
    return None


def _ability_def(rules_def: dict[str, Any], ability_id: str) -> dict[str, Any] | None:
    for ab in rules_def.get("abilities", ()):
        if ab["id"] == ability_id:
            return ab
    return None


def _item_dict(item: Entity) -> dict[str, Any]:
    return {
        "id": item.id,
        "name": item.name,
        "template_id": item.template_id,
        "tags": sorted(item.tags),
        "stats": dict(item.stats),
        "state": dict(item.state),
    }


def _call_rng(state: GameState, label: str = "combat") -> Rng:
    return Rng(state.rng.stream(label).next_u64())


def _is_hostile(a: Entity, b: Entity) -> bool:
    if a.id == b.id:
        return False
    if a.faction == "peaceful" or b.faction == "peaceful":
        return False
    return (a.faction or "neutral") != (b.faction or "neutral")


def _record_chronicle(
    state: GameState,
    event_type: str,
    summary: str,
    *,
    actors: list[str] | None = None,
    weight: float = 0.3,
    tags: list[str] | None = None,
) -> None:
    append_event(
        state,
        event_type,
        summary,
        actors=actors or (),
        weight=weight,
        tags=tags or (),
    )


def _is_gold_for(op: dict[str, Any], entity_id: int) -> bool:
    return (
        op.get("op") == "mod_stat"
        and op.get("stat") == "gold"
        and op.get("target") == entity_id
        and isinstance(op.get("delta"), (int, float))
        and op["delta"] > 0
    )


def _cap_heals(
    ops: list[dict[str, Any]], actor_id: int, left: dict[str, float]
) -> list[dict[str, Any]]:
    """Limit what ``ops`` restore to an actor to what is ``left`` for each stat, and use it up."""
    out = []
    for op in ops:
        stat = op.get("stat")
        if op.get("op") == "heal" and op.get("target") == actor_id and stat in left:
            op = {**op, "amount": min(float(op["amount"]), float(int(left[stat])))}
            left[stat] -= op["amount"]
            if op["amount"] <= 0:
                continue
        out.append(op)
    return out


def handle_post_effects(
    state: GameState,
    rules: RulesInterface,
    killer_id: int | None,
    damaged_ids: list[int],
    *,
    cause: str = "Succumbed to peril",
    refund: dict[str, float] | None = None,
) -> None:
    """Resolve deaths, ``on_kill``, XP level-ups, near-death, and player permadeath.

    ``cause`` is the cause of death on the player's grave when nobody dealt the damage.
    ``refund`` limits what the kills may restore to the killer, by stat.
    """
    rdef = rules.define()
    life_stat = str(rdef.get("life_stat", "hp"))
    xp_table = list(rdef.get("xp_table", ()))

    seen: set[int] = set()
    for target_id in damaged_ids:
        if target_id in seen:
            continue
        seen.add(target_id)
        victim = state.entities.get(target_id)
        if victim is None or victim.kind != "actor":
            continue
        v_snap = snapshot_entity(victim, state.entities)
        if rules.is_dead(v_snap):
            if victim.id == state.player_id:
                if state.alive and save_from_death(state, life_stat):
                    continue
                if state.alive:
                    state.alive = False
                    cue(state, "death")
                    killer = state.entities.get(killer_id) if killer_id is not None else None
                    if killer is not None:
                        cause = f"Slain by {killer.name}"
                    state.cause_of_death = cause
                    state.add_message(f"You die... ({cause})", "important", tag="damage")
                    _record_chronicle(
                        state,
                        "death",
                        f"Fell on {state.current_level_id}: {cause}.",
                        actors=[f"e:{victim.id}"],
                        weight=1.0,
                        tags=["death"],
                    )
                continue

            # Non-player killed.
            killer = state.entities.get(killer_id) if killer_id is not None else None
            gold = 0
            if killer is not None:
                killer.state["kills"] = int(killer.state.get("kills", 0)) + 1
                k_snap = snapshot_entity(killer, state.entities)
                kill_ops = rules.on_kill(
                    Ctx(rng=_call_rng(state, "loot"), turn=state.turn, actor=k_snap, target=v_snap)
                )
                if refund is not None:
                    kill_ops = _cap_heals(kill_ops, killer.id, refund)
                if killer.id == state.player_id:
                    # The gold of a kill lands on the floor instead of in the purse.
                    danger = float(victim.stats.get("danger", 1))
                    if not difficulty.teaches(int(killer.stats.get("level", 1)), danger):
                        kill_ops = [op for op in kill_ops if op.get("op") != "grant_xp"]
                        state.add_message(f"{victim.name} was too weak to teach you anything.")
                    earned = [op for op in kill_ops if _is_gold_for(op, killer.id)]
                    kill_ops = [op for op in kill_ops if op not in earned]
                    gold = int(sum(op["delta"] for op in earned))
                    if more := gift(state, "xp_pct"):
                        kill_ops = [
                            {**op, "amount": round(op["amount"] * (1 + more / 100))}
                            if op.get("op") == "grant_xp" and op.get("target") == killer.id
                            else op
                            for op in kill_ops
                        ]
                apply_ops(state, kill_ops, rdef)
                danger = int(victim.stats.get("danger", 1))
                weight = min(0.95, 0.2 + 0.08 * danger)
                known_first = sorted(victim.tags, key=lambda t: (not is_engine_deed(t), t))
                _record_chronicle(
                    state,
                    "kill",
                    f"{killer.name} slew {victim.name}.",
                    actors=[f"e:{killer.id}", f"tpl:{victim.template_id}", f"e:{victim.id}"],
                    weight=weight,
                    tags=["combat", *known_first[:2]],
                )
                # Check level-up.
                if "player" in killer.tags and xp_table:
                    _check_level_up(state, killer, rules, xp_table)
            if killer_id == state.player_id:
                gold = feats.spoils(state, victim, gold, rdef)
            drop_loot(state, victim, rdef, gold=gold)
            if victim.state.get("boss"):
                drop_unique(state, victim, rdef)
            from udom.gm.quests import on_monster_killed

            on_monster_killed(state, victim, rdef)
            cue(state, "kill", victim)
            state.entities.remove(victim.id)
        elif victim.id == state.player_id:
            hp = float(victim.stats.get(life_stat, 0.0))
            hp_max = max(1.0, float(victim.stats.get(f"{life_stat}_max", hp)))
            if hp <= hp_max * 0.2 and not state.near_death_warned:
                state.near_death_warned = True
                cue(state, "low_health")
                _record_chronicle(
                    state,
                    "near_death",
                    f"Barely survived with {int(hp)}/{int(hp_max)} {life_stat.upper()}.",
                    actors=[f"e:{victim.id}"],
                    weight=0.75,
                    tags=["danger", "survival"],
                )
            elif hp > hp_max * 0.35:
                state.near_death_warned = False
        elif killer_id == state.player_id:
            feats.provoke(state, victim)


def settle_attack(
    state: GameState, rules: RulesInterface, actor_id: int, damaged: list[tuple[int, float, Any]]
) -> None:
    """Resolve an attack by ``actor_id``. What the hero did in return counts for the hero."""
    hero = state.player_id
    back = [t for t, _, source in damaged if actor_id != hero and source == hero]
    handle_post_effects(state, rules, actor_id, [d[0] for d in damaged if d[0] not in back])
    if back and state.alive:
        handle_post_effects(state, rules, hero, back)


def check_level_up(
    state: GameState,
    actor: Entity,
    rules: RulesInterface,
    xp_table: list[int] | None = None,
) -> int:
    """Advance ``actor`` through any reached XP thresholds, granting player stat/skill points."""
    rdef = rules.define()
    table = list(xp_table if xp_table is not None else rdef.get("xp_table", ()))
    gained = 0
    for _ in range(10):
        lvl = int(actor.stats.get("level", 1))
        if lvl >= len(table):
            break
        if float(actor.stats.get("xp", 0)) >= table[lvl]:
            snap = snapshot_entity(actor, state.entities)
            ops_out = rules.level_up(
                Ctx(rng=_call_rng(state, "combat"), turn=state.turn, actor=snap)
            )
            apply_ops(state, ops_out, rdef)
            gained += 1
            if "player" in actor.tags:
                actor.state["pending_stat_pts"] = (
                    int(actor.state.get("pending_stat_pts", 0) or 0) + STAT_POINTS_PER_LEVEL
                )
                actor.state["pending_skill_pts"] = (
                    int(actor.state.get("pending_skill_pts", 0) or 0) + SKILL_POINTS_PER_LEVEL
                )
        else:
            break
    if gained and "player" in actor.tags:
        cue(state, "level_up")
        for _ in range(gained):
            feats.new_level(state, rdef)
        reached = int(actor.stats.get("level", 1))
        if reached >= len(table):
            _win(state, actor, reached)
        elif words := difficulty.doom_words(reached):
            state.add_message(words, "important")
    return gained


def _win(state: GameState, hero: Entity, level: int) -> None:
    """End the run as a victory. It stops everything that a death stops."""
    if state.won or not state.alive:
        return
    state.won = True
    state.alive = False
    state.cause_of_death = f"Nothing. Reached level {level} and won."
    state.add_message(f"You have reached level {level}. You have won!", "important")
    _record_chronicle(
        state,
        "victory",
        f"Reached level {level} and outgrew the laws of the world.",
        actors=[f"e:{hero.id}"],
        weight=1.0,
        tags=["growth", "victory"],
    )


_check_level_up = check_level_up


def move_or_bump(
    state: GameState,
    actor_id: int,
    dx: int,
    dy: int,
    rules: RulesInterface,
    *,
    edge_transition: Callable[[GameState, Entity, int, int, dict[str, Any]], bool] | None = None,
) -> ActionResult:
    """Move ``actor_id`` by ``(dx, dy)``, open closed doors, or melee-attack hostile actors.

    A hero with a ranged weapon in hand first changes to the melee set, if there is one.
    """
    actor = state.entities.get(actor_id)
    if actor is None or actor.pos is None:
        return ActionResult(False, 0, "actor not on a level")
    level: Level = state.levels[actor.pos[0]]
    rdef = rules.define()
    tdefs = terrain_map(rdef)
    nx, ny = actor.pos[1] + dx, actor.pos[2] + dy

    if not level.in_bounds(nx, ny):
        if actor.id == state.player_id and edge_transition is not None:
            if edge_transition(state, actor, dx, dy, rdef):
                return ActionResult(True, 100, transitioned=True)
        return ActionResult(False, 0, "blocked by edge")

    target = state.entities.actor_at(level.id, nx, ny)
    if target is not None and target.id != actor.id:
        if _is_hostile(actor, target):
            if actor.id == state.player_id and "ranged" in actor.equipment:
                # Drawing the melee weapon takes the turn, as it does with the swap key.
                if weapon_to_swap_to(actor, state.entities, rdef, "main_hand") is not None:
                    res = swap_weapon(state, actor.id, rdef, rules=rules, to_slot="main_hand")
                    if res.ok:
                        return ActionResult(True, res.cost, DREW_WEAPON)
            a_snap = snapshot_entity(actor, state.entities)
            t_snap = snapshot_entity(target, state.entities)
            weapon_id = actor.equipment.get("main_hand")
            weapon = state.entities.get(weapon_id) if weapon_id is not None else None
            out = rules.melee(
                Ctx(
                    rng=_call_rng(state, "combat"),
                    turn=state.turn,
                    actor=a_snap,
                    target=t_snap,
                    weapon=_item_dict(weapon) if weapon is not None else None,
                )
            )
            if actor.id == state.player_id:
                out = feats.strike(state, out, target, "melee", rdef)
            elif target.id == state.player_id:
                out = feats.suffer(state, out, actor, rdef)
            res = apply_ops(state, out, rdef)
            if not res.damaged:
                cue(state, "miss", target)
            settle_attack(state, rules, actor.id, res.damaged)
            return ActionResult(True, 100)
        if actor.id == state.player_id and "merchant" in target.tags:
            return ActionResult(False, 0, "merchant")
        if actor.id == state.player_id and target.faction == "peaceful":
            from udom.gm.quests import deliver

            if deliver(state, target.id, rules) is not None:
                return ActionResult(True, 100)
            state.add_message(f"{target.name} nods quietly as you pass.")
            return ActionResult(False, 0, "peaceful npc")
        return ActionResult(False, 0, "occupied")

    tid = level.tile_at(nx, ny)
    if tid == "door_closed":
        level.set_tile(nx, ny, "door_open")
        cue(state, "door", actor)
        if actor.id == state.player_id:
            state.add_message("You open the door.")
        return ActionResult(True, 100)

    if actor.id == state.player_id and is_locked(state, level, (nx, ny)):
        try_lock(state, level, (nx, ny), _call_rng(state, "locks"))
        if not is_locked(state, level, (nx, ny)):
            feats.lock_opened(state, level, rdef)
        return ActionResult(True, 100)

    if not level.is_passable(nx, ny, tdefs):
        if actor.id == state.player_id:
            from udom.engine.needs import drink, water_tiles

            if tid in water_tiles(rdef):
                return ActionResult(True, 100) if drink(state, rules) else ActionResult(False, 0)
            state.add_message("The way is blocked.")
        return ActionResult(False, 0, "impassable")

    actor.pos = (level.id, nx, ny)
    move_cost = int(tdefs.get(tid, {}).get("move_cost", 100)) or 100

    # Trigger terrain hazards.
    a_snap = snapshot_entity(actor, state.entities)
    terr_ops = rules.terrain_enter(
        Ctx(
            rng=_call_rng(state, "combat"),
            turn=state.turn,
            actor=a_snap,
            terrain_id=tid,
        )
    )
    if terr_ops:
        res = apply_ops(state, terr_ops, rdef)
        handle_post_effects(state, rules, None, [d[0] for d in res.damaged])

    if actor.id == state.player_id:
        from udom.engine.needs import notice_water

        take_from_floor(state, rdef)
        notice_water(state, rdef)
        items_here = state.entities.at(level.id, nx, ny, kind="item")
        if items_here:
            names = ", ".join(it.name for it in items_here[:3])
            state.add_message(f"You see here: {names}.")
        elif tid == "stairs_down":
            state.add_message("Stairs lead down here (j).")
        elif tid == "stairs_up":
            state.add_message("Stairs lead up here (j).")
        elif tid == "dungeon_entrance":
            state.add_message("A dark entrance descends below (j).")
        elif tid == "town_gate":
            state.add_message("A gate leads into a settlement (j).")
        elif tid == "altar":
            from udom.gods.pantheon import altar_god_for_pos, is_altar_shattered
            from udom.gods.religion import piety_tier

            if is_altar_shattered(state.altar_overrides, level.id, nx, ny):
                state.add_message(
                    "A shattered altar lies in ruins here. Press j to re-consecrate."
                )
            else:
                god = altar_god_for_pos(
                    state.pantheon, level.id, nx, ny, overrides=state.altar_overrides
                )
                if god is not None:
                    gid = str(god.get("id", ""))
                    fav = int(state.piety.get(gid, 0))
                    tier = piety_tier(fav).label
                    state.add_message(
                        f"An altar of {god.get('name', gid)} ({tier}, favor {fav:+d}) stands here."
                        " Press j to commune."
                    )
                else:
                    state.add_message("An ancient silent altar stands here. Press j to commune.")

        feats.step(state, max(50, move_cost))

    return ActionResult(True, max(50, move_cost))


def wait(state: GameState, actor_id: int, rules: RulesInterface) -> ActionResult:
    """Pass one turn resting in place."""
    if state.entities.get(actor_id) is None:
        return ActionResult(False, 0, "actor missing")
    return ActionResult(True, 100)


def _merge_or_append(
    state: GameState,
    actor: Entity,
    target: Entity,
    rules_def: dict[str, Any] | None = None,
) -> tuple[Entity, int]:
    """Add ``target`` to ``actor.inventory``, merging into an identical stackable item if found."""
    taken = item_qty(target)
    if is_stackable_item(target, rules_def):
        for iid in actor.inventory:
            existing = state.entities.get(iid)
            if existing is not None and _alike(existing, target):
                existing.qty = item_qty(existing) + taken
                state.entities.remove(target.id)
                return existing, taken
    target.pos = None
    actor.inventory.append(target.id)
    return target, taken


def _drop_one_at(
    state: GameState,
    source: Entity,
    pos: tuple[str, int, int],
    *,
    rules_def: dict[str, Any] | None = None,
) -> Entity:
    """Spawn or merge a single copy of ``source`` at ``pos``."""
    for existing in state.entities.at(*pos, kind="item"):
        if is_stackable_item(existing, rules_def) and _alike(existing, source):
            existing.qty = item_qty(existing) + 1
            return existing
    return state.entities.create(
        "item",
        source.name,
        source.glyph,
        source.color,
        pos=pos,
        template_id=source.template_id,
        tags=set(source.tags),
        stats=dict(source.stats),
        state=dict(source.state),
        qty=1,
    )


def _merge_floor_item(
    state: GameState,
    item: Entity,
    pos: tuple[str, int, int],
    rules_def: dict[str, Any] | None = None,
) -> Entity:
    """Place ``item`` on ``pos``, merging with an identical stackable floor item if present."""
    if is_stackable_item(item, rules_def):
        for existing in state.entities.at(*pos, kind="item"):
            if existing.id != item.id and _alike(existing, item):
                existing.qty = item_qty(existing) + item_qty(item)
                state.entities.remove(item.id)
                return existing
    item.pos = pos
    return item


def pickup(
    state: GameState,
    actor_id: int,
    item_id: int | None = None,
    *,
    rules_def: dict[str, Any] | None = None,
) -> ActionResult:
    """Pick up one item (or ammo stack) at the actor's position."""
    actor = state.entities.get(actor_id)
    if actor is None or actor.pos is None:
        return ActionResult(False, 0, "actor not on map")
    level_id, x, y = actor.pos
    ground = [e for e in state.entities.at(level_id, x, y, kind="item") if not is_container(e)]
    if not ground:
        if actor.id == state.player_id:
            state.add_message("There is nothing here to pick up.")
        return ActionResult(False, 0, "no items")
    target = ground[0] if item_id is None else state.entities.get(item_id)
    if target is None or target.pos != actor.pos or target.kind != "item":
        return ActionResult(False, 0, "item not here")
    stored, taken = _merge_or_append(state, actor, target, rules_def)
    if actor.id == state.player_id:
        if taken > 1:
            state.add_message(f"You pick up {taken} {stored.name} (total {item_qty(stored)}).")
        else:
            state.add_message(f"You pick up the {format_item_label(stored)}.")
        study(state, stored, rules_def or {})
        feats.appraise(state, stored, rules_def or {})
        cue(state, "pickup", stored)
        item_taken(state, stored.name)
    return ActionResult(True, 100)


def drop(
    state: GameState,
    actor_id: int,
    item_id: int,
    *,
    rules: RulesInterface | None = None,
) -> ActionResult:
    """Drop an item from inventory onto the actor's tile."""
    actor = state.entities.get(actor_id)
    if actor is None or actor.pos is None or item_id not in actor.inventory:
        return ActionResult(False, 0, "item not in inventory")
    item = state.entities.get(item_id)
    if item is None:
        return ActionResult(False, 0, "item missing")
    rdef = rules.define() if rules is not None else None
    was_equipped = any(iid == item_id for iid in actor.equipment.values())
    before = (
        snapshot_entity(actor, state.entities)
        if was_equipped and actor.id == state.player_id
        else None
    )
    for slot in [s for s, iid in actor.equipment.items() if iid == item_id]:
        del actor.equipment[slot]
    actor.inventory.remove(item_id)
    qty = item_qty(item)
    dropped = _merge_floor_item(state, item, actor.pos, rdef)
    if actor.id == state.player_id:
        label = f"{qty} {dropped.name}" if qty > 1 else f"the {format_item_label(dropped)}"
        msg = f"You drop {label}"
        if before is not None:
            after = snapshot_entity(actor, state.entities)
            msg += f" | {format_equip_stat_changes(before, after, rules=rules)}"
        state.add_message(f"{msg}.")
    return ActionResult(True, 100)


def equip(
    state: GameState,
    actor_id: int,
    item_id: int,
    rules_def: dict[str, Any],
    *,
    rules: RulesInterface | None = None,
) -> ActionResult:
    """Equip an inventory item into its template slot."""
    actor = state.entities.get(actor_id)
    if actor is None or item_id not in actor.inventory:
        return ActionResult(False, 0, "item not in inventory")
    item = state.entities.get(item_id)
    if item is None:
        return ActionResult(False, 0, "item missing")
    migrate_ranged_slots(actor, state.entities, rules_def)
    slot = place_for(item, actor.equipment, rules_def)
    if not slot:
        if actor.id == state.player_id:
            why = "Its weapon takes it from your pack." if is_weapon_ammo(item, rules_def) else ""
            state.add_message(f"You cannot equip the {item.name}. {why}".strip())
        return ActionResult(False, 0, "not equippable")
    if actor.id == state.player_id:
        recognize(state, item)
    before = snapshot_entity(actor, state.entities) if actor.id == state.player_id else None
    away = _wear(state, actor, equipment_with(actor, item, state.entities, rules_def))
    if actor.id == state.player_id:
        stats_txt = format_item_stats(item, rules_def=rules_def)
        detail = f" ({slot}: {stats_txt})" if stats_txt else f" ({slot})"
        after = snapshot_entity(actor, state.entities)
        delta_txt = format_equip_stat_changes(before, after, rules=rules)
        aside = f" and put away the {' and the '.join(e.name for e in away)}" if away else ""
        state.add_message(f"You equip the {item.name}{detail}{aside} | {delta_txt}.")
        cue(state, "equip")
    return ActionResult(True, 100)


def _wear(state: GameState, actor: Entity, worn: dict[str, int]) -> list[Entity]:
    """Change the equipment to ``worn`` and return what left the hands.

    What was in hand is remembered with its shield, so that ``swap_weapon`` can bring it back.
    """
    held = {s: i for s, i in actor.equipment.items() if s in (*WEAPON_SLOTS, "off_hand")}
    for slot in WEAPON_SLOTS:
        if slot in held:
            sets = actor.state.setdefault("weapon_sets", {})
            sets[slot] = {s: held[s] for s in (slot, "off_hand") if s in held}
    actor.equipment.clear()
    actor.equipment.update(worn)
    gone = [i for i in held.values() if i not in worn.values()]
    return [e for i in gone if (e := state.entities.get(i)) is not None]


def swap_weapon(
    state: GameState,
    actor_id: int,
    rules_def: dict[str, Any],
    *,
    rules: RulesInterface,
    to_slot: str | None = None,
) -> ActionResult:
    """Change between the last melee and the last ranged weapon, with the shield used then."""
    actor = state.entities.get(actor_id)
    if actor is None:
        return ActionResult(False, 0, "actor missing")
    migrate_ranged_slots(actor, state.entities, rules_def)
    weapon = weapon_to_swap_to(actor, state.entities, rules_def, to_slot)
    if weapon is None:
        if actor.id == state.player_id:
            held = held_weapon(actor, state.entities)
            kind = "melee" if "ranged" in actor.equipment else "ranged" if held else "other"
            ready = state.entities.get(actor.equipment.get("missile", -1))
            if kind != "melee" and ready is not None:
                state.add_message(f"Your {ready.name} is ready. Press t to throw it.")
            else:
                state.add_message(f"You have no {kind} weapon to change to.")
        return ActionResult(False, 0, "no other weapon")
    slot = str(item_slot(weapon, rules_def))
    kept = actor.state.get("weapon_sets", {}).get(slot, {})
    shield = state.entities.get(kept.get("off_hand", -1))
    res = equip(state, actor_id, weapon.id, rules_def, rules=rules)
    if (
        shield is not None
        and kept.get(slot) == weapon.id
        and shield.id in actor.inventory
        and "off_hand" not in actor.equipment
        and item_slot(shield, rules_def) == "off_hand"
        and item_hands(weapon, rules_def) == 1
    ):
        actor.equipment["off_hand"] = shield.id
        if actor.id == state.player_id:
            state.add_message(f"You take up the {shield.name} again.")
    return res


def unequip(
    state: GameState,
    actor_id: int,
    slot: str,
    *,
    rules: RulesInterface | None = None,
) -> ActionResult:
    """Remove whatever is equipped in ``slot`` (it remains in inventory)."""
    actor = state.entities.get(actor_id)
    if actor is None or slot not in actor.equipment:
        return ActionResult(False, 0, "slot empty")
    before = snapshot_entity(actor, state.entities) if actor.id == state.player_id else None
    item = state.entities.get(actor.equipment.pop(slot))
    # What is taken off on purpose is no longer kept for a quick change, so it can be sold.
    actor.state.get("weapon_sets", {}).pop(slot, None)
    if actor.id == state.player_id and item is not None:
        after = snapshot_entity(actor, state.entities)
        delta_txt = format_equip_stat_changes(before, after, rules=rules)
        state.add_message(f"You unequip the {format_item_label(item)} | {delta_txt}.")
    return ActionResult(True, 100)


def _reading(state: GameState) -> int:
    hero = state.player()
    return skill_ranks(hero.state, equipment=hero.equipment, store=state.entities)["reading"]


def _cannot_read(state: GameState, item: Entity, rules_def: dict[str, Any]) -> str:
    """Return why the hero can't read an item, or an empty string if nothing prevents it."""
    needed, rank = reading_rank(item, rules_def), _reading(state)
    if rank >= needed:
        return ""
    aid = reading_aid(state, needed, rules_def)
    if not rank:
        why = cannot_learn(state.player(), "reading") or "You never learned to read."
        if aid:
            why = f"You can't read. {aid}"
        return f"{why} You keep the {item.name}."
    why = f"The {item.name} is too hard for you: it takes Reading {needed}, yours is {rank}."
    return f"{why} {aid}".rstrip()


def _read_well(state: GameState, stats: dict[str, float]) -> dict[str, float]:
    """Return a scroll's stats as a hero with this skill in reading brings them out."""
    better = 1 + SCROLL_PCT_PER_RANK * max(0, _reading(state) - 1) / 100
    return {k: v if k == "value" else float(round(v * better)) for k, v in stats.items()}


def _sound_of_use(item: Entity, rules_def: dict[str, Any]) -> str:
    from udom.engine.needs import drink_value, food_value

    if reading_rank(item, rules_def):
        return "read"
    if food_value(item):
        return "eat"
    if drink_value(item) or item.tags & {"drink", "potion"}:
        return "drink"
    return "spell" if "aoe_dmg" in item.stats else "equip"


def use_item(
    state: GameState,
    actor_id: int,
    item_id: int,
    rules: RulesInterface,
    target_id: int | None = None,
) -> ActionResult:
    """Use a consumable item from ``actor_id``'s inventory."""
    actor = state.entities.get(actor_id)
    if actor is None or item_id not in actor.inventory:
        return ActionResult(False, 0, "item not in inventory")
    item = state.entities.get(item_id)
    if item is None:
        return ActionResult(False, 0, "item missing")
    if "consumable" not in item.tags:
        if actor.id == state.player_id:
            state.add_message(f"You cannot use the {item.name} that way.")
        return ActionResult(False, 0, "not consumable")
    if actor.id == state.player_id and "drink" in item.tags:
        from udom.engine.needs import FULL, levels

        if levels(actor)["water"] > FULL - 1:
            state.add_message(f"You aren't thirsty. You keep the {item.name}.")
            return ActionResult(False, 0, "not thirsty")
    rdef = rules.define()
    ware = _item_dict(item)
    if actor.id == state.player_id:
        if why := _cannot_read(state, item, rdef):
            state.add_message(why)
            return ActionResult(False, 0, "cannot read")
        look = item.name
        if recognize(state, item):
            state.add_message(
                f"The {look} is {format_item_label(item, rules_def=rdef)}.", "important"
            )
        if "book" in item.tags:
            if why := book_problem(state, item, rdef):
                state.add_message(why)
                return ActionResult(False, 0, "nothing to learn")
            read_book(state, item, rdef)
            cue(state, "read", item)
            feats.after_reading(state, rdef)
            if not feats.keeps(state, item, text=True):
                actor.inventory.remove(item.id)
                state.entities.remove(item.id)
            return ActionResult(True, 100)
        ware = _item_dict(item)
        if reading_rank(item, rdef):
            ware["stats"] = _read_well(state, ware["stats"])
        sound = _sound_of_use(item, rdef)
        cue(state, sound, item if sound == "read" else None)
    a_snap = snapshot_entity(actor, state.entities)
    targets = ()
    if target_id is not None:
        t = state.entities.get(target_id)
        if t is not None:
            targets = (snapshot_entity(t, state.entities),)
    elif "aoe_dmg" in item.stats and actor.pos is not None:
        level: Level = state.levels[actor.pos[0]]
        nearby = [
            e
            for e in state.entities.actors_on(level.id)
            if e.id != actor.id
            and e.pos is not None
            and _is_hostile(actor, e)
            and chebyshev((actor.pos[1], actor.pos[2]), (e.pos[1], e.pos[2])) <= 5
        ]
        targets = tuple(snapshot_entity(e, state.entities) for e in nearby)
    out = rules.use_item(
        Ctx(
            rng=_call_rng(state, "combat"),
            turn=state.turn,
            actor=a_snap,
            targets=targets,
            item=ware,
        )
    )
    kept = False
    if actor.id == state.player_id:
        out = feats.heal(out, state, rdef)
    res = apply_ops(state, out, rdef)
    if actor.id == state.player_id:
        from udom.engine.needs import consume

        consume(state, item)
        text = bool(reading_rank(item, rdef))
        if text:
            feats.after_reading(state, rdef)
        kept = feats.keeps(state, item, text=text)
    if not kept:
        actor.inventory.remove(item.id)
        state.entities.remove(item.id)
    handle_post_effects(state, rules, actor.id, [d[0] for d in res.damaged])
    return ActionResult(True, 100)


def kick_lock(
    state: GameState, rules_def: dict[str, Any], tile: tuple[int, int] | None = None
) -> ActionResult:
    """Kick the locked door or chest next to the hero, even with lockpicks in the pack."""
    tile = tile or lock_beside(state)
    if tile is None:
        state.add_message("There is nothing locked next to you to kick.")
        return ActionResult(False, 0, "nothing locked")
    level = state.current_level()
    kick(state, level, tile, _call_rng(state, "locks"))
    if not is_locked(state, level, tile):
        feats.lock_opened(state, level, rules_def)
    return ActionResult(True, 100)


def _ammo_survival_pct(ammo: Entity, rdef: dict[str, Any]) -> int:
    if is_expended_ammo(ammo, rdef):
        return 0
    atype = item_ammo_type(ammo, rdef)
    if atype == "light_ammo" or is_self_thrown(ammo, rdef):
        return 65
    return 45


def _consume_one_ammo(
    state: GameState,
    actor: Entity,
    ammo: Entity,
    level_id: str,
    tx: int,
    ty: int,
    rdef: dict[str, Any],
    *,
    hit_actor: bool,
) -> None:
    if is_expended_ammo(ammo, rdef):
        survives = False
    elif not hit_actor:
        survives = True
    else:
        pct = _ammo_survival_pct(ammo, rdef) + 4 * skill_ranks(
            actor.state, equipment=actor.equipment, store=state.entities
        )["scavenging"]
        survives = _call_rng(state, "combat").roll(1, 100) <= pct

    if item_qty(ammo) > 1:
        ammo.qty = item_qty(ammo) - 1
        if survives:
            _drop_one_at(state, ammo, (level_id, tx, ty), rules_def=rdef)
        return

    for slot in [s for s, iid in actor.equipment.items() if iid == ammo.id]:
        del actor.equipment[slot]
    if ammo.id in actor.inventory:
        actor.inventory.remove(ammo.id)
    if survives:
        _merge_floor_item(state, ammo, (level_id, tx, ty), rdef)
    else:
        state.entities.remove(ammo.id)


def ranged_in_hand(state: GameState, rules_def: dict[str, Any]) -> Entity | None:
    """Return the equipped weapon that can be fired or thrown now, if there is one."""
    hero = state.player()
    migrate_ranged_slots(hero, state.entities, rules_def)
    for slot in ("ranged", "missile"):
        arm = state.entities.get(hero.equipment.get(slot, -1))
        if arm is not None and can_shoot_now(arm, hero, rules_def):
            if not is_launcher(arm, rules_def) or total_matching_ammo(
                hero, arm, state.entities, rules_def
            ):
                return arm
    return None


def shot_problem(
    state: GameState, target_pos: tuple[int, int], reach: int, rules_def: dict[str, Any]
) -> str:
    """Return why the player can't shoot at ``target_pos``, or an empty string."""
    player = state.player()
    if player.pos is None or target_pos == (player.pos[1], player.pos[2]):
        return "no target"
    here = (player.pos[1], player.pos[2])
    if chebyshev(here, target_pos) > reach:
        return "out of range"
    if not has_line_of_sight(state.current_level(), here, target_pos, terrain_map(rules_def)):
        return "no clear shot"
    return ""


def explain_problem(
    state: GameState, name: str, target_pos: tuple[int, int], reach: int, rules_def: dict[str, Any]
) -> str:
    """Return a sentence for the log on why ``name`` can't hit ``target_pos``, or nothing."""
    problem = shot_problem(state, target_pos, reach, rules_def)
    player, level = state.player(), state.current_level()
    if not problem or player.pos is None:
        return ""
    if problem == "no target":
        return f"Aim {name} at something other than yourself."
    foe = state.entities.actor_at(level.id, *target_pos)
    who = foe.name if foe is not None and target_pos in level.visible else "that spot"
    if problem == "no clear shot":
        return f"No clear line of sight to {who}."
    away = chebyshev((player.pos[1], player.pos[2]), target_pos)
    return f"Out of range: {who} is {away} steps away, {name} reaches {reach}."


def enemies_to_shoot(
    state: GameState, reach: int, rules_def: dict[str, Any]
) -> list[tuple[int, int]]:
    """Return where the visible enemies stand: those that can be hit first, then the closest."""
    level, player = state.current_level(), state.player()
    if player.pos is None:
        return []
    px, py = player.pos[1], player.pos[2]
    found = []
    for foe in state.entities.actors_on(level.id):
        if foe.pos is None or not _is_hostile(player, foe):
            continue
        pos = (foe.pos[1], foe.pos[2])
        if pos in level.visible:
            blocked = bool(shot_problem(state, pos, reach, rules_def))
            straight = (pos[0] - px) ** 2 + (pos[1] - py) ** 2
            found.append((blocked, chebyshev((px, py), pos), straight, pos))
    return [entry[-1] for entry in sorted(found)]


def throw_or_shoot(
    state: GameState,
    actor_id: int,
    item_id: int,
    target_pos: tuple[int, int],
    rules: RulesInterface,
) -> ActionResult:
    """Fire the weapon in hand, or throw an item, toward ``target_pos``."""
    actor = state.entities.get(actor_id)
    if actor is None or actor.pos is None or item_id not in actor.inventory:
        return ActionResult(False, 0, "item not in inventory")
    item = state.entities.get(item_id)
    if item is None:
        return ActionResult(False, 0, "item missing")
    rdef = rules.define()
    migrate_ranged_slots(actor, state.entities, rdef)
    tdefs = terrain_map(rdef)
    level: Level = state.levels[actor.pos[0]]
    tx, ty = target_pos
    if not level.in_bounds(tx, ty):
        return ActionResult(False, 0, "target out of bounds")

    launcher: Entity | None = None
    ammo: Entity | None = None
    if is_weapon_ammo(item, rdef):
        held = state.entities.get(actor.equipment.get("ranged", -1))
        if held is None or item_ammo_type(held, rdef) != item_ammo_type(item, rdef):
            if actor.id == state.player_id:
                state.add_message(f"The {item.name} needs a matching weapon in your hands.")
            return ActionResult(False, 0, "ammo needs weapon")
        launcher, ammo = held, item
    elif is_launcher(item, rdef):
        if actor.equipment.get("ranged") != item.id:
            if actor.id == state.player_id:
                state.add_message(f"You need the {item.name} in your hands to fire it.")
            return ActionResult(False, 0, "not in hand")
        launcher = item
        ammo = find_matching_ammo(actor, launcher, state.entities, rdef)
        if ammo is None:
            if actor.id == state.player_id:
                lbl = ammo_type_label(item_ammo_type(launcher, rdef), rdef) or "ammo"
                state.add_message(f"Out of {lbl} for your {launcher.name}.")
            return ActionResult(False, 0, "no ammo")
    elif is_ammo_item(item, rdef):
        ammo = item

    range_src = launcher or item
    max_range = int(range_src.stats.get("range", 6))
    if chebyshev((actor.pos[1], actor.pos[2]), (tx, ty)) > max_range:
        if actor.id == state.player_id:
            state.add_message(explain_problem(state, range_src.name, (tx, ty), max_range, rdef))
        return ActionResult(False, 0, "out of range")
    if not has_line_of_sight(level, (actor.pos[1], actor.pos[2]), (tx, ty), tdefs):
        if actor.id == state.player_id:
            state.add_message(explain_problem(state, range_src.name, (tx, ty), max_range, rdef))
        return ActionResult(False, 0, "no los")

    target = state.entities.actor_at(level.id, tx, ty)
    hit_actor = target is not None and target.id != actor.id
    cue(state, "shot", actor)
    if hit_actor and target is not None:
        out = rules.ranged(
            Ctx(
                rng=_call_rng(state, "combat"),
                turn=state.turn,
                actor=snapshot_entity(actor, state.entities),
                target=snapshot_entity(target, state.entities),
                weapon=_item_dict(launcher) if launcher is not None else None,
                item=_item_dict(ammo if ammo is not None else item),
            )
        )
        if actor.id == state.player_id:
            source = launcher or ammo or item
            out = feats.strike(state, out, target, ranged_skill(source.tags), rdef)
        res = apply_ops(state, out, rdef)
        if not res.damaged:
            cue(state, "miss", target)
        handle_post_effects(state, rules, actor.id, [d[0] for d in res.damaged])
    elif actor.id == state.player_id:
        subj = ammo if ammo is not None else item
        verb = "lands on" if not is_expended_ammo(subj, rdef) else "strikes"
        state.add_message(f"Your {subj.name} {verb} the ground.")

    if ammo is not None:
        _consume_one_ammo(state, actor, ammo, level.id, tx, ty, rdef, hit_actor=hit_actor)
    elif item.stats.get("range", 0) and not is_launcher(item, rdef):
        for slot in [s for s, iid in actor.equipment.items() if iid == item_id]:
            del actor.equipment[slot]
        actor.inventory.remove(item_id)
        _merge_floor_item(state, item, (level.id, tx, ty), rdef)
    return ActionResult(True, 100)


def use_ability(
    state: GameState,
    actor_id: int,
    ability_id: str,
    target_pos: tuple[int, int] | None,
    rules: RulesInterface,
) -> ActionResult:
    """Invoke a class ability with range, LOS, and resource checks."""
    actor = state.entities.get(actor_id)
    if actor is None or actor.pos is None:
        return ActionResult(False, 0, "actor missing")
    rdef = rules.define()
    tdefs = terrain_map(rdef)
    adef = _ability_def(rdef, ability_id)
    if adef is None:
        return ActionResult(False, 0, "unknown ability")
    targeting = str(adef.get("targeting", "self"))
    max_range = int(adef.get("range", 0))
    radius = int(adef.get("radius", 0))
    level: Level = state.levels[actor.pos[0]]
    origin = (actor.pos[1], actor.pos[2])

    cost = adef.get("cost", {})
    cost_stat = str(cost.get("stat", "pp"))
    cost_amt = ability_cost(adef, actor.state, equipment=actor.equipment, store=state.entities)
    if float(actor.stats.get(cost_stat, 0.0)) < cost_amt:
        if actor.id == state.player_id:
            state.add_message(f"Not enough {cost_stat.upper()} for {adef['name']}.")
        return ActionResult(False, 0, "insufficient resource")

    targets: list[Entity] = []
    if targeting == "self":
        targets = [actor]
    else:
        if target_pos is None:
            return ActionResult(False, 0, "target required")
        tx, ty = target_pos
        if not level.in_bounds(tx, ty):
            return ActionResult(False, 0, "target out of bounds")
        if chebyshev(origin, (tx, ty)) > max_range:
            if actor.id == state.player_id:
                state.add_message(explain_problem(state, adef["name"], (tx, ty), max_range, rdef))
            return ActionResult(False, 0, "out of range")
        if targeting != "self" and not has_line_of_sight(level, origin, (tx, ty), tdefs):
            if actor.id == state.player_id:
                state.add_message(explain_problem(state, adef["name"], (tx, ty), max_range, rdef))
            return ActionResult(False, 0, "no los")
        if targeting == "ball":
            for ent in state.entities.actors_on(level.id):
                if ent.id != actor.id and ent.pos is not None:
                    if chebyshev((tx, ty), (ent.pos[1], ent.pos[2])) <= radius:
                        targets.append(ent)
        else:
            foe = state.entities.actor_at(level.id, tx, ty)
            if foe is not None and foe.id != actor.id:
                targets.append(foe)
        if not targets:
            if actor.id == state.player_id:
                state.add_message("No valid target there.")
            return ActionResult(False, 0, "no target")

    ctx = Ctx(
        rng=_call_rng(state, "combat"),
        turn=state.turn,
        actor=snapshot_entity(actor, state.entities),
        target=snapshot_entity(targets[0], state.entities) if targets else None,
        targets=tuple(snapshot_entity(t, state.entities) for t in targets),
        ability_id=ability_id,
    )
    # World laws give energy back, but never more than half of what the ability cost.
    refund = {cost_stat: cost_amt / 2}
    cue(state, "spell", actor)
    out = _cap_heals(rules.ability(ctx), actor.id, refund)
    if actor.id == state.player_id:
        out = feats.cast(state, out, (cost_stat, cost_amt), rdef)
    res = apply_ops(state, out, rdef)
    handle_post_effects(state, rules, actor.id, [d[0] for d in res.damaged], refund=refund)
    return ActionResult(True, 100)


def _record_entry(state: GameState, actor: Entity) -> None:
    level = state.current_level()
    _record_chronicle(
        state,
        "enter",
        f"Entered {level.name}.",
        actors=[f"e:{actor.id}"],
        weight=0.5,
        tags=["discovery", level.kind],
    )


def _way(here: Level, there: Level, stairs: str) -> str:
    """Return the cue for a way. A town lies on the surface, so a gate leads there, not stairs."""
    return "gate" if {here.kind, there.kind} == {"town", "overworld_chunk"} else stairs


def descend_or_enter(
    state: GameState,
    actor_id: int,
    rules: RulesInterface,
    *,
    level_provider: Callable[
        [GameState, Level, dict[str, Any], dict[str, Any]], tuple[str, int, int] | None
    ]
    | None = None,
) -> ActionResult:
    """Descend stairs or enter a location marker beneath ``actor_id``."""
    from udom.gm.quests import announce

    actor = state.entities.get(actor_id)
    if actor is None or actor.pos is None:
        return ActionResult(False, 0, "actor missing")
    level: Level = state.levels[actor.pos[0]]
    x, y = actor.pos[1], actor.pos[2]
    tid = level.tile_at(x, y)
    ex = level.exit_at(x, y)
    if tid not in ("stairs_down", "dungeon_entrance", "town_gate") and (
        ex is None or ex.get("kind") not in ("down", "enter")
    ):
        state.add_message("There is no way down here.")
        return ActionResult(False, 0, "no exit")

    rdef = rules.define()
    if ex is not None and ex.get("to_level") in state.levels:
        dest_lvl = ex["to_level"]
        dx, dy = ex["to_pos"]
        actor.pos = (dest_lvl, int(dx), int(dy))
        state.current_level_id = dest_lvl
        state.add_message(f"You enter {state.levels[dest_lvl].name}.")
        if ex.pop("unseen", False):
            _record_entry(state, actor)
        cue(state, _way(level, state.levels[dest_lvl], "stairs_down"))
        announce(state)
        return ActionResult(True, 100, transitioned=True)

    if level_provider is not None:
        dest = level_provider(state, level, ex or {"pos": [x, y], "kind": tid}, rdef)
        if dest is not None:
            dest_lvl, dx, dy = dest
            actor.pos = (dest_lvl, dx, dy)
            state.current_level_id = dest_lvl
            state.add_message(f"You enter {state.levels[dest_lvl].name}.")
            _record_entry(state, actor)
            cue(state, _way(level, state.levels[dest_lvl], "stairs_down"))
            announce(state)
            return ActionResult(True, 100, transitioned=True)

    state.add_message("The passage is sealed.")
    return ActionResult(False, 0, "sealed")


def ascend_or_leave(
    state: GameState,
    actor_id: int,
    rules: RulesInterface,
) -> ActionResult:
    """Ascend stairs or leave a location back to its linked exit."""
    from udom.gm.quests import announce

    actor = state.entities.get(actor_id)
    if actor is None or actor.pos is None:
        return ActionResult(False, 0, "actor missing")
    level: Level = state.levels[actor.pos[0]]
    x, y = actor.pos[1], actor.pos[2]
    ex = level.exit_at(x, y)
    if (
        ex is None
        and level.kind == "town"
        and (x == 0 or y == 0 or x == level.width - 1 or y == level.height - 1)
    ):
        ex = next((e for e in level.exits if e.get("kind") == "leave"), None)
    if ex is None or ex.get("kind") not in ("up", "leave"):
        state.add_message("There is no way up here.")
        return ActionResult(False, 0, "no exit")
    dest_lvl = ex.get("to_level")
    if dest_lvl not in state.levels:
        state.add_message("The way back is gone.")
        return ActionResult(False, 0, "missing destination")
    dx, dy = ex["to_pos"]
    actor.pos = (dest_lvl, int(dx), int(dy))
    state.current_level_id = dest_lvl
    state.add_message(f"You return to {state.levels[dest_lvl].name}.")
    cue(state, _way(level, state.levels[dest_lvl], "stairs_up"))
    announce(state)
    return ActionResult(True, 100, transitioned=True)


def look_at(state: GameState, x: int, y: int, rules_def: dict[str, Any]) -> dict[str, Any]:
    """Inspect a tile without spending a turn."""
    level: Level = state.levels[state.current_level_id]
    if not level.in_bounds(x, y):
        return {"in_bounds": False, "summary": "Beyond the edge."}
    tid = level.tile_at(x, y)
    seen = level.is_remembered(x, y)
    visible = (x, y) in level.visible
    if not seen and not visible:
        return {"in_bounds": True, "seen": False, "summary": "Unseen darkness."}
    tdef = next((t for t in rules_def.get("terrain", ()) if t["id"] == tid), {})
    parts = [str(tdef.get("name") or tid.replace("_", " "))]
    if tid == "altar":
        from udom.gods.pantheon import altar_god_for_pos, is_altar_shattered
        from udom.gods.religion import piety_tier

        if is_altar_shattered(state.altar_overrides, level.id, x, y):
            parts.append("shattered")
        else:
            god = altar_god_for_pos(
                state.pantheon, level.id, x, y, overrides=state.altar_overrides
            )
            if god is not None:
                gid = str(god.get("id", ""))
                fav = int(state.piety.get(gid, 0))
                parts.append(f"{god.get('name', gid)} ({piety_tier(fav).label} {fav:+d})")
    if is_locked(state, level, (x, y)):
        parts.append(describe_lock(state, level, (x, y)))
    actor = state.entities.actor_at(level.id, x, y) if visible else None
    items = state.entities.at(level.id, x, y, kind="item") if visible else []
    if actor is not None:
        hp = int(actor.stats.get("hp", 0))
        hp_max = int(actor.stats.get("hp_max", hp))
        parts.append(f"{actor.name} ({hp}/{hp_max} HP)")
    if items:
        parts.append(
            "items: " + ", ".join(format_item_label(it, rules_def=rules_def) for it in items)
        )
    ex = level.exit_at(x, y)
    if ex and ex.get("name"):
        parts.append(f"leads to {ex['name']}")
    return {
        "in_bounds": True,
        "seen": True,
        "visible": visible,
        "terrain": tid,
        "actor": actor.name if actor is not None else None,
        "items": [it.name for it in items],
        "summary": " | ".join(parts),
    }


def tick_actor_turn(state: GameState, actor_id: int, rules: RulesInterface) -> None:
    """Invoke ``rules.on_turn`` and decrement status timers for ``actor_id``."""
    actor = state.entities.get(actor_id)
    if actor is None:
        return
    rdef = rules.define()
    snap = snapshot_entity(actor, state.entities)
    out = rules.on_turn(Ctx(rng=_call_rng(state, "combat"), turn=state.turn, actor=snap))
    if out:
        res = apply_ops(state, out, rdef)
        handle_post_effects(state, rules, None, [d[0] for d in res.damaged])
    if state.entities.get(actor_id) is None:
        return
    expired: list[str] = []
    for sid, sdata in actor.statuses.items():
        left = int(sdata.get("turns_left", 1)) - 1
        if left <= 0:
            expired.append(sid)
        else:
            sdata["turns_left"] = left
    for sid in expired:
        actor.statuses.pop(sid, None)
        if actor.id == state.player_id:
            name = next((s["name"] for s in rdef.get("statuses", ()) if s["id"] == sid), sid)
            plain = str(name).lower() == sid
            state.add_message(f"You are no longer {sid}." if plain else f"{name} wears off.")
