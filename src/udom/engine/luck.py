"""Luck: tricks that now and then turn a dice roll around, and the creatures that have it.

A trick is plain data: a text and one of a few effects. A roll that already went well is never
touched. The dice of a trick are its own, so they don't shift any other roll.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine.rng import Rng, derive_seed

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

TRICKS_KEY = "luck_tricks"
USUAL_LUCK = 10
LUCKY_BONUS = 15  # What the condition `lucky` adds.
_BASE_PCT, MAX_PCT = 4, 40
MAX_TRICKS = 60  # By the AI, in one world.
MAX_TRICK_NAME, MAX_TRICK_TEXT = 32, 140

# What a roll can be for, as the AI reads it.
ROLLS: dict[str, str] = {
    "attack": "an attack that would have missed",
    "dodge": "an enemy's attack that would have hit",
    "damage": "how hard a blow lands",
    "armor": "how much of a blow the armor stops",
    "heal": "treating wounds",
    "skill": "a test of skill or wits",
    "find": "finding something useful",
    "lock": "opening a lock",
    "know": "recognizing an unknown thing",
}
EFFECTS: dict[str, str] = {
    "reroll": "the dice are thrown again",
    "flip": "the dice turn upside down, so the worst becomes the best",
    "mirror": "the number is read backwards, so 13 becomes 31",
    "add": "somebody nudges the dice a little",
    "double": "the number counts twice",
    "best": "the dice show the best possible number",
}


def _trick(name: str, effect: str, text: str, rolls: str = "") -> dict[str, Any]:
    return {"name": name, "effect": effect, "text": text, "rolls": rolls.split() or list(ROLLS)}


STOCK_TRICKS: tuple[dict[str, Any], ...] = (
    _trick("Loaded Die", "flip", "The die lands badly, thinks better of it, and rolls over "
           "for {name}."),
    _trick("Butterfly", "add", "A butterfly lands on the die of {name}. It tips."),
    _trick("Cocked Die", "reroll", "The die of {name} leans against a pebble. That doesn't count, "
           "roll again!"),
    _trick("Read Backwards", "mirror", "{name} reads the dice from the other side. Nobody "
           "objects."),
    _trick("Sleeve Die", "best", "A second die drops out of the sleeve of {name}. It shows a much "
           "better number."),
    _trick("Look Over There!", "reroll", "Something squeaks. Fate looks away, and {name} quickly "
           "rolls again."),
    _trick("Double Vision", "double", "Fate has had a drink and counts the dice of {name} twice."),
    _trick("Loose Cobble", "best", "{name} trips, and falls in exactly the right direction.",
           "attack dodge damage"),
    _trick("Sneeze", "flip", "{name} sneezes at the perfect moment.", "attack dodge"),
    _trick("Shoelace", "flip", "{name} bends down to tie a shoelace. Something whooshes overhead.",
           "dodge"),
    _trick("Lucky Coin", "best", "A coin in the breast pocket of {name} takes the worst of it.",
           "armor"),
    _trick("Old Nail", "double", "There was a rusty nail in just the right place. {name} didn't "
           "plan that.", "damage"),
    _trick("Wrong Bottle", "double", "{name} grabs the wrong bottle. It works far better.",
           "heal"),
    _trick("Talking in One's Sleep", "best", "{name} blurts out nonsense. It happens to be right.",
           "skill know"),
    _trick("Hole in the Pocket", "reroll", "The dead have holes in their pockets, and {name} looks "
           "where things fall.", "find"),
    _trick("Rust", "best", "The lock has been rusted through for years. {name} nods wisely.",
           "lock"),
)  # fmt: skip

LUCK_ITEMS: dict[str, dict[str, Any]] = {
    "luck_potion": {
        "id": "luck_potion", "name": "Four-Leaf Tonic", "glyph": "!", "color": "green",
        "category": "potion", "slot": None, "tags": ["consumable", "luck"],
        "stats": {"luck_gain": 1, "value": 150},
    },
    "luck_scroll": {
        "id": "luck_scroll", "name": "Scroll of Fortune", "glyph": "?", "color": "green",
        "category": "scroll", "slot": None, "tags": ["consumable", "scroll", "luck"],
        "stats": {"grant_status_lucky": 100, "value": 90},
    },
}  # fmt: skip
_POTION_PCT = 40  # Of the lucky creatures. The others carry a scroll.
LUCKY_PCT = 6  # Of the hostile creatures.
_LUCKY_NAME = "Lucky "
_LUCKY_XP = 1.5


@dataclass(frozen=True, slots=True)
class Bent:
    """A roll after luck had its say. ``text`` and ``note`` are empty if nothing happened."""

    value: int
    text: str = ""
    note: str = ""


def trick_pct(luck: float) -> int:
    """Return the chance in percent that a trick turns a bad roll around."""
    if luck <= 0:
        return 0
    return int(max(0, min(MAX_PCT, _BASE_PCT + luck - USUAL_LUCK)))


def _bend(effect: str, value: int, low: int, high: int, rng: Rng) -> int:
    """Apply ``effect`` to a roll of which more is better."""
    if effect == "reroll":
        return rng.randint(low, high)
    if effect == "flip":
        return low + high - value
    if effect == "mirror":
        return int(str(abs(value))[::-1])
    if effect == "add":
        return value + max(1, round((high - low) * 0.3))
    return value * 2 if effect == "double" else high


def bend_roll(
    dice: Any,
    luck: float,
    tricks: Sequence[Mapping[str, Any]],
    kind: str,
    value: int,
    low: int,
    high: int,
    name: str,
    *,
    wins: Callable[[int], bool] | None = None,
    low_is_good: bool = False,
    limit: int | None = None,
) -> Bent:
    """Maybe let a trick improve a roll of ``low``-``high``.

    ``wins`` says which numbers succeed: then only a failure becomes a success. ``limit`` is the
    highest result if that isn't ``high``. ``dice`` are only looked at, not rolled.
    """
    pct = trick_pct(luck)
    if not pct or (wins is not None and wins(value)):
        return Bent(value)
    rng = Rng(derive_seed(int(getattr(dice, "_state", 0)), f"luck:{kind}"))
    if rng.randint(1, 100) > pct:
        return Bent(value)
    top = high if limit is None else limit
    found: list[tuple[Mapping[str, Any], int]] = []
    for trick in tricks:
        if kind not in trick["rolls"]:
            continue
        good = low + high - value if low_is_good else value
        new = max(low, min(top, _bend(trick["effect"], good, low, high, rng)))
        new = low + high - new if low_is_good else new
        if wins(new) if wins is not None else new > value:
            found.append((trick, new))
    if not found:
        return Bent(value)
    trick, new = rng.choice(found)
    return Bent(
        new,
        f"{str(trick['text']).replace('{name}', name)}",
        f" [luck: {value}->{new} {trick['name']}]",
    )


def all_tricks(concept: Any) -> list[dict[str, Any]]:
    """Return the tricks of a world: the built-in ones and those that the AI made."""
    return [*STOCK_TRICKS, *made_tricks(concept)]


def made_tricks(concept: Any) -> list[dict[str, Any]]:
    """Return the tricks that the AI made for a world."""
    raw = concept.get(TRICKS_KEY) if isinstance(concept, Mapping) else None
    return clean_tricks(raw)[:MAX_TRICKS] if isinstance(raw, list) else []


def clean_tricks(raw: Any, taken: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Return the valid tricks in an answer of the AI, each name once."""
    from udom.rules.content import _text

    names = {n.casefold() for n in (*taken, *(t["name"] for t in STOCK_TRICKS))}
    out: list[dict[str, Any]] = []
    for entry in raw if isinstance(raw, list) else ():
        if not isinstance(entry, Mapping):
            continue
        name, text = _text(entry.get("name"), 200), _text(entry.get("text"), 400)
        rolls = entry.get("rolls")
        fits = [r for r in ROLLS if isinstance(rolls, list) and r in rolls]
        plain = text.replace("{name}", "")
        if (
            not 2 <= len(name) <= MAX_TRICK_NAME
            or name.casefold() in names
            or not 10 <= len(text) <= MAX_TRICK_TEXT
            or any(c in "{}[]" for c in plain + name)
            or entry.get("effect") not in EFFECTS
            or not fits
        ):
            continue
        names.add(name.casefold())
        out.append({"name": name, "text": text, "effect": entry["effect"], "rolls": fits})
    return out


def luck_of(actor: Entity, state: GameState) -> float:
    """Return the luck of somebody with their gear and condition, or 0 without this attribute."""
    from udom.engine.skills import gear_attr_bonuses

    if "luck" not in actor.stats:
        return 0.0
    gear = gear_attr_bonuses(actor.equipment, state.entities)["luck"]
    return float(actor.stats["luck"]) + gear + LUCKY_BONUS * ("lucky" in actor.statuses)


def hero_roll(
    state: GameState, dice: Any, kind: str, value: int, *, wins: Callable[[int], bool],
    low_is_good: bool = False,
) -> Bent:
    """Maybe turn a failed d100 roll of the hero around, and tell so in the log."""
    hero = state.player()
    bent = bend_roll(
        dice, luck_of(hero, state), all_tricks(state.world_concept), kind, value, 1, 100,
        hero.name, wins=wins, low_is_good=low_is_good,
    )
    if bent.text:
        state.add_message(bent.text, "important")
    return bent


def settle_luck(state: GameState) -> None:
    """Give a hero from before there was luck the usual amount."""
    state.player().stats.setdefault("luck", float(USUAL_LUCK))


# --- Lucky creatures ----------------------------------------------------------------------


def scatter_luck(
    state: GameState, actors: Iterable[Entity], rules_def: Mapping[str, Any]
) -> None:
    """Make a few of these new creatures lucky. Asking twice about one changes nothing."""
    names = {t["id"]: t["name"] for t in rules_def.get("monster_templates", ())}
    for actor in actors:
        if (
            actor.faction != "hostile"
            or actor.tags & {"boss", "lucky"}
            or actor.state.get("boss")
            or names.get(actor.template_id) != actor.name
        ):
            continue
        rng = Rng(derive_seed(state.seed, f"lucky:{actor.id}"))
        if rng.randint(1, 100) <= LUCKY_PCT:
            _make_lucky(actor, rng)


def _make_lucky(actor: Entity, rng: Rng) -> None:
    actor.name = _LUCKY_NAME + actor.name
    actor.tags.add("lucky")
    danger = int(actor.stats.get("danger", 1))
    actor.stats["luck"] = float(min(40, 20 + danger + rng.randint(0, 5)))
    actor.stats["xp_value"] = float(round(actor.stats.get("xp_value", 10) * _LUCKY_XP))
    carries = "luck_potion" if rng.randint(1, 100) <= _POTION_PCT else "luck_scroll"
    actor.state["carries"] = carries


def drop_luck(state: GameState, victim: Entity) -> Entity | None:
    """Leave the luck that a lucky creature carried where it fell."""
    from udom.gen.fallback._common import spawn_entity_from_template

    tpl = LUCK_ITEMS.get(str(victim.state.get("carries") or ""))
    if tpl is None or victim.pos is None:
        return None
    return spawn_entity_from_template(state.entities, "item", tpl, *victim.pos)
