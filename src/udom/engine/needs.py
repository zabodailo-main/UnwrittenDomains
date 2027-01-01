"""Food, water and sleep: three 0-100 meters that run down as the hero acts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine import feats
from udom.engine.actions import _is_hostile, handle_post_effects
from udom.engine.cues import cue
from udom.engine.entities import Entity
from udom.engine.items import FOOD_VALUES, drink_value, food_value
from udom.engine.ops import apply_ops
from udom.engine.skills import skill_ranks
from udom.rules.gifts import gift

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.rules.client import RulesInterface

FULL = 100.0
SKIN_SIPS = 3
SIP_VALUE = 35.0
LOW, CRITICAL = 30.0, 10.0
# Asleep, the body needs half as much food and water.
_SLEEP_THRIFT = 0.5
_SLEEP_GAIN = 0.5
_SLEEP_HEAL_EVERY = 5
HARM_EVERY = 4
_TOO_AWAKE = 90.0
_USEFUL_DRINK = 70.0


@dataclass(frozen=True)
class Need:
    """One meter: how many turns it lasts, and what the hero is told as it runs out."""

    id: str
    label: str
    lasts: int
    low: str
    critical: str
    empty: str
    death: str = ""


NEEDS: tuple[Need, ...] = (
    Need(
        "food",
        "Food",
        1200,
        "You are hungry. Eat something soon (q).",
        "You are starving, and it makes you weak.",
        "You are dying of hunger!",
        "Starved to death",
    ),
    Need(
        "water",
        "Water",
        900,
        "You are thirsty. Drink something soon (q).",
        "You are parched, and it makes you weak.",
        "You are dying of thirst!",
        "Died of thirst",
    ),
    Need(
        "sleep",
        "Sleep",
        1800,
        "You are getting tired.",
        "You can barely keep your eyes open, and it makes you weak.",
        "You are asleep on your feet!",
    ),
)


def levels(player: Entity) -> dict[str, float]:
    """Return the three meters. Heroes from older saves start with full ones."""
    raw = player.state.get("needs")
    known = raw if isinstance(raw, dict) else {}
    return {n.id: max(0.0, min(FULL, float(known.get(n.id, FULL)))) for n in NEEDS}


def tier(value: float) -> int:
    """Return 0 (fine), 1 (low), 2 (critical) or 3 (empty)."""
    if value <= 0:
        return 3
    return 2 if value <= CRITICAL else int(value <= LOW)


def _change(player: Entity, **amounts: float) -> dict[str, float]:
    now = levels(player)
    for key, amount in amounts.items():
        now[key] = max(0.0, min(FULL, now[key] + amount))
    player.state["needs"] = {k: round(v, 4) for k, v in now.items()}
    return now


def sips(player: Entity) -> int:
    """Return how many drinks are left in the waterskin every hero carries."""
    return max(0, min(SKIN_SIPS, int(player.state.get("waterskin", SKIN_SIPS))))


def tick_needs(state: GameState, rules: RulesInterface, *, asleep: bool = False) -> None:
    """Run the meters down by one turn, warn about low ones, and apply their harm."""
    player = state.player()
    if state.god_mode or not state.alive:
        return
    before = levels(player)
    use = {n.id: -FULL / n.lasts * (_SLEEP_THRIFT if asleep else 1.0) for n in NEEDS}
    surv = skill_ranks(player.state, equipment=player.equipment, store=state.entities)["survival"]
    thrift = max(0.20, 1.0 - 0.04 * surv) * (1.0 - min(90, gift(state, "thrift")) / 100)
    use = {nid: v if nid == "sleep" else v * thrift for nid, v in use.items()}
    if asleep:
        use["sleep"] = _SLEEP_GAIN
    now = _change(player, **use)
    for need in NEEDS:
        worse = tier(now[need.id])
        if worse > tier(before[need.id]):
            state.add_message(
                (need.low, need.critical, need.empty)[worse - 1],
                "important",
                tag=("need" if worse >= 2 else ""),
            )

    rdef = rules.define()
    if any(tier(v) >= 2 for v in now.values()) and any(
        s["id"] == "weakened" for s in rdef.get("statuses", ())
    ):
        weak = player.statuses.setdefault("weakened", {})
        weak["turns_left"] = max(2, int(weak.get("turns_left", 0)))
    if state.turn % HARM_EVERY:
        return
    for need in NEEDS:
        if need.death and now[need.id] <= 0 and state.alive:
            hurt = {"op": "damage", "target": player.id, "amount": 1.0, "kind": need.id}
            apply_ops(state, [hurt], rdef)
            handle_post_effects(state, rules, None, [player.id], cause=need.death)


def consume(state: GameState, item: Entity) -> None:
    """Fill the meters from something the hero has just eaten or drunk."""
    player = state.player()
    food, water = food_value(item), drink_value(item)
    if not food and not water:
        return
    before = levels(player)
    full = feats.feasts(state)
    now = _change(player, food=FULL if full else food, water=FULL if full else water)
    gains = [
        f"{n.label} {before[n.id]:.0f}->{now[n.id]:.0f}"
        for n in NEEDS
        if round(before[n.id]) != round(now[n.id])
    ]
    if gains:
        state.add_message(f"{item.name}: {', '.join(gains)}.")


def water_tiles(rules_def: dict[str, Any]) -> dict[str, str]:
    """Return the names of the terrain the hero can drink from, by id.

    A themed name such as "Quicksilver Canal" doesn't sound drinkable, so it is explained.
    """
    names = {
        t["id"]: str(t.get("name", "Water"))
        for t in rules_def.get("terrain", ())
        if "water" in t.get("tags", ())
    }
    return {i: n if "water" in n.lower() else f"{n} (water)" for i, n in names.items()}


def water_beside(state: GameState, rules_def: dict[str, Any]) -> str:
    """Return the name of the water next to the hero, or an empty string."""
    player = state.player()
    if player.pos is None:
        return ""
    _, px, py = player.pos
    level, wet = state.current_level(), water_tiles(rules_def)
    around = [(px + dx, py + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    tiles = (level.tile_at(x, y) for x, y in around if level.in_bounds(x, y))
    return next((wet[t] for t in tiles if t in wet), "")


def drink_label(state: GameState, rules_def: dict[str, Any]) -> str:
    """Describe what ``drink`` would do now, for the list of usable things."""
    beside, left = water_beside(state, rules_def), sips(state.player())
    if beside:
        return f"{beside} beside you: drink and refill your waterskin ({left}/{SKIN_SIPS})"
    if left:
        return f"Waterskin: {left}/{SKIN_SIPS} drinks, +{SIP_VALUE:.0f} Water"
    return "Waterskin: empty, refill it next to water"


def where_to_refill(state: GameState, rules_def: dict[str, Any]) -> str:
    """Point to the nearest water the hero has seen on this level."""
    _, px, py = state.player().pos or ("", 0, 0)
    level, wet = state.current_level(), water_tiles(rules_def)
    known = [
        (max(abs(x - px), abs(y - py)), x, y)
        for y in range(level.height)
        for x in range(level.width)
        if level.tile_at(x, y) in wet and level.is_remembered(x, y)
    ]
    if not known:
        return "Refill it next to water: new dungeon floors have a spring in a wall, towns a well."
    steps, x, y = min(known)
    # Name a compass point only if it is a real part of the way.
    north_south = "" if abs(y - py) * 2 < steps else "north" if y < py else "south"
    east_west = "" if abs(x - px) * 2 < steps else "west" if x < px else "east"
    name = wet[level.tile_at(x, y)]
    return f"Refill it at the {name}, about {steps} steps {north_south}{east_west}."


def notice_water(state: GameState, rules_def: dict[str, Any]) -> None:
    """Tell the hero once per visit to the water's edge that it can be drunk."""
    player = state.player()
    beside = water_beside(state, rules_def)
    if not beside:
        player.state.pop("by_water", None)
    elif not player.state.get("by_water"):
        player.state["by_water"] = True
        if wants_water(state):
            state.add_message(f"{beside} is beside you: j to drink and refill your waterskin.")


def wants_water(state: GameState) -> bool:
    """Tell whether a drink from water next to the hero is worth a turn."""
    player = state.player()
    return sips(player) < SKIN_SIPS or levels(player)["water"] <= _USEFUL_DRINK


def drink(state: GameState, rules: RulesInterface) -> bool:
    """Drink from water next to the hero and refill the waterskin, or sip from the skin."""
    player = state.player()
    if player.pos is None:
        return False
    rdef = rules.define()
    near = water_beside(state, rdef)
    thirst = levels(player)["water"]
    left = sips(player)
    if near:
        if thirst > FULL - 1 and left == SKIN_SIPS:
            state.add_message("You aren't thirsty, and your waterskin is full.")
            return False
        _change(player, water=FULL)
        player.state["waterskin"] = SKIN_SIPS
        state.add_message("You drink your fill and top up your waterskin.")
        cue(state, "drink")
        return True
    if left == 0:
        state.add_message(f"Your waterskin is empty. {where_to_refill(state, rdef)}")
        return False
    if thirst > _TOO_AWAKE:
        state.add_message("You aren't thirsty.")
        return False
    now = _change(player, water=SIP_VALUE)
    cue(state, "drink")
    player.state["waterskin"] = left - 1
    state.add_message(
        f"You drink from your waterskin ({left - 1}/{SKIN_SIPS} left). "
        f"Water {thirst:.0f}->{now['water']:.0f}."
    )
    return True


def threats(state: GameState) -> list[Entity]:
    """Return the enemies in sight."""
    player = state.player()
    level = state.current_level()
    return [
        e
        for e in state.entities.actors_on(level.id)
        if e.pos is not None
        and (e.pos[1], e.pos[2]) in level.visible
        and _is_hostile(player, e)
    ]


def sleep(
    state: GameState,
    rules: RulesInterface,
    pass_turn: Callable[[], None],
    keep_on: Callable[[], bool],
) -> None:
    """Sleep until rested. An enemy, a wound, or ``keep_on`` returning ``False`` wakes the hero.

    ``pass_turn`` runs one turn of the world, including ``tick_needs(asleep=True)``.
    """
    near = threats(state)
    if near:
        state.add_message(f"You can't sleep with the {near[0].name} so close.")
        return
    if levels(state.player())["sleep"] > _TOO_AWAKE:
        state.add_message("You aren't tired.")
        return
    life = str(rules.define().get("life_stat", "hp"))
    start = state.turn
    needs = levels(state.player())
    why = "You wake up rested"
    while levels(state.player())["sleep"] < FULL:
        if not keep_on():
            why = "You get up early"
            break
        before = float(state.player().stats.get(life, 0.0))
        pass_turn()
        if not state.alive:
            return
        player = state.player()
        if float(player.stats.get(life, 0.0)) < before:
            why = "Pain wakes you"
            break
        near = threats(state)
        if near:
            why = f"You wake with a start: {near[0].name}"
            break
        now = levels(player)
        if any(now[k] <= CRITICAL < needs[k] for k in ("food", "water")):
            why = "Hunger or thirst wakes you"
            break
        if state.turn % _SLEEP_HEAL_EVERY == 0:
            heal = {"op": "heal", "target": player.id, "amount": 1.0, "stat": life}
            apply_ops(state, [heal], rules.define())
    rested = levels(state.player())["sleep"]
    state.add_message(
        f"{why} after {state.turn - start} turns (sleep {rested:.0f}).", "important"
    )


def free_tiles(
    state: GameState, level: Any, rules_def: dict[str, Any]
) -> list[tuple[int, int]]:
    """Return the walkable tiles of a level with nothing on them."""
    terrain = {t["id"]: t for t in rules_def.get("terrain", ())}
    taken = {(e.pos[1], e.pos[2]) for e in state.entities.on_level(level.id) if e.pos}
    taken |= {(int(e["pos"][0]), int(e["pos"][1])) for e in level.exits}
    return [
        (x, y)
        for y in range(1, level.height - 1)
        for x in range(1, level.width - 1)
        if (x, y) not in taken and _plain(terrain.get(level.tile_at(x, y), {}))
    ]


def _plain(tdef: dict[str, Any]) -> bool:
    return bool(tdef.get("passable")) and not tdef.get("on_enter")


def add_provisions(
    state: GameState,
    level: Any,
    rules_def: dict[str, Any],
    *,
    food: int = 1,
    spring: bool = True,
) -> None:
    """Put food on a new level, and a spring in one of its walls."""
    from udom.engine.rng import Rng, derive_seed
    from udom.gen.fallback._common import spawn_entity_from_template

    rng = Rng(derive_seed(state.seed, f"{level.id}:provisions"))
    terrain = {t["id"]: t for t in rules_def.get("terrain", ())}
    inner = [(x, y) for y in range(1, level.height - 1) for x in range(1, level.width - 1)]
    open_tiles = free_tiles(state, level, rules_def)
    foods = [t for t in rules_def.get("item_templates", ()) if t["id"] in FOOD_VALUES] or [
        t for t in rules_def.get("item_templates", ()) if "food" in t.get("tags", ())
    ]
    for _ in range(food if foods else 0):
        if not open_tiles:
            break
        x, y = open_tiles.pop(rng.randrange(len(open_tiles)))
        spawn_entity_from_template(state.entities, "item", rng.choice(foods), level.id, x, y)
    water = next((i for i, t in terrain.items() if "water" in t.get("tags", ())), None)
    if not spring or water is None:
        return
    # A wall tile next to one floor tile: reachable, and it never blocks the way.
    walls = [
        (x, y)
        for x, y in inner
        if not terrain.get(level.tile_at(x, y), {}).get("passable")
        and level.exit_at(x, y) is None
        and sum(
            _plain(terrain.get(level.tile_at(x + dx, y + dy), {}))
            for dx, dy in ((0, 1), (1, 0), (0, -1), (-1, 0))
        )
        == 1
    ]
    if walls:
        x, y = rng.choice(walls)
        level.set_tile(x, y, water)
