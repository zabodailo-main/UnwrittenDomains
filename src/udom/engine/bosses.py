"""Dungeon bosses: every dungeon has a last floor, a named ruler, and one unique item."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.items import format_item_label
from udom.engine.rng import Rng, derive_seed
from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

MIN_FLOORS, MAX_FLOORS = 3, 5
# A boss is a strong monster for its floor, made tougher than its kind.
_DANGER_ABOVE_FLOOR = 1
_LIFE_FACTOR = 1.9
_SLOTS = ("main_hand", "main_hand", "body", "off_hand", "head", "neck", "ring_l")
_JEWELRY = frozenset({"neck", "ring_l", "ring_r"})
_ATTRS = ("str", "dex", "con", "int", "wil", "cha", "luck")
_COLOR = "magenta"


def last_floor(seed: int, dungeon: str) -> int:
    """Return how many floors the dungeon ``dng:<n>`` has."""
    return Rng(derive_seed(seed, f"{dungeon}:floors")).randint(MIN_FLOORS, MAX_FLOORS)


def place_boss(
    state: GameState,
    level: Level,
    down_pos: tuple[int, int],
    floor_id: str,
    rules_def: dict[str, Any],
) -> Entity | None:
    """Turn ``level`` into a last floor: no way down, and a boss where the stairs were."""
    from udom.gen.fallback._common import spawn_entity_from_template
    from udom.gen.fallback.names import npc_name
    from udom.gm.quests import bounty_for_level, dungeon_entrance_for_level
    from udom.gm.rumors import crown

    x, y = down_pos
    level.exits = [e for e in level.exits if e.get("kind") != "down"]
    level.set_tile(x, y, floor_id)
    monsters = list(rules_def.get("monster_templates", ()))
    # Bosses stand their ground, so monsters that keep their distance or stray are left out.
    fighters = [m for m in monsters if m.get("ai", "chase") in ("chase", "pack")] or monsters
    if not fighters:
        return None
    rng = Rng(derive_seed(state.seed, f"{level.id}:boss"))
    want = level.danger + _DANGER_ABOVE_FLOOR
    bounty = bounty_for_level(state, level.id)
    entrance = dungeon_entrance_for_level(state, level.id)
    outside = state.levels[entrance[0]].exit_at(*entrance[1:]) if entrance is not None else None
    ruler = (outside or {}).get("ruler") or {}
    tpl = next((m for m in monsters if m.get("id") == ruler.get("template")), None)
    if bounty is not None and bounty.get("boss_template"):
        tpl = next((m for m in monsters if m.get("id") == bounty["boss_template"]), None)
    if tpl is None:
        gap = min(abs(int(m.get("danger", 1)) - want) for m in fighters)
        tpl = rng.choice([m for m in fighters if abs(int(m.get("danger", 1)) - want) == gap])
    boss = spawn_entity_from_template(state.entities, "actor", tpl, level.id, x, y)
    if bounty is not None:
        boss.name = str(bounty["boss_name"])
        boss.state["bounty_quest_id"] = bounty["id"]
        bounty["boss_id"] = boss.id
        bounty["boss_level"] = level.id
    elif ruler:
        boss.name = str(ruler["name"])
    else:
        boss.name = npc_name(rng, boss.name, rules_def.get("places", {}).get("first_names"))
    boss.tags.add("boss")
    boss.ai = "chase"
    boss.state["boss"] = True
    if outside is not None:
        crown(state, boss, outside)
    stats = boss.stats
    life = str(rules_def.get("life_stat", "hp"))
    life_max = round(float(stats.get(f"{life}_max", stats.get(life, 10))) * _LIFE_FACTOR)
    stats[life] = stats[f"{life}_max"] = float(life_max)
    # Below the danger it should have, the template is too weak and gets the difference.
    short = max(0, want - int(tpl.get("danger", 1)))
    stats["atk"] = float(stats.get("atk", 3)) + 1 + short
    stats["armor"] = float(stats.get("armor", 0)) + short // 2
    stats["xp_value"] = float(stats.get("xp_value", 20)) * 3
    stats["danger"] = float(want + 3)
    return boss


def boss_of(state: GameState, level_id: str) -> Entity | None:
    """Return the living boss of a level, if it has one."""
    return next((e for e in state.entities.actors_on(level_id) if e.state.get("boss")), None)


def _best(templates: list[dict[str, Any]], key: str) -> dict[str, Any]:
    return max(templates, key=lambda t: float(t.get("stats", {}).get(key, 0)))


def _hero_attrs(state: GameState, rng: Rng) -> tuple[str, str]:
    """Return the hero's best attribute, and another one at random."""
    stats = state.player().stats
    best = max(_ATTRS, key=lambda a: float(stats.get(a, 0)))
    return best, rng.choice([a for a in _ATTRS if a != best])


def forge_unique(
    state: GameState, rng: Rng, power: int, owner: str, desc: str, rules_def: dict[str, Any]
) -> Entity | None:
    """Create a one-of-a-kind item, better than any ordinary gear of its kind, lying nowhere."""
    by_slot: dict[str, list[dict[str, Any]]] = {}
    for tpl in rules_def.get("item_templates", ()):
        if tpl.get("slot") in _SLOTS:
            by_slot.setdefault(str(tpl["slot"]), []).append(tpl)
    slots = [s for s in _SLOTS if s in by_slot]
    if not slots:
        return None
    slot = rng.choice(slots)
    best_attr, other_attr = _hero_attrs(state, rng)
    main = 4 if slot in _JEWELRY else 2
    stats = {f"{best_attr}_bonus": main + power // 4, f"{other_attr}_bonus": main}
    choices = by_slot[slot]
    if slot == "main_hand":
        tpl = rng.choice(sorted(choices, key=lambda t: -float(t["stats"].get("dmg_max", 0)))[:3])
        top = _best(choices, "dmg_max")["stats"]
        stats["dmg_min"] = round(float(top.get("dmg_min", 5)) * 1.3) + power // 3
        stats["dmg_max"] = round(float(top.get("dmg_max", 10)) * 1.4) + power // 2
        stats["to_hit"] = 4
    elif slot in _JEWELRY:
        tpl = rng.choice(choices)
        stats["armor"] = 3
    else:
        tpl = _best(choices, "armor")
        top_armor = float(tpl["stats"].get("armor", 1))
        stats["armor"] = round(top_armor * 1.3) + 2 + power // 5
    dearest = max(float(t.get("stats", {}).get("value", 0)) for t in choices)
    stats["value"] = round(dearest * 3)
    return state.entities.create(
        "item",
        f"{owner}'s {tpl['name']}",
        str(tpl.get("glyph", "?")),
        _COLOR,
        template_id=str(tpl["id"]),
        tags={*tpl.get("tags", ()), "unique"},
        stats={k: float(v) for k, v in stats.items()},
        state={"slot": slot, "unique": True, "desc": f"{desc} There is no other like it."},
    )


def drop_unique(state: GameState, boss: Entity, rules_def: dict[str, Any]) -> Entity | None:
    """Leave the boss's one-of-a-kind item where it fell."""
    if boss.pos is None:
        return None
    level_id = boss.pos[0]
    place = state.levels[level_id].name.split(" (D")[0]
    bounty_qid = boss.state.get("bounty_quest_id")
    unique_seed = (
        f"{level_id}:unique:{bounty_qid}" if bounty_qid is not None else f"{level_id}:unique"
    )
    held = (state.entities.get(iid) for iid in boss.inventory)
    item = next((i for i in held if i is not None and i.state.get("unique")), None)
    item = item or forge_unique(
        state,
        Rng(derive_seed(state.seed, unique_seed)),
        max(1, int(boss.stats.get("danger", 1))),
        boss.name.split(" the ", 1)[0],
        f"Won from {boss.name}, who ruled {place}.",
        rules_def,
    )
    if item is None:
        return None
    item.pos = boss.pos
    label = format_item_label(item, rules_def=rules_def)
    state.add_message(f"{boss.name} falls! It leaves behind {label}.", "important")
    append_event(
        state,
        "discover",
        f"{boss.name}, ruler of {place}, fell and left behind {item.name}.",
        actors=[f"e:{state.player_id}"],
        weight=0.95,
        tags=["boss", "unique"],
    )
    return item
