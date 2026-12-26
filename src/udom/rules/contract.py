"""Contract test suite runnable against any ruleset (RULES_API.md §7)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from udom.engine.ops import validate_op_shape
from udom.rules.api import HOOK_NAMES, Ctx, Rng, Snapshot
from udom.rules.client import RulesClient, RulesInterface
from udom.rules.gate import check_ruleset_dir

REQUIRED_DEFINE_KEYS = (
    "stats",
    "life_stat",
    "terrain",
    "damage_kinds",
    "statuses",
    "slots",
    "races",
    "classes",
    "abilities",
    "skills",
    "item_templates",
    "monster_templates",
    "xp_table",
    "piety",
)

REQUIRED_METHODS = (
    "define",
    "create_character",
    "derive",
    "speed",
    "melee",
    "ranged",
    "ability",
    "use_item",
    "on_turn",
    "on_kill",
    "level_up",
    "is_dead",
    "skill_check",
    "terrain_enter",
    "price",
)


@dataclass
class ContractReport:
    """Result summary from ``run_contract_suite``."""

    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def _check_unique_ids(entries: list[dict[str, Any]], label: str, failures: list[str]) -> set[str]:
    seen: set[str] = set()
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict) or "id" not in entry or not isinstance(entry["id"], str):
            failures.append(f"{label}[{idx}] missing string 'id'")
            continue
        eid = entry["id"]
        if eid in seen:
            failures.append(f"{label} duplicate id: {eid!r}")
        seen.add(eid)
    return seen


def _check_ops_list(res: Any, label: str, failures: list[str]) -> None:
    if not isinstance(res, list):
        failures.append(f"{label} must return list, got {type(res).__name__}")
        return
    for idx, op in enumerate(res):
        err = validate_op_shape(op)
        if err is not None:
            failures.append(f"{label}[{idx}] invalid op: {err}")


def _random_snapshot(
    rng: Rng,
    entity_id: int,
    rules_def: dict[str, Any],
    is_player: bool = False,
) -> Snapshot:
    stats: dict[str, float] = {}
    for sd in rules_def.get("stats", ()):
        sid = sd["id"]
        lo = float(sd.get("min", 0))
        hi = min(float(sd.get("max", 20)), 40.0)
        if sid in ("hp_max", "pp_max"):
            stats[sid] = float(rng.randint(10, 40))
        elif sid == "hp":
            stats[sid] = float(rng.randint(1, 30))
        elif sid == "level":
            stats[sid] = float(rng.randint(1, 10))
        else:
            stats[sid] = float(rng.randint(int(max(0, lo)), int(max(1, hi))))
    tags = ("player",) if is_player else ("hostile",)
    return Snapshot(
        id=entity_id,
        kind="actor",
        name=f"Ent{entity_id}",
        tags=tags,
        stats=stats,
        statuses={},
        state={"kills": rng.randint(0, 6)},
        pos=("lvl:0", 1, 1),
    )


def run_contract_suite(rules: RulesInterface, fuzz_iters: int = 100) -> ContractReport:
    """Validate a ruleset against Rules API v1 contracts."""
    failures: list[str] = []

    for method in REQUIRED_METHODS:
        if not callable(getattr(rules, method, None)):
            failures.append(f"missing callable method: {method}")
    if failures:
        return ContractReport(failures)

    # 1. define() structure and cross-references.
    try:
        rdef = rules.define()
    except Exception as exc:
        return ContractReport([f"define() raised {type(exc).__name__}: {exc}"])

    if not isinstance(rdef, dict):
        return ContractReport(["define() must return a dict"])
    for key in REQUIRED_DEFINE_KEYS:
        if key not in rdef:
            failures.append(f"define() missing key: {key!r}")
    if failures:
        return ContractReport(failures)

    stat_ids = _check_unique_ids(rdef["stats"], "stats", failures)
    terrain_ids = _check_unique_ids(rdef["terrain"], "terrain", failures)
    _check_unique_ids(rdef["statuses"], "statuses", failures)
    race_ids = _check_unique_ids(rdef["races"], "races", failures)
    class_ids = _check_unique_ids(rdef["classes"], "classes", failures)
    ability_ids = _check_unique_ids(rdef["abilities"], "abilities", failures)
    item_ids = _check_unique_ids(rdef["item_templates"], "item_templates", failures)
    _check_unique_ids(rdef["monster_templates"], "monster_templates", failures)

    if rdef["life_stat"] not in stat_ids:
        failures.append(f"life_stat {rdef['life_stat']!r} not in stats")
    if not race_ids:
        failures.append("races must be non-empty")
    if not class_ids:
        failures.append("classes must be non-empty")

    for cls in rdef["classes"]:
        for kit_id in cls.get("starting_kit", ()):
            if kit_id not in item_ids:
                failures.append(f"class {cls['id']!r} references missing kit item {kit_id!r}")
        for ab_id in cls.get("abilities", ()):
            if ab_id not in ability_ids:
                failures.append(f"class {cls['id']!r} references missing ability {ab_id!r}")

    xp_table = rdef["xp_table"]
    if not isinstance(xp_table, list) or len(xp_table) < 2:
        failures.append("xp_table must be a list with at least 2 entries")
    else:
        for i in range(1, len(xp_table)):
            if xp_table[i] <= xp_table[i - 1]:
                failures.append(f"xp_table not strictly increasing at index {i}")
                break

    # 2. Sanity: every race x class starts alive and has a valid character dict.
    for race in rdef["races"]:
        for cls in rdef["classes"]:
            ch = rules.create_character(race["id"], cls["id"], Rng(123))
            for key in ("stats", "inventory", "state", "abilities"):
                if key not in ch:
                    failures.append(f"create_character({race['id']}, {cls['id']}) missing {key!r}")
            snap = Snapshot(id=1, kind="actor", name="Hero", tags=("player",), stats=ch["stats"])
            if rules.is_dead(snap):
                failures.append(f"{race['id']}/{cls['id']} starts dead")
            if rules.speed(snap) <= 0:
                failures.append(f"{race['id']}/{cls['id']} has non-positive speed")

    # 3. Determinism checks.
    a = _random_snapshot(Rng(7), 1, rdef, is_player=True)
    b = _random_snapshot(Rng(8), 2, rdef, is_player=False)
    m1 = rules.melee(Ctx(rng=Rng(999), actor=a, target=b))
    m2 = rules.melee(Ctx(rng=Rng(999), actor=a, target=b))
    if m1 != m2:
        failures.append("melee() is not deterministic for identical seeds")
    sc1 = rules.skill_check(Ctx(rng=Rng(555), actor=a, stat_or_skill="str", difficulty=10))
    sc2 = rules.skill_check(Ctx(rng=Rng(555), actor=a, stat_or_skill="str", difficulty=10))
    if sc1 != sc2:
        failures.append("skill_check() is not deterministic for identical seeds")

    # 4. Law metadata validation.
    for meta in rules.laws_metadata():
        lid = meta.get("id", "?")
        hooks = meta.get("hooks", {})
        if not isinstance(hooks, dict):
            failures.append(f"law {lid!r} hooks must be a dict")
            continue
        for hname, prio in hooks.items():
            if hname not in HOOK_NAMES:
                failures.append(f"law {lid!r} declares unknown hook {hname!r}")
            if isinstance(prio, bool) or not isinstance(prio, (int, float)):
                failures.append(f"law {lid!r} hook {hname!r} has non-numeric priority {prio!r}")

    # 5. Combat sanity vs danger-1 monster.
    life = rdef["life_stat"]
    if rdef["races"] and rdef["classes"]:
        first_hero = rules.create_character(
            rdef["races"][0]["id"], rdef["classes"][0]["id"], Rng(42)
        )
        hero_snap = Snapshot(
            id=1, kind="actor", name="Hero", tags=("player",), stats=first_hero["stats"]
        )
        d1_monsters = [m for m in rdef["monster_templates"] if m.get("danger", 1) == 1]
        if d1_monsters:
            mon = d1_monsters[0]
            mon_snap = Snapshot(
                id=2, kind="actor", name=mon["name"], tags=("hostile",), stats=mon["stats"]
            )
            max_hit = 0.0
            for seed in range(20):
                out = rules.melee(Ctx(rng=Rng(seed), actor=mon_snap, target=hero_snap))
                for op in out:
                    if op.get("op") == "damage" and op.get("target") == hero_snap.id:
                        max_hit = max(max_hit, float(op.get("amount", 0)))
            if max_hit >= float(hero_snap.stat(life, 1.0)):
                failures.append(
                    f"danger-1 monster {mon['id']!r} one-shot fresh hero "
                    f"({max_hit} >= {hero_snap.stat(life)})"
                )

    # 6. Fuzzing core functions.
    fuzz_rng = Rng(2026)
    all_terrain = sorted(terrain_ids)
    all_abilities = sorted(ability_ids)
    all_items = list(rdef["item_templates"])
    for i in range(max(1, fuzz_iters)):
        s_a = _random_snapshot(fuzz_rng, 10, rdef, is_player=True)
        s_b = _random_snapshot(fuzz_rng, 20, rdef, is_player=False)
        item = fuzz_rng.choice(all_items) if all_items else None
        ab_id = fuzz_rng.choice(all_abilities) if all_abilities else None
        tid = fuzz_rng.choice(all_terrain) if all_terrain else None
        ctx = Ctx(
            rng=Rng(i + 1),
            turn=i,
            actor=s_a,
            target=s_b,
            targets=(s_b,),
            item=item,
            weapon=item,
            ability_id=ab_id,
            terrain_id=tid,
            stat_or_skill="str",
            difficulty=10,
        )
        try:
            _ = rules.derive(s_a)
            _ = rules.speed(s_a)
            _ = rules.is_dead(s_a)
            _ = rules.price(ctx)
            sc = rules.skill_check(ctx)
            if not isinstance(sc, dict) or "success" not in sc or "margin" not in sc:
                failures.append(f"skill_check returned invalid shape: {sc!r}")
                break
            _check_ops_list(rules.melee(ctx), "melee", failures)
            _check_ops_list(rules.ranged(ctx), "ranged", failures)
            _check_ops_list(rules.ability(ctx), "ability", failures)
            _check_ops_list(rules.use_item(ctx), "use_item", failures)
            _check_ops_list(rules.on_turn(ctx), "on_turn", failures)
            _check_ops_list(rules.on_kill(ctx), "on_kill", failures)
            _check_ops_list(rules.level_up(ctx), "level_up", failures)
            _check_ops_list(rules.terrain_enter(ctx), "terrain_enter", failures)
        except Exception as exc:
            failures.append(f"fuzz iter {i} raised {type(exc).__name__}: {exc}")
            break
        if len(failures) >= 20:
            break

    return ContractReport(failures)


def run_contract_on_dir(
    rules_dir: Path,
    *,
    fuzz_iters: int = 100,
) -> ContractReport:
    """Validate ``rules_dir`` through the AST gate and contract suite inside ``bwrap``."""
    target = Path(rules_dir)
    gate = check_ruleset_dir(target)
    if not gate.ok:
        return ContractReport([f"AST gate: {v.format()}" for v in gate.violations])
    with RulesClient(target, skip_gate=True) as client:
        return run_contract_suite(client, fuzz_iters=fuzz_iters)
