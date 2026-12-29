"""Headless deterministic balance simulator for declarative JSON World Laws."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from udom.engine.actions import (
    equip,
    move_or_bump,
    pickup,
    terrain_map,
    tick_actor_turn,
    use_ability,
    use_item,
    wait,
)
from udom.engine.entities import Entity, EntityStore
from udom.engine.fov import compute_fov
from udom.engine.game import GameState
from udom.engine.items import held_weapon, wear_kit_item
from udom.engine.level import Level
from udom.engine.monster_ai import run_monster_turn
from udom.engine.rng import Rng, RngManager, derive_seed
from udom.engine.scheduler import ACTION_COST, grant_energy, next_ready, spend_energy
from udom.gen.fallback.bsp import generate_bsp
from udom.rules.api import Rng as ApiRng
from udom.rules.api import chebyshev
from udom.rules.client import STOCK_DIR, InProcessRules, RulesInterface, snapshot_entity


def _scale_monster_template(
    tpl: dict[str, Any],
    factor: float,
    rules_def: dict[str, Any],
) -> dict[str, Any]:
    """Scale ``scales_with_power`` stats and ``atk`` on a monster template copy."""
    if factor == 1.0:
        return tpl
    bounds: dict[str, tuple[float, float]] = {}
    scalable: set[str] = {"atk"}
    for sd in rules_def.get("stats", ()):
        sid = str(sd["id"])
        bounds[sid] = (float(sd.get("min", 0)), float(sd.get("max", 99999)))
        if sd.get("scales_with_power"):
            scalable.add(sid)
    new_stats = dict(tpl.get("stats", {}))
    for k, v in list(new_stats.items()):
        if k in scalable:
            scaled = max(1.0, round(float(v) * factor))
            if k in bounds:
                lo, hi = bounds[k]
                scaled = max(lo, min(hi, scaled))
            new_stats[k] = scaled
    if "hp_max" in new_stats and "hp" in new_stats:
        new_stats["hp"] = new_stats["hp_max"]
    return {**tpl, "stats": new_stats}


def _create_hero(
    state: GameState,
    rules: RulesInterface,
    rules_def: dict[str, Any],
    race_id: str,
    class_id: str,
    level_id: str,
    pos: tuple[int, int],
    player_level: int,
    seed: int,
    extra_items: tuple[str, ...] = (),
) -> Entity:
    ch = rules.create_character(race_id, class_id, ApiRng(derive_seed(seed, "hero")))
    hero = state.entities.create(
        "actor",
        "SimHero",
        "@",
        "white",
        pos=(level_id, pos[0], pos[1]),
        tags={"player"},
        stats={k: float(v) for k, v in ch["stats"].items()},
        state={**ch.get("state", {}), "abilities": list(ch.get("abilities", ()))},
        faction="player",
    )
    state.player_id = hero.id
    items_by_id = {t["id"]: t for t in rules_def.get("item_templates", ())}
    for tid in (*ch.get("inventory", ()), *extra_items):
        tpl = items_by_id.get(tid)
        if tpl is None:
            continue
        it = state.entities.create(
            "item",
            str(tpl["name"]),
            str(tpl.get("glyph", "?")),
            str(tpl.get("color", "white")),
            pos=None,
            template_id=tid,
            tags=set(tpl.get("tags", ())),
            stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
            state=dict(tpl.get("state", {})),
        )
        hero.inventory.append(it.id)
        wear_kit_item(hero, it, state.entities, rules_def, prefer="main_hand")

    # Auto-level up to match target player_level.
    for _ in range(max(0, player_level - 1)):
        snap = snapshot_entity(hero, state.entities)
        lvl_ops = rules.level_up(_make_ctx(state, actor=snap, label="lvl"))
        from udom.engine.ops import apply_ops

        apply_ops(state, lvl_ops, rules_def)
    return hero


def _make_ctx(state: GameState, **kwargs: Any) -> Any:
    from udom.rules.api import Ctx

    label = kwargs.pop("label", "combat")
    return Ctx(rng=ApiRng(state.rng.stream(label).next_u64()), turn=state.turn, **kwargs)


def _default_bot_step(
    state: GameState,
    hero: Entity,
    monster: Entity,
    rules: RulesInterface,
    rules_def: dict[str, Any],
) -> None:
    """Fallback brute-style step used before full M3.2 bots are loaded."""
    life = str(rules_def.get("life_stat", "hp"))
    hp = float(hero.stats.get(life, 0))
    hp_max = max(1.0, float(hero.stats.get(f"{life}_max", hp)))
    if hp <= hp_max * 0.3:
        for iid in list(hero.inventory):
            it = state.entities.get(iid)
            if it is not None and "healing" in it.tags:
                use_item(state, hero.id, it.id, rules)
                return
    if hero.pos is None or monster.pos is None:
        wait(state, hero.id, rules)
        return
    hx, hy = hero.pos[1], hero.pos[2]
    mx, my = monster.pos[1], monster.pos[2]
    dx = 0 if mx == hx else (1 if mx > hx else -1)
    dy = 0 if my == hy else (1 if my > hy else -1)
    if chebyshev((hx, hy), (mx, my)) == 1:
        move_or_bump(state, hero.id, dx, dy, rules)
    else:
        move_or_bump(state, hero.id, dx, dy, rules)


def _get_bot_fn(bot_name: str) -> Any:
    try:
        from udom.balance.bots import get_bot

        return get_bot(bot_name)
    except (ImportError, KeyError):
        return None


def _pick_default_monster(rules_def: dict[str, Any], monster_id: str | None) -> dict[str, Any]:
    monsters = list(rules_def.get("monster_templates", ()))
    if not monsters:
        raise ValueError("Ruleset has no monster_templates")
    if monster_id is not None:
        for m in monsters:
            if m["id"] == monster_id:
                return m
        raise ValueError(f"Unknown monster_id: {monster_id!r}")
    return monsters[0]


def run_duel(
    rules: RulesInterface,
    bot_name: str,
    monster_id: str | None,
    seed: int,
    *,
    player_level: int = 1,
    race_id: str = "human",
    class_id: str = "fighter",
    scale_factor: float = 1.0,
    extra_items: tuple[str, ...] = (),
    stat_overrides: dict[str, float] | None = None,
    max_turns: int = 120,
) -> dict[str, Any]:
    """Run one deterministic arena duel between a reference bot and a monster."""
    rdef = rules.define()
    life = str(rdef.get("life_stat", "hp"))
    lvl = Level(
        id="duel:0",
        kind="dungeon",
        name="Duel Arena",
        danger=1,
        width=15,
        height=15,
        terrain=["floor"] * (15 * 15),
    )
    store = EntityStore()
    state = GameState(
        run_id=f"duel_{seed}",
        seed=seed,
        current_level_id=lvl.id,
        entities=store,
        levels={lvl.id: lvl},
        rng=RngManager(seed),
    )
    hero = _create_hero(
        state,
        rules,
        rdef,
        race_id,
        class_id,
        lvl.id,
        (5, 7),
        player_level,
        seed,
        extra_items=extra_items,
    )
    if stat_overrides:
        for k, v in stat_overrides.items():
            if k in hero.stats:
                hero.stats[k] = float(v)
    tpl = _scale_monster_template(_pick_default_monster(rdef, monster_id), scale_factor, rdef)
    monster = store.create(
        "actor",
        str(tpl["name"]),
        str(tpl.get("glyph", "m")),
        str(tpl.get("color", "red")),
        pos=(lvl.id, 9, 7),
        template_id=str(tpl["id"]),
        tags=set(tpl.get("tags", ())),
        stats={k: float(v) for k, v in tpl.get("stats", {}).items()},
        faction="hostile",
        ai=str(tpl.get("ai", "chase")),
    )
    bot = _get_bot_fn(bot_name)
    hero_hp_max = max(1.0, float(hero.stats.get(f"{life}_max", hero.stats.get(life, 1.0))))
    mon_hp_max = max(1.0, float(monster.stats.get(f"{life}_max", monster.stats.get(life, 1.0))))
    tdefs = terrain_map(rdef)

    turns = 0
    while state.alive and store.get(monster.id) is not None and turns < max_turns:
        actors = store.actors_on(lvl.id)
        speeds = {a.id: rules.speed(snapshot_entity(a, store)) for a in actors}
        ready = next_ready(actors, threshold=ACTION_COST)
        if ready is None:
            grant_energy(actors, speeds)
            continue
        if ready.id == hero.id:
            if hero.pos is not None:
                lvl.mark_visible(compute_fov(lvl, (hero.pos[1], hero.pos[2]), 8, tdefs))
            if bot is not None:
                bot.act_duel(state, hero, monster, rules, rdef)
            else:
                _default_bot_step(state, hero, monster, rules, rdef)
            tick_actor_turn(state, hero.id, rules)
            spend_energy(hero, ACTION_COST)
            turns += 1
            state.turn = turns
        else:
            run_monster_turn(state, ready.id, rules)
            if store.get(ready.id) is not None:
                tick_actor_turn(state, ready.id, rules)
                spend_energy(ready, ACTION_COST)

    mon_alive = store.get(monster.id) is not None
    won = state.alive and not mon_alive
    hero_hp_end = max(0.0, float(hero.stats.get(life, 0.0)))
    mon_hp_end = max(0.0, float(monster.stats.get(life, 0.0))) if mon_alive else 0.0
    return {
        "won": won,
        "turns": turns,
        "dmg_dealt": round(max(0.0, mon_hp_max - mon_hp_end), 2),
        "dmg_taken": round(max(0.0, hero_hp_max - hero_hp_end), 2),
        "bot_hp_max": round(hero_hp_max, 2),
        "monster_hp_max": round(mon_hp_max, 2),
    }


def _explorer_fallback_step(
    state: GameState,
    hero: Entity,
    rules: RulesInterface,
    rdef: dict[str, Any],
) -> bool:
    """Simple dungeon explorer step (used if M3.2 explorer bot unavailable)."""
    life = str(rdef.get("life_stat", "hp"))
    lvl = state.current_level()
    if hero.pos is None:
        return False
    hx, hy = hero.pos[1], hero.pos[2]
    hp = float(hero.stats.get(life, 0.0))
    hp_max = max(1.0, float(hero.stats.get(f"{life}_max", hp)))
    if hp <= hp_max * 0.4:
        for iid in list(hero.inventory):
            it = state.entities.get(iid)
            if it is not None and "healing" in it.tags:
                use_item(state, hero.id, it.id, rules)
                return False

    # Attack nearest visible hostile, otherwise walk toward stairs_down.
    foes = [
        e
        for e in state.entities.actors_on(lvl.id)
        if e.id != hero.id and e.faction == "hostile" and e.pos is not None
    ]
    if foes:
        foes.sort(key=lambda f: chebyshev((hx, hy), (f.pos[1], f.pos[2])))
        target = foes[0]
        dist = chebyshev((hx, hy), (target.pos[1], target.pos[2]))
        if dist <= 5:
            if dist == 1:
                for aid in hero.state.get("abilities", ()):
                    if use_ability(state, hero.id, aid, (target.pos[1], target.pos[2]), rules).ok:
                        return False
            dx = 0 if target.pos[1] == hx else (1 if target.pos[1] > hx else -1)
            dy = 0 if target.pos[2] == hy else (1 if target.pos[2] > hy else -1)
            if move_or_bump(state, hero.id, dx, dy, rules).ok:
                return False

    # Pick up item underfoot.
    if state.entities.at(lvl.id, hx, hy, kind="item"):
        if pickup(state, hero.id).ok:
            for iid in list(hero.inventory):
                it = state.entities.get(iid)
                unarmed = held_weapon(hero, state.entities) is None
                if it is not None and "weapon" in it.tags and unarmed:
                    equip(state, hero.id, iid, rdef)
            return False

    down = next((e for e in lvl.exits if e.get("kind") == "down"), None)
    if down is not None:
        tx, ty = int(down["pos"][0]), int(down["pos"][1])
        if (hx, hy) == (tx, ty):
            return True  # Ready to descend!
        dx = 0 if tx == hx else (1 if tx > hx else -1)
        dy = 0 if ty == hy else (1 if ty > hy else -1)
        if move_or_bump(state, hero.id, dx, dy, rules).ok:
            return False
    wait(state, hero.id, rules)
    return False


def run_explorer(
    rules: RulesInterface,
    seed: int,
    *,
    race_id: str = "human",
    class_id: str = "fighter",
    target_danger: int = 5,
    max_turns: int = 350,
) -> dict[str, Any]:
    """Run an Explorer full-run simulation across danger levels ``1..target_danger``."""
    rdef = rules.define()
    store = EntityStore()
    state = GameState(
        run_id=f"exp_{seed}",
        seed=seed,
        entities=store,
        rng=RngManager(seed),
    )

    def _make_floor(danger: int) -> tuple[Level, tuple[int, int]]:
        lid = f"exp:{danger}"
        rng = Rng(derive_seed(seed, lid))
        lvl, up_pos, _ = generate_bsp(
            lid,
            f"Depth {danger}",
            danger,
            rdef,
            store,
            rng,
            width=40,
            height=17,
            depth=danger,
        )
        state.levels[lid] = lvl
        return lvl, up_pos

    lvl1, start = _make_floor(1)
    state.current_level_id = lvl1.id
    hero = _create_hero(state, rules, rdef, race_id, class_id, lvl1.id, start, 1, seed)
    bot = _get_bot_fn("explorer")
    tdefs = terrain_map(rdef)

    max_danger = 1
    turns = 0
    while state.alive and max_danger < target_danger and turns < max_turns:
        lvl = state.current_level()
        actors = store.actors_on(lvl.id)
        speeds = {a.id: rules.speed(snapshot_entity(a, store)) for a in actors}
        ready = next_ready(actors, threshold=ACTION_COST)
        if ready is None:
            grant_energy(actors, speeds)
            continue
        if ready.id == hero.id:
            if hero.pos is not None:
                lvl.mark_visible(compute_fov(lvl, (hero.pos[1], hero.pos[2]), 7, tdefs))
            want_descend = (
                bot.act_explore(state, hero, rules, rdef)
                if bot is not None and hasattr(bot, "act_explore")
                else _explorer_fallback_step(state, hero, rules, rdef)
            )
            if want_descend and max_danger < target_danger:
                next_d = max_danger + 1
                next_lvl, up_pos = _make_floor(next_d)
                max_danger = next_d
                hero.pos = (next_lvl.id, up_pos[0], up_pos[1])
                state.current_level_id = next_lvl.id
            tick_actor_turn(state, hero.id, rules)
            spend_energy(hero, ACTION_COST)
            turns += 1
            state.turn = turns
        else:
            run_monster_turn(state, ready.id, rules)
            if store.get(ready.id) is not None:
                tick_actor_turn(state, ready.id, rules)
                spend_energy(ready, ACTION_COST)

    return {
        "survived": bool(state.alive),
        "max_danger": max_danger,
        "reached_target": bool(state.alive and max_danger >= target_danger),
        "level_reached": int(hero.stats.get("level", 1)),
        "kills": int(hero.state.get("kills", 0)),
        "turns": turns,
    }


def run_job_inprocess(job: dict[str, Any], rules: RulesInterface) -> dict[str, Any]:
    """Execute a simulation job dict synchronously against ``rules``."""
    kind = str(job.get("kind", "duels"))
    if kind == "duels":
        seeds = [int(s) for s in job["seeds"]]
        out = [
            run_duel(
                rules,
                str(job.get("bot", "survivor")),
                job.get("monster_id"),
                s,
                player_level=int(job.get("player_level", 1)),
                race_id=str(job.get("race_id", "human")),
                class_id=str(job.get("class_id", "fighter")),
                scale_factor=float(job.get("scale_factor", 1.0)),
                extra_items=tuple(str(i) for i in job.get("extra_items", ())),
                stat_overrides=job.get("stat_overrides"),
                max_turns=int(job.get("max_turns", 120)),
            )
            for s in seeds
        ]
        return {"kind": "duels", "results": out}
    if kind == "explorer":
        seeds = [int(s) for s in job["seeds"]]
        out = [
            run_explorer(
                rules,
                s,
                race_id=str(job.get("race_id", "human")),
                class_id=str(job.get("class_id", "fighter")),
                target_danger=int(job.get("target_danger", 5)),
                max_turns=int(job.get("max_turns", 350)),
            )
            for s in seeds
        ]
        return {"kind": "explorer", "results": out}
    raise ValueError(f"Unknown sim job kind: {kind!r}")


def run_job(
    rules_dir: Path | None,
    job: dict[str, Any],
    *,
    allow_stock_inprocess: bool = True,
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Run a balance simulation job in-process against declarative JSON laws."""
    _ = allow_stock_inprocess, timeout_s
    target = STOCK_DIR.resolve() if rules_dir is None else Path(rules_dir).resolve()
    with InProcessRules(target) as rules:
        return run_job_inprocess(job, rules)
