"""Pinnacles: the wild bonus for the rank after mastery, drawn once for each world.

A bonus is far beyond what ranks give, but it suits its skill. Everyone in a world finds the
same ones, until a unique item on an altar shuffles them.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine.rng import Rng, derive_seed

if TYPE_CHECKING:
    from udom.engine.game import GameState

PINNACLE_KEY = "pinnacles"  # Where a world keeps its bonuses, and a hero those in force.
SHUFFLES_KEY = "pinnacle_shuffles"
_STOCK_WORLD = "The Old Law"
_DRAWS = 50


@dataclass(frozen=True)
class Boon:
    """One bonus: its name, how much it can give, the words for it, and the skills it suits."""

    title: str
    low: int
    high: int
    words: str
    kin: frozenset[str]


def _boon(title: str, low: int, high: int, words: str, kin: str) -> Boon:
    return Boon(title, low, high, words, frozenset(kin.split()))


BOONS: dict[str, Boon] = {
    "str": _boon("Giant's Blood", 8, 14, "+{} {stat}", "melee big_guns athletics"),
    "dex": _boon("Cat's Nerves", 8, 14, "+{} {stat}",
                 "small_guns stealth lockpicking athletics"),
    "con": _boon("Heart of Oak", 8, 14, "+{} {stat}", "endurance survival"),
    "int": _boon("Borrowed Brain", 8, 14, "+{} {stat}", "lore appraisal reading"),
    "wil": _boon("Iron Will", 8, 14, "+{} {stat}", "survival perception"),
    "cha": _boon("Golden Tongue", 8, 14, "+{} {stat}", "persuasion"),
    "luck": _boon("Born Under a Star", 10, 16, "+{} {stat}", "scavenging lockpicking appraisal"),
    "hp_max": _boon("Second Body", 50, 100, "+{} {stat}", "endurance first_aid survival"),
    "pp_max": _boon("Bottomless Well", 30, 60, "+{} {stat}", "lore reading"),
    "armor": _boon("Skin of Stone", 6, 10, "+{} Armor", "endurance"),
    "defense": _boon("Never Quite There", 8, 14, "+{} Defense", "stealth athletics"),
    "to_hit": _boon("Guided Hand", 8, 14, "+{} Hit",
                    "melee small_guns big_guns perception lockpicking"),
    "dmg": _boon("Fists of Thunder", 8, 14, "+{} damage", "melee small_guns big_guns"),
    "crit": _boon("Killer's Instinct", 3, 5, "critical hits on {} more numbers of the d20",
                  "melee small_guns big_guns stealth perception"),
    "spell_power": _boon("Living Storm", 15, 25, "+{} ability power", "lore"),
    "speed": _boon("Borrowed Time", 30, 60, "+{} Speed", "athletics stealth"),
    "price_pct": _boon("Merchants' Darling", 30, 50, "prices {}% lower", "persuasion appraisal"),
    "regen": _boon("Troll's Flesh", 1, 3, "{} HP back every turn",
                   "survival first_aid endurance"),
    "sight": _boon("Eagle's Eyes", 4, 8, "you see {} tiles farther", "perception scavenging"),
    "thrift": _boon("Camel's Stomach", 50, 80, "hunger and thirst grow {}% slower",
                    "survival scavenging"),
    "insight": _boon("Voices in the Head", 40, 60, "+{}% chance to recognize unknown things",
                     "appraisal reading perception"),
    "xp_pct": _boon("Old Soul", 50, 100, "+{}% experience from kills", "reading lore"),
    "last_breath": _boon("Spare Life", 1, 1, "once in 1000 turns you survive a deadly blow",
                         "endurance first_aid survival"),
}  # fmt: skip
# These change the hero's own numbers. The rules ask for all others when they need them.
_OWN_STATS = ("str", "dex", "con", "int", "wil", "cha", "luck", "hp_max", "pp_max")


def draw_boons(seed: int, skills: Collection[str]) -> dict[str, dict[str, Any]]:
    """Choose a bonus that suits each skill, and no bonus twice."""
    rng = Rng(seed)
    drawn: dict[str, dict[str, Any]] = {}
    for _ in range(_DRAWS):
        drawn = _draw_once(rng, skills)
        if len({boon["key"] for boon in drawn.values()}) == len(drawn):
            break
    return drawn


def _draw_once(rng: Rng, skills: Collection[str]) -> dict[str, dict[str, Any]]:
    waiting = sorted(skills)
    rng.shuffle(waiting)
    left = list(BOONS)
    drawn: dict[str, dict[str, Any]] = {}
    while waiting:
        # Who has the least choice comes first. Even so, two can be left with the same bonus.
        skill = min(waiting, key=lambda s: sum(s in BOONS[k].kin for k in left))
        waiting.remove(skill)
        pool = [k for k in left if skill in BOONS[k].kin]
        key = str(rng.choice(pool or [k for k, b in BOONS.items() if skill in b.kin]))
        if key in left:
            left.remove(key)
        drawn[skill] = {"key": key, "amount": rng.randint(BOONS[key].low, BOONS[key].high)}
    return drawn


def _is_boon(raw: Any) -> bool:
    return (
        isinstance(raw, Mapping)
        and raw.get("key") in BOONS
        and isinstance(raw.get("amount"), int)
        and 0 < raw["amount"] <= BOONS[raw["key"]].high
    )


def world_boons(world_concept: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Return the bonus of each skill in this world."""
    found = (world_concept or {}).get(PINNACLE_KEY)
    if not isinstance(found, Mapping):
        return {}
    return {str(s): dict(b) for s, b in found.items() if _is_boon(b)}


def _seed(state: GameState, shuffles: int) -> int:
    # Heroes of one world share its name, but games without a world of their own do not.
    own = state.seed if state.world_name == _STOCK_WORLD else 0
    return derive_seed(own, f"pinnacles:{state.world_name}:{shuffles}")


def settle_pinnacles(state: GameState) -> None:
    """Draw the world's bonuses if it has none yet, and give the hero those that are reached."""
    from udom.engine.skills import SKILLS

    concept = state.world_concept
    boons = world_boons(concept)
    if any(skill not in BOONS[b["key"]].kin for skill, b in boons.items()):
        boons = {}  # From before D-224, when the bonuses had nothing to do with the skills.
    missing = {s.id for s in SKILLS} - set(boons)
    if missing:
        drawn = draw_boons(_seed(state, int(concept.get(SHUFFLES_KEY, 0) or 0)), missing)
        concept[PINNACLE_KEY] = {**boons, **drawn}
    sync_pinnacles(state)


def sync_pinnacles(state: GameState) -> None:
    """Make the hero's bonuses match the skills at their pinnacle."""
    from udom.engine.skills import PINNACLE_RANK

    player = state.entities.get(state.player_id)
    if player is None:
        return
    trained = player.state.get("skills")
    trained = trained if isinstance(trained, Mapping) else {}
    old = {s: b for s, b in (player.state.get(PINNACLE_KEY) or {}).items() if _is_boon(b)}
    new = {
        skill: boon
        for skill, boon in world_boons(state.world_concept).items()
        if int(trained.get(skill, 0) or 0) >= PINNACLE_RANK
    }
    if new == old:
        return
    for stat in _OWN_STATS:
        change = _total(new, stat) - _total(old, stat)
        if not change or stat not in player.stats:
            continue
        player.stats[stat] = max(1.0, float(player.stats[stat]) + change)
        if stat.endswith("_max"):
            now = stat.removesuffix("_max")
            value = float(player.stats.get(now, 0)) + max(0, change)
            player.stats[now] = min(player.stats[stat], value)
    if new:
        player.state[PINNACLE_KEY] = new
    else:
        player.state.pop(PINNACLE_KEY, None)


def _total(boons: Mapping[str, Any], key: str) -> int:
    return sum(int(b["amount"]) for b in boons.values() if b["key"] == key)


def pinnacle(actor_state: Mapping[str, Any], key: str) -> int:
    """Return how much of a bonus an actor has from skills at their pinnacle."""
    boons = actor_state.get(PINNACLE_KEY)
    return _total(boons, key) if boons else 0


def describe_boon(boon: Mapping[str, Any], rules_def: Mapping[str, Any]) -> str:
    """Return a bonus in a few plain words, such as ``Giant's Blood: +12 Strength``."""
    from udom.rules.content import stat_name

    about = BOONS[str(boon["key"])]
    amount = int(boon["amount"])
    stat = stat_name(dict(rules_def), str(boon["key"]))
    return f"{about.title}: {about.words.format(amount, stat=stat)}"


def shuffle_pinnacles(state: GameState, rules_def: Mapping[str, Any]) -> None:
    """Draw new bonuses for the whole world, and change those that the hero has."""
    from udom.engine.skills import SKILLS, collect_available_skills, study_pack

    concept = state.world_concept
    shuffles = int(concept.get(SHUFFLES_KEY, 0) or 0) + 1
    concept[SHUFFLES_KEY] = shuffles
    concept[PINNACLE_KEY] = draw_boons(_seed(state, shuffles), [s.id for s in SKILLS])
    sync_pinnacles(state)
    state.add_message("The world shudders. Every PINNACLE gives something else now!", "important")
    names = {s["id"]: s["name"] for s in collect_available_skills(rules_def, concept)}
    for skill, boon in sorted((state.player().state.get(PINNACLE_KEY) or {}).items()):
        state.add_message(
            f"PINNACLE of {names[skill]} is now {describe_boon(boon, rules_def)}.", "important"
        )
    study_pack(state, rules_def)
