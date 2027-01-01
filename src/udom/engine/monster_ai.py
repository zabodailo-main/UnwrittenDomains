"""Tag-driven monster AI: chase, flee_low_hp, ranged_kite, pack, wander, peaceful."""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Any

from udom.engine import feats
from udom.engine.actions import ActionResult, move_or_bump, terrain_map, wait
from udom.engine.entities import Entity
from udom.engine.fov import has_line_of_sight
from udom.engine.level import Level
from udom.engine.ops import apply_ops
from udom.engine.skills import skill_ranks
from udom.rules.api import Ctx, Rng, chebyshev
from udom.rules.client import RulesInterface, snapshot_entity

if TYPE_CHECKING:
    from udom.engine.game import GameState

_DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def _step_toward(
    state: GameState,
    level: Level,
    origin: tuple[int, int],
    goal: tuple[int, int],
    tdefs: dict[str, dict[str, Any]],
    max_depth: int = 12,
) -> tuple[int, int] | None:
    """Bounded BFS returning the first ``(dx, dy)`` step toward ``goal``."""
    ox, oy = origin
    gx, gy = goal
    if (ox, oy) == (gx, gy):
        return None
    if chebyshev(origin, goal) == 1:
        return gx - ox, gy - oy

    seen: set[tuple[int, int]] = {origin}
    queue: deque[tuple[int, int, int, int, int]] = deque()
    for dx, dy in _DIRS:
        nx, ny = ox + dx, oy + dy
        if not level.in_bounds(nx, ny):
            continue
        if (nx, ny) == (gx, gy):
            return dx, dy
        if level.is_passable(nx, ny, tdefs) and state.entities.actor_at(level.id, nx, ny) is None:
            seen.add((nx, ny))
            queue.append((nx, ny, dx, dy, 1))
    while queue:
        cx, cy, fdx, fdy, dist = queue.popleft()
        if dist >= max_depth:
            continue
        for dx, dy in _DIRS:
            nx, ny = cx + dx, cy + dy
            if (nx, ny) == (gx, gy):
                return fdx, fdy
            if (
                (nx, ny) not in seen
                and level.is_passable(nx, ny, tdefs)
                and state.entities.actor_at(level.id, nx, ny) is None
            ):
                seen.add((nx, ny))
                queue.append((nx, ny, fdx, fdy, dist + 1))

    # Fallback greedy step.
    step_x = 0 if gx == ox else (1 if gx > ox else -1)
    step_y = 0 if gy == oy else (1 if gy > oy else -1)
    for dx, dy in ((step_x, step_y), (step_x, 0), (0, step_y)):
        if dx == 0 and dy == 0:
            continue
        nx, ny = ox + dx, oy + dy
        if level.is_passable(nx, ny, tdefs) and state.entities.actor_at(level.id, nx, ny) is None:
            return dx, dy
    return None


def _step_away(
    state: GameState,
    level: Level,
    origin: tuple[int, int],
    threat: tuple[int, int],
    tdefs: dict[str, dict[str, Any]],
) -> tuple[int, int] | None:
    """Pick the passable unoccupied neighbor maximizing distance from ``threat``."""
    ox, oy = origin
    cur_dist = chebyshev(origin, threat)
    best_dist = cur_dist
    best_step: tuple[int, int] | None = None
    for dx, dy in _DIRS:
        nx, ny = ox + dx, oy + dy
        if not level.is_passable(nx, ny, tdefs):
            continue
        if state.entities.actor_at(level.id, nx, ny) is not None:
            continue
        d = chebyshev((nx, ny), threat)
        if d > best_dist:
            best_dist = d
            best_step = (dx, dy)
    return best_step


def _random_wander_step(
    state: GameState,
    level: Level,
    actor: Entity,
    tdefs: dict[str, dict[str, Any]],
) -> tuple[int, int] | None:
    if actor.pos is None:
        return None
    ox, oy = actor.pos[1], actor.pos[2]
    rng = state.rng.stream("ai_level")
    choices: list[tuple[int, int]] = []
    for dx, dy in _DIRS:
        nx, ny = ox + dx, oy + dy
        if level.is_passable(nx, ny, tdefs) and state.entities.actor_at(level.id, nx, ny) is None:
            choices.append((dx, dy))
    return rng.choice(choices) if choices else None


def _alert_pack(state: GameState, level: Level, leader: Entity, radius: int = 6) -> None:
    if leader.pos is None:
        return
    lpos = (leader.pos[1], leader.pos[2])
    for other in state.entities.actors_on(level.id):
        if other.id == leader.id or other.pos is None:
            continue
        if ("pack" in other.tags or other.ai == "pack") and other.faction == leader.faction:
            if chebyshev(lpos, (other.pos[1], other.pos[2])) <= radius:
                other.state["alerted"] = True


def _monster_ranged_attack(
    state: GameState,
    actor: Entity,
    target: Entity,
    rules: RulesInterface,
    rdef: dict[str, Any],
) -> ActionResult:
    from udom.engine.actions import settle_attack

    atk = float(actor.stats.get("atk", 4))
    proj = {
        "name": "missile",
        "stats": {"dmg_min": max(1, int(atk * 0.6)), "dmg_max": max(2, int(atk))},
    }
    out = rules.ranged(
        Ctx(
            rng=Rng(state.rng.stream("combat").next_u64()),
            turn=state.turn,
            actor=snapshot_entity(actor, state.entities),
            target=snapshot_entity(target, state.entities),
            item=proj,
        )
    )
    res = apply_ops(state, feats.suffer(state, out, actor, rdef), rdef)
    settle_attack(state, rules, actor.id, res.damaged)
    return ActionResult(True, 100)


def run_monster_turn(
    state: GameState,
    monster_id: int,
    rules: RulesInterface,
) -> ActionResult:
    """Choose and execute one AI action for ``monster_id``."""
    actor = state.entities.get(monster_id)
    if actor is None or actor.pos is None:
        return ActionResult(False, 0, "missing")
    level: Level = state.levels[actor.pos[0]]
    player = state.entities.get(state.player_id)
    if player is None or player.pos is None or player.pos[0] != level.id:
        return wait(state, actor.id, rules)

    rdef = rules.define()
    tdefs = terrain_map(rdef)
    life_stat = str(rdef.get("life_stat", "hp"))
    ai = actor.ai or "chase"

    if ai == "peaceful" or actor.faction == "peaceful":
        if state.rng.stream("ai_level").randint(1, 5) == 1:
            step = _random_wander_step(state, level, actor, tdefs)
            if step is not None:
                return move_or_bump(state, actor.id, step[0], step[1], rules)
        return wait(state, actor.id, rules)

    mpos = (actor.pos[1], actor.pos[2])
    ppos = (player.pos[1], player.pos[2])
    dist = chebyshev(mpos, ppos)
    notices = 10
    if not actor.state.get("alerted"):
        stealth = skill_ranks(
            player.state, equipment=player.equipment, store=state.entities
        )["stealth"]
        notices = max(2, notices - stealth // 2)
    sees_player = dist <= notices and has_line_of_sight(level, mpos, ppos, tdefs)

    if feats.overlooks(state, actor, sees_player):
        step = _random_wander_step(state, level, actor, tdefs)
        if step is not None:
            return move_or_bump(state, actor.id, step[0], step[1], rules)
        return wait(state, actor.id, rules)

    if sees_player:
        actor.state["alerted"] = True
    alerted = bool(actor.state.get("alerted", False))

    hp = float(actor.stats.get(life_stat, 1.0))
    hp_max = max(1.0, float(actor.stats.get(f"{life_stat}_max", hp)))

    if ai == "wander":
        if dist == 1:
            return move_or_bump(state, actor.id, ppos[0] - mpos[0], ppos[1] - mpos[1], rules)
        step = _random_wander_step(state, level, actor, tdefs)
        if step is not None:
            return move_or_bump(state, actor.id, step[0], step[1], rules)
        return wait(state, actor.id, rules)

    if ai == "flee_low_hp" and hp <= hp_max * 0.3 and sees_player:
        away = _step_away(state, level, mpos, ppos, tdefs)
        if away is not None:
            return move_or_bump(state, actor.id, away[0], away[1], rules)

    if ai == "pack" and sees_player:
        _alert_pack(state, level, actor, radius=6)

    if ai == "ranged_kite" and sees_player:
        if dist <= 1:
            away = _step_away(state, level, mpos, ppos, tdefs)
            if away is not None:
                return move_or_bump(state, actor.id, away[0], away[1], rules)
            return move_or_bump(state, actor.id, ppos[0] - mpos[0], ppos[1] - mpos[1], rules)
        if 2 <= dist <= 6:
            return _monster_ranged_attack(state, actor, player, rules, rdef)

    if sees_player or alerted:
        step = _step_toward(state, level, mpos, ppos, tdefs)
        if step is not None:
            return move_or_bump(state, actor.id, step[0], step[1], rules)

    step = _random_wander_step(state, level, actor, tdefs)
    if step is not None:
        return move_or_bump(state, actor.id, step[0], step[1], rules)
    return wait(state, actor.id, rules)
