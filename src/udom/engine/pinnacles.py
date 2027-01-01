"""Pinnacles: the wild bonus for the rank after mastery, drawn once for each world.

A bonus is far beyond what ranks give, but it suits its skill. Most are feats: something that may
happen while the skill is used (see ``feats``). The others are always in force. Everyone in a
world finds the same ones, until a unique item on an altar shuffles them.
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
_FEAT_PCT = 75  # How often a skill gets a feat instead of a bonus that is always in force.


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
                     "reading perception"),
    "xp_pct": _boon("Old Soul", 50, 100, "+{}% experience from kills", "reading lore"),
    "last_breath": _boon("Spare Life", 1, 1, "once in 1000 turns you survive a deadly blow",
                         "endurance first_aid survival"),
}  # fmt: skip
# What may happen while a skill is used. The amount is the chance in percent.
FEATS: dict[str, Boon] = {
    "behead": _boon("Off With Its Head", 6, 12, "{}% of your blows kill at once (bosses: x3)",
                    "melee"),
    "whirlwind": _boon("Whirlwind", 25, 40, "{}% of your blows hit everyone around you", "melee"),
    "red_thirst": _boon("Red Thirst", 25, 40, "{}% of your blows heal you by half the damage",
                        "melee"),
    "headshot": _boon("Between the Eyes", 6, 12, "{}% of your shots kill at once (bosses: x3)",
                      "small_guns"),
    "ricochet": _boon("Ricochet", 30, 50, "{}% of your shots fly on and hit a second enemy",
                      "small_guns"),
    "pinned": _boon("Nailed Down", 25, 40, "{}% of your shots cost the enemy its next 3 turns",
                    "small_guns"),
    "explosion": _boon("Big Boom", 30, 50, "{}% of your shots also hurt all who stand around",
                       "big_guns"),
    "overkill": _boon("Overkill", 15, 25, "{}% of your shots do triple damage", "big_guns"),
    "shockwave": _boon("Shockwave", 30, 50,
                       "{}% of your shots throw the enemy back and cost it 2 turns", "big_guns"),
    "not_today": _boon("Not Today", 15, 25, "{}% of the hits on you do nothing", "endurance"),
    "porcupine": _boon("Porcupine", 30, 50, "{}% of the hits on you hurt the attacker as much",
                       "endurance"),
    "scars": _boon("What Doesn't Kill You", 15, 30,
                   "{}% of the hits on you give +1 max HP for good (once per enemy)", "endurance"),
    "miracle": _boon("Miracle Worker", 20, 35, "{}% of your healing restores all HP and cures you",
                     "first_aid"),
    "adrenaline": _boon("Adrenaline", 35, 60, "{}% of your healing makes you fast for 10 turns",
                        "first_aid"),
    "steady_hands": _boon("Steady Hands", 40, 60, "{}% of your healing items aren't used up",
                          "first_aid"),
    "feast": _boon("Feast", 30, 50, "{}% of your meals and drinks leave you full in every way",
                   "survival"),
    "butcher": _boon("Everything Is Edible", 20, 35, "{}% of your kills leave a meal",
                     "survival"),
    "trophy": _boon("Survival of the Fittest", 25, 40,
                    "{}% of your kills give back a fifth of your HP",
                    "survival"),
    "quick_feet": _boon("Two Steps at Once", 20, 35, "{}% of your steps take no time",
                        "athletics"),
    "side_step": _boon("Side Step", 15, 25, "you leap aside from {}% of the hits on you",
                       "athletics"),
    "flying_kick": _boon("Flying Kick", 25, 40,
                         "{}% of your blows throw the enemy back and cost it 2 turns",
                         "athletics"),
    "ambush": _boon("Out of Nowhere", 40, 60,
                    "{}% of your hits on the unaware kill at once (bosses: x3)", "stealth"),
    "vanish": _boon("Gone", 20, 35, "{}% of the hits on you make you vanish for 6 turns",
                    "stealth"),
    "light_fingers": _boon("Light Fingers", 30, 50,
                           "{}% of your hits also empty a pocket (once per enemy)", "stealth"),
    "open_sesame": _boon("Open Sesame", 25, 40, "{}% of the locks you open open all on the floor",
                         "lockpicking"),
    "double_bottom": _boon("Double Bottom", 35, 60, "{}% of the locks you open hide one more item",
                           "lockpicking"),
    "unbreakable": _boon("Bent, Not Broken", 60, 85, "{}% of your failed lockpicks stay whole",
                         "lockpicking"),
    "weak_spot": _boon("Weak Spot", 15, 25, "{}% of all your hits do double damage",
                       "perception"),
    "sixth_sense": _boon("Sixth Sense", 35, 60, "you know the map of {}% of new places at once",
                         "perception"),
    "hidden_cache": _boon("Nothing Stays Hidden", 35, 60,
                          "you notice one more chest on {}% of new floors", "perception"),
    "two_pockets": _boon("The Other Pocket", 25, 40, "{}% of your kills leave one more item",
                         "scavenging"),
    "gold_teeth": _boon("Gold Teeth", 15, 30, "{}% of your kills leave ten times the money",
                        "scavenging"),
    "heirloom": _boon("Heirloom", 2, 4, "{}% of your kills leave a unique item", "scavenging"),
    "on_the_house": _boon("On the House", 15, 25,
                          "{}% of your purchases are free (once per delivery)", "persuasion"),
    "one_more": _boon("Take This Too", 30, 50,
                      "{}% of your purchases come with a gift (once per delivery)", "persuasion"),
    "let_us_talk": _boon("Let's Talk About It", 10, 20,
                         "{}% of the enemies that notice you let you be until you hit them",
                         "persuasion"),
    "hidden_quality": _boon("Hidden Quality", 30, 50,
                            "{}% of what you recognize or find to wear gets one more bonus",
                            "appraisal"),
    "second_look": _boon("Second Look", 60, 90,
                         "{}% of your new levels reveal a bonus in something you wear",
                         "appraisal"),
    "collectors_eye": _boon("Collector's Eye", 30, 50,
                            "{}% of what you recognize or find to wear is worth three times more",
                            "appraisal"),
    "photographic": _boon("Photographic Memory", 30, 50, "{}% of what you read isn't used up",
                          "reading"),
    "between_lines": _boon("Between the Lines", 5, 10,
                           "{}% of what you read gives +1 to an attribute for good", "reading"),
    "read_aloud": _boon("Reading Aloud", 40, 60,
                        "{}% of the scrolls and books you read make all enemies in sight "
                        "stand still for 3 turns", "reading"),
    "free_magic": _boon("It Was Nothing", 30, 50, "{}% of your abilities cost nothing", "lore"),
    "echo": _boon("Echo", 20, 35, "{}% of your abilities hit twice", "lore"),
    "chain": _boon("Chain Reaction", 30, 50, "{}% of your abilities leap to one more enemy",
                   "lore"),
}  # fmt: skip
BOONS |= FEATS
# These change the hero's own numbers. The rules ask for all others when they need them.
_OWN_STATS = ("str", "dex", "con", "int", "wil", "cha", "luck", "hp_max", "pp_max")


def draw_boons(seed: int, skills: Collection[str]) -> dict[str, dict[str, Any]]:
    """Choose a bonus that suits each skill, mostly feats, and no bonus twice."""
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
        feats = rng.randint(1, 100) <= _FEAT_PCT
        pool = [k for k in pool if (k in FEATS) == feats] or pool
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
    # Only what doesn't suit its skill, or is gone from the list, is drawn again.
    boons = {skill: b for skill, b in boons.items() if skill in BOONS[b["key"]].kin}
    if not any(b["key"] in FEATS for b in boons.values()):
        boons = {}  # From before D-225, when there were no feats.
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
