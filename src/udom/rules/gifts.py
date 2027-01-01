"""Gifts: what a law of a god gives the hero alone, besides its rules for the whole world."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from udom.engine.pinnacles import pinnacle

if TYPE_CHECKING:
    from udom.engine.game import GameState

RANDOM_SKILL = "random"
_MAX_RANKS = 3
_MAX_TOTAL_RANKS = 5

# Each benefit: the least and most that one law gives, the most of all laws together, and words.
_BENEFITS: dict[str, tuple[int, int, int, str]] = {
    "hp_max": (1, 20, 40, "+{} maximum HP"),
    "pp_max": (1, 15, 30, "+{} maximum PP"),
    "sight": (1, 3, 4, "you see {} tiles farther"),
    "thrift": (5, 60, 75, "hunger and thirst grow {}% slower"),
    "insight": (5, 40, 60, "+{}% chance to recognize unknown things"),
    "xp_pct": (5, 30, 50, "+{}% experience from kills"),
    "last_breath": (1, 1, 1, "once in 1000 turns you survive a deadly blow"),
    "loot_luck": (5, 30, 50, "+{} loot luck"),
    "heal_pct": (5, 40, 60, "healing works {}% better"),
    "ailment_ward_pct": (10, 50, 70, "{}% chance to shrug off ailments"),
    "pp_discount": (1, 2, 3, "abilities cost {} PP less"),
    "spell_power": (1, 6, 10, "+{} ability power"),
}
# These add to what a god's favor gives, so that every rule that reads the favor knows them.
_AS_FAVOR = ("loot_luck", "heal_pct", "ailment_ward_pct", "pp_discount", "spell_power")

LAST_BREATH_TURNS = 1000


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_gifts(gifts: Any) -> list[str]:
    """Return what is wrong with the ``gifts`` of a law."""
    from udom.engine.skills import find_skill

    if not isinstance(gifts, Mapping):
        return ["law 'gifts' must be an object"]
    errors = []
    for key, value in gifts.items():
        if key == "skill":
            if not isinstance(value, str) or (value != RANDOM_SKILL and not find_skill(value)):
                errors.append(f"gifts.skill unknown: {value!r}")
        elif key == "ranks":
            if not _is_int(value) or not 1 <= value <= _MAX_RANKS:
                errors.append(f"gifts.ranks must be 1-{_MAX_RANKS}")
            if "skill" not in gifts:
                errors.append("gifts.ranks needs gifts.skill")
        elif key in _BENEFITS:
            low, high = _BENEFITS[key][:2]
            if not _is_int(value) or not low <= value <= high:
                errors.append(f"gifts.{key} must be {low}-{high}")
        else:
            errors.append(f"unknown gift: {key!r}")
    return errors


def describe_gifts(gifts: Mapping[str, Any], *, skill: str = "") -> list[str]:
    """Return each gift in a few plain words. ``skill`` names what a random skill became."""
    from udom.engine.skills import SKILLS, find_skill

    out = []
    if gifts.get("skill"):
        sid = skill or find_skill(str(gifts["skill"]))
        name = next((s.name for s in SKILLS if s.id == sid), "a random skill")
        ranks = int(gifts.get("ranks", 1))
        out.append(f"{ranks} rank{'s' if ranks > 1 else ''} in {name}")
    out += [
        words.format(int(gifts[key])) for key, (*_, words) in _BENEFITS.items() if gifts.get(key)
    ]
    return out


def gift(state: GameState, key: str) -> int:
    """Return how much of a benefit the laws and the pinnacles give the hero now."""
    player = state.entities.get(state.player_id)
    gifts = player.state.get("gifts") if player is not None else None
    given = int(gifts.get(key, 0) or 0) if isinstance(gifts, Mapping) else 0
    return given + (pinnacle(player.state, key) if player is not None else 0)


def _pick_skill(state: GameState, law_id: str, taken: Iterable[str]) -> str:
    """Choose the skill of a random gift: one the hero lacks, and often reading for a beast."""
    from udom.engine.rng import Rng, derive_seed
    from udom.engine.skills import SKILLS, skill_ranks

    hero = state.player().state
    ranks = skill_ranks({"skills": hero.get("skills")})
    ids = [s.id for s in SKILLS if s.id not in set(taken)] or [s.id for s in SKILLS]
    pool = [s for s in ids if not ranks[s]] or ids
    if not hero.get("literate", True) and "reading" in pool:
        pool += ["reading"] * 3
    return str(Rng(derive_seed(state.seed, f"gift:{law_id}")).choice(pool))


def sync_gifts(
    state: GameState, laws: Iterable[Mapping[str, Any]], rules_def: Mapping[str, Any]
) -> None:
    """Give the hero what the active laws give, and take back what a lost law gave."""
    from udom.engine.skills import MAX_SKILL_RANK, find_skill, learn_abilities, study_pack
    from udom.gods.religion import sync_player_divine_state

    player = state.entities.get(state.player_id)
    if player is None:
        return
    old = dict(player.state.get("gifts") or {})
    picks: dict[str, str] = {}
    skills: dict[str, int] = {}
    totals: dict[str, int] = {}
    for law in laws:
        gifts, lid = law.get("gifts") or {}, str(law.get("id", ""))
        if gifts.get("skill"):
            sid = find_skill(str(gifts["skill"]))
            if gifts["skill"] == RANDOM_SKILL:
                known = old.get("picks", {}).get(lid)
                sid = picks[lid] = known or _pick_skill(state, lid, picks.values())
            if sid:
                ranks = skills.get(sid, 0) + int(gifts.get("ranks", 1))
                skills[sid] = min(_MAX_TOTAL_RANKS, MAX_SKILL_RANK, ranks)
        for key, (_, _, most, _) in _BENEFITS.items():
            if gifts.get(key):
                totals[key] = min(most, totals.get(key, 0) + int(gifts[key]))
    new: dict[str, Any] = {**totals}
    if skills:
        new["skills"] = skills
    if picks:
        new["picks"] = picks
    if new == old:
        return
    for stat in ("hp", "pp"):
        change = totals.get(f"{stat}_max", 0) - int(old.get(f"{stat}_max", 0))
        if change and f"{stat}_max" in player.stats:
            top = max(1.0, float(player.stats[f"{stat}_max"]) + change)
            player.stats[f"{stat}_max"] = top
            now = float(player.stats.get(stat, 0)) + max(0, change)
            player.stats[stat] = min(top, now)
    if new:
        player.state["gifts"] = new
    else:
        player.state.pop("gifts", None)
    learn_abilities(player)
    sync_player_divine_state(state)
    study_pack(state, rules_def)


def with_gifts(favor: dict[str, Any], gifts: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the effects of the gods' favor with the gifts of their laws added."""
    extra = {k: gifts[k] for k in _AS_FAVOR if gifts.get(k)} if gifts else {}
    return {**favor, **{k: favor.get(k, 0) + v for k, v in extra.items()}} if extra else favor


def save_from_death(state: GameState, life_stat: str) -> bool:
    """Leave the hero alive with a quarter of their life, if a law gives them a last breath."""
    player = state.player()
    last = player.state.get("last_breath_turn")
    if not gift(state, "last_breath") or (
        last is not None and state.turn - int(last) < LAST_BREATH_TURNS
    ):
        return False
    player.state["last_breath_turn"] = state.turn
    top = float(player.stats.get(f"{life_stat}_max", 1))
    player.stats[life_stat] = float(max(1, int(top * 0.25)))
    state.add_message("You should be dead. A god breathes life back into you!", "important")
    return True
