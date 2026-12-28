"""What the dead leave behind, gold on the floor, and containers in dungeons."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from udom.engine.entities import Entity
from udom.engine.rng import Rng, derive_seed
from udom.rules.content import stat_name

if TYPE_CHECKING:
    from udom.engine.game import GameState
    from udom.engine.level import Level

_DROP_CHANCE = 45  # Percent of killed creatures that leave an item.
# The dearest item a creature or container of danger ``d`` holds: base + d * step.
_VALUE_BASE, _VALUE_STEP = 30, 25

# How often each category of item turns up, by who carried it.
_ANYTHING = {
    "food": 18,
    "drink": 18,
    "potion": 20,
    "weapon": 14,
    "armor": 11,
    "shield": 5,
    "missile": 7,
    "scroll": 7,
    "ring": 2,
    "amulet": 2,
}
_BEAST = {"food": 50, "drink": 30, "potion": 8, "missile": 6, "ring": 3, "amulet": 3}
_GRAVE = {
    "drink": 15,
    "weapon": 27,
    "armor": 20,
    "shield": 8,
    "scroll": 12,
    "ring": 9,
    "amulet": 9,
}
_BEAST_TAGS = frozenset({"beast", "vermin", "insect", "plant"})
_GRAVE_TAGS = frozenset({"undead", "construct"})

_SMALL = (("Crate", "brown"), ("Barrel", "brown"), ("Chest", "yellow"))
_GLYPH = "&"


def _affordable(templates: list[dict[str, Any]], danger: int) -> list[dict[str, Any]]:
    top = _VALUE_BASE + _VALUE_STEP * max(1, danger)
    return [t for t in templates if float(t.get("stats", {}).get("value", 0)) <= top]


def roll_item(
    rules_def: dict[str, Any], rng: Rng, danger: int, weights: dict[str, int] | None = None
) -> dict[str, Any] | None:
    """Pick an item template that suits ``danger``, by category first."""
    by_category: dict[str, list[dict[str, Any]]] = {}
    for tpl in _affordable(list(rules_def.get("item_templates", ())), danger):
        by_category.setdefault(str(tpl.get("category", "")), []).append(tpl)
    odds = {c: w for c, w in (weights or _ANYTHING).items() if c in by_category}
    if not odds:
        return None
    roll = rng.randint(1, sum(odds.values()))
    for category, weight in odds.items():
        roll -= weight
        if roll <= 0:
            return rng.choice(by_category[category])
    return None


def _drop(state: GameState, tpl: dict[str, Any], pos: tuple[str, int, int]) -> Entity:
    from udom.gen.fallback._common import spawn_entity_from_template

    return spawn_entity_from_template(state.entities, "item", tpl, *pos)


def _weights_for(victim: Entity) -> dict[str, int]:
    if victim.tags & _BEAST_TAGS:
        return _BEAST
    if victim.tags & _GRAVE_TAGS:
        return _GRAVE
    return _ANYTHING


def _divine_luck(state: GameState) -> tuple[int, int, str]:
    """Return ``(loot_luck, danger_shift, label)`` from the hero's active divine state."""
    player = state.entities.get(state.player_id)
    div = (player.state.get("divine") if player is not None else None) or {}
    if not isinstance(div, dict):
        return 0, 0, ""
    luck = int(div.get("loot_luck", 0) or 0)
    if luck == 0:
        return 0, 0, ""
    shift = 2 if luck >= 35 else (1 if luck >= 20 else (-1 if luck <= -15 else 0))
    lbl = (
        str(div.get("favor_short", "god"))
        if luck > 0
        else str(div.get("wrath_short", "god"))
    )
    return luck, shift, lbl


def drop_loot(
    state: GameState, victim: Entity, rules_def: dict[str, Any], *, gold: int = 0
) -> list[Entity]:
    """Leave gold, and sometimes an item, where ``victim`` fell. A boss always has an item."""
    if victim.pos is None:
        return []
    rng = Rng(derive_seed(state.seed, f"loot:{victim.id}"))
    luck, danger_shift, luck_god = _divine_luck(state)
    chance = max(15, min(85, _DROP_CHANCE + luck // 2))
    dropped: list[Entity] = []
    is_boss = bool(victim.state.get("boss"))
    d100 = 0 if is_boss else rng.randint(1, 100)
    if is_boss or d100 <= chance:
        danger = max(1, int(victim.stats.get("danger", 1)) + danger_shift)
        tpl = roll_item(rules_def, rng, danger, _weights_for(victim))
        if tpl is not None:
            dropped.append(_drop(state, tpl, victim.pos))
    luck_tag = f" {luck // 2:+d}% {luck_god}" if luck else ""
    tier_tag = f" tier{danger_shift:+d}" if danger_shift else ""
    outcome = dropped[0].name if dropped else "none"
    if is_boss:
        state.add_message(
            f"Loot roll ({victim.name}): boss drop{luck_tag}{tier_tag} -> {outcome}",
            importance="math",
        )
    else:
        cmp_op = "<=" if d100 <= chance else ">"
        state.add_message(
            f"Loot roll ({victim.name}): d100 {d100}{cmp_op}{chance}%"
            f" (base {_DROP_CHANCE}%{luck_tag}{tier_tag}) -> {outcome}",
            importance="math",
        )
    names = [item.name for item in dropped]
    if gold > 0:
        dropped.append(drop_gold(state, gold, victim.pos, rules_def))
        names.append(dropped[-1].name)
    if names:
        state.add_message(f"{victim.name} drops {' and '.join(names)}.")
    return dropped


def drop_gold(
    state: GameState, amount: int, pos: tuple[str, int, int], rules_def: dict[str, Any]
) -> Entity:
    """Put a pile of money on the floor."""
    return state.entities.create(
        "item",
        f"{amount} {stat_name(rules_def, 'gold').lower()}",
        "$",
        "yellow",
        pos=pos,
        tags={"gold"},
        stats={"gold_amount": float(amount), "value": float(amount)},
    )


def take_from_floor(state: GameState, rules_def: dict[str, Any]) -> None:
    """Open the containers and collect the money on the hero's tile."""
    player = state.player()
    if player.pos is None:
        return
    for item in state.entities.at(*player.pos, kind="item"):
        if is_container(item):
            _open(state, item, rules_def)
        elif item.stats.get("gold_amount"):
            amount = int(item.stats["gold_amount"])
            _add_gold(state, amount)
            state.entities.remove(item.id)
            state.add_message(f"You pick up {amount} {stat_name(rules_def, 'gold').lower()}.")


def _add_gold(state: GameState, amount: int) -> None:
    stats = state.player().stats
    stats["gold"] = float(stats.get("gold", 0)) + amount


# --- Containers ---------------------------------------------------------------------------


def is_container(item: Entity) -> bool:
    """Tell whether an item on the floor is a chest, crate or barrel."""
    return "container" in item.tags


def place_containers(
    state: GameState,
    level: Level,
    rules_def: dict[str, Any],
    *,
    beside: tuple[int, int] | None = None,
) -> None:
    """Put one to three containers on a new floor, and the main chest next to ``beside``."""
    from udom.engine.needs import free_tiles

    rng = Rng(derive_seed(state.seed, f"{level.id}:containers"))
    tiles = free_tiles(state, level, rules_def)

    def _put(name: str, color: str, x: int, y: int, *, main: bool = False) -> None:
        state.entities.create(
            "item",
            name,
            _GLYPH,
            color,
            pos=(level.id, x, y),
            tags={"container"},
            state={"danger": level.danger, "main": main},
        )

    if beside is not None and tiles:
        bx, by = beside
        near = min(tiles, key=lambda t: (max(abs(t[0] - bx), abs(t[1] - by)), t))
        tiles.remove(near)
        _put("Treasure Chest", "magenta", *near, main=True)
    for _ in range(rng.randint(1, 3)):
        if tiles:
            _put(*rng.choice(_SMALL), *tiles.pop(rng.randrange(len(tiles))))


def _open(state: GameState, box: Entity, rules_def: dict[str, Any]) -> None:
    """Take the gold out of a container and spread its items on the floor below it."""
    assert box.pos is not None
    rng = Rng(derive_seed(state.seed, f"container:{box.id}"))
    luck, danger_shift, luck_god = _divine_luck(state)
    danger = max(1, int(box.state.get("danger", 1)))
    main = bool(box.state.get("main"))
    gold = danger * (rng.randint(35, 50) if main else rng.randint(3, 8))
    count = 3 if main else rng.randint(0, 2)
    eff_danger = max(1, danger + (4 if main else 0) + danger_shift)
    # The main chest holds better things than the floor around it.
    found = [roll_item(rules_def, rng, eff_danger) for _ in range(count)]
    items = [_drop(state, tpl, box.pos) for tpl in found if tpl is not None]
    if luck:
        state.add_message(
            f"Container luck ({box.name}): {luck:+d} {luck_god}, "
            f"danger {danger + (4 if main else 0)}->{eff_danger}",
            importance="math",
        )
    _add_gold(state, gold)
    state.entities.remove(box.id)
    names = ", ".join([f"{gold} {stat_name(rules_def, 'gold').lower()}", *(i.name for i in items)])
    state.add_message(
        f"You open the {box.name.lower()} and find {names}.", "important" if main else "normal"
    )
