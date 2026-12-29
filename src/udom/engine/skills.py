"""The hero's skills and what each rank of them does, and level-up progression."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

MAX_SKILL_RANK = 10
STAT_POINTS_PER_LEVEL = 1
SKILL_POINTS_PER_LEVEL = 2

_NON_TRAINABLE_STATS: frozenset[str] = frozenset({"level", "xp", "gold"})
_GUN_ERAS: frozenset[str] = frozenset({"blackpowder", "modern", "scifi"})


@dataclass(frozen=True)
class Skill:
    """One skill: how it is called with and without guns around, and what a rank gives."""

    id: str
    name: str
    gun_name: str
    stat: str
    tag: str
    desc: str
    impact: Callable[[int], str]


def pick_multiplier(rank: int, dexterity: float) -> float:
    """Return what a d100 roll against a lock is multiplied by."""
    return max(0.5, 1.0 + 0.15 * rank + 0.02 * (dexterity - 10.0))


def first_aid_chance(rank: int, intelligence: float) -> int:
    """Return the percentage of First Aid attempts that work."""
    return max(10, min(95, int(40 + 6 * rank + (intelligence - 10.0))))


def ability_cost(ability: Mapping[str, Any], actor_state: Mapping[str, Any]) -> int:
    """Return what an ability costs this actor: skill and god save up to half of it."""
    cost = ability.get("cost", {})
    full = int(cost.get("amount", 0))
    if cost.get("stat", "pp") != "pp":
        return full
    divine = actor_state.get("divine") or {}
    saved = skill_ranks(actor_state)["lore"] // 4 + int(divine.get("pp_discount", 0) or 0)
    return max((full + 1) // 2, full - saved)


def ranged_skill(tags: Collection[str]) -> str:
    """Return the id of the skill for a ranged weapon, or a thrown thing, with these tags."""
    return "big_guns" if "heavy" in tags else "small_guns"


def crit_threshold(stealth: int) -> int:
    """Return the lowest d20 roll that is a critical hit."""
    return 20 - stealth // 3


SKILLS: tuple[Skill, ...] = (
    Skill(
        "melee", "Melee", "Melee", "str", "Dmg",
        "Blades, clubs and fists: you hit harder and more often in close combat.",
        lambda r: f"melee damage +{r // 2}..{r}, melee Hit +{r * 0.6:.1f}",
    ),
    Skill(
        "small_guns", "Bows & Slings", "Small Guns", "dex", "Rng",
        "Light ranged weapons and everything you throw.",
        lambda r: f"light ranged weapons: Hit +{r * 0.8:.1f}, damage +{r // 2}",
    ),
    Skill(
        "big_guns", "Heavy Launchers", "Big Guns", "str", "Rng",
        "Heavy ranged weapons, the kind that kicks back.",
        lambda r: f"heavy ranged weapons: Hit +{r * 0.8:.1f}, damage +{r // 2}",
    ),
    Skill(
        "endurance", "Toughness", "Toughness", "con", "Arm",
        "You shrug off blows, poison, bleeding and fire.",
        lambda r: (
            f"Armor +{r * 0.5:.1f}, poison/bleeding/fire -{r // 3}, "
            f"+{r // 2} HP at each level-up"
        ),
    ),
    Skill(
        "athletics", "Athletics", "Athletics", "str", "Spd",
        "You move faster and kick locked doors in without hurting yourself.",
        lambda r: f"Speed +{r * 3}, door kicks +{r * 6}%, risk of injury -{r * 4}%",
    ),
    Skill(
        "lockpicking", "Lockpicking", "Lockpicking", "dex", "Lck",
        "Open locked doors with lockpicks. A failed attempt breaks the pick.",
        lambda r: f"rolls against locks x{1 + 0.15 * r:.2f}",
    ),
    Skill(
        "first_aid", "First Aid", "First Aid", "int", "Hel",
        "Rank 1 teaches the First Aid ability. Medicine and food heal more, too.",
        lambda r: (
            f"First Aid works {40 + 6 * r}% of the time (before INT) and heals +{3 * r}, "
            f"items heal +{r * 10}%"
            if r
            else "no First Aid ability yet"
        ),
    ),
    Skill(
        "survival", "Survival", "Survival", "wil", "Reg",
        "You recover faster on your own and get by with less food and water.",
        lambda r: (
            f"1 HP every {max(5, 10 - r // 2)} turns, 1 PP every {max(4, 8 - r // 2)}, "
            f"hunger and thirst -{r * 4}%"
        ),
    ),
    Skill(
        "stealth", "Stealth", "Sneak", "dex", "Def",
        "Foes notice you later, miss you more often, and suffer more critical hits.",
        lambda r: (
            f"Defense +{r * 0.8:.1f}, critical hits on {crit_threshold(r)}+, "
            f"foes notice you from {10 - r // 2} tiles"
        ),
    ),
    Skill(
        "perception", "Perception", "Perception", "wil", "Eye",
        "You see farther and aim better, whatever the weapon.",
        lambda r: f"sight +{r // 3} tiles, Hit +{r * 0.4:.1f}",
    ),
    Skill(
        "lore", "Arcana", "Science", "int", "Spl",
        "Your energy abilities get stronger and cheaper.",
        lambda r: f"ability power +{r * 1.2:.1f}, ability cost -{r // 4} PP",
    ),
    Skill(
        "persuasion", "Bargaining", "Barter", "cha", "Gld",
        "Merchants ask less and pay more, and people listen to you.",
        lambda r: f"prices -{r * 4}%, sales +{r * 2}% of an item's value",
    ),
    Skill(
        "scavenging", "Scavenging", "Scavenging", "wil", "Lot",
        "You find more on the dead: things, money, and ammo that can be used again.",
        lambda r: f"loot chance +{r * 2}%, money from kills +{r * 10}%, ammo recovery +{r * 4}%",
    ),
)
_BY_ID = {s.id: s for s in SKILLS}

# Skills that teach an ability with their first rank.
_TEACHES = {"first_aid": "first_aid"}


def stock_skills() -> list[dict[str, Any]]:
    """Return the skill section of the stock ruleset."""
    return [
        {"id": s.id, "name": s.name, "governing_stat": s.stat, "desc": s.desc} for s in SKILLS
    ]


def skill_ranks(actor_state: Mapping[str, Any] | None) -> dict[str, int]:
    """Return an actor's rank in every skill that has an effect, 0 if untrained."""
    raw = actor_state.get("skills") if isinstance(actor_state, Mapping) else None
    trained = raw if isinstance(raw, Mapping) else {}
    out: dict[str, int] = {}
    for sid in _BY_ID:
        try:
            out[sid] = max(0, min(MAX_SKILL_RANK, int(trained.get(sid) or 0)))
        except (TypeError, ValueError):
            out[sid] = 0
    return out


def find_skill(text: str) -> str | None:
    """Return the id of the skill that ``text`` means: its id, or either of its names."""
    wanted = text.strip().lower().replace("_", " ")
    for s in SKILLS:
        if wanted in (s.id.replace("_", " "), s.name.lower(), s.gun_name.lower()):
            return s.id
    return None


def drop_invented_skills(world_concept: dict[str, Any]) -> dict[str, Any]:
    """Remove the skills that older versions let the AI invent for a world."""
    world_concept.pop("world_skills", None)
    return world_concept


def trainable_stats(rules_def: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return ruleset stats that a player may raise when spending level-up points."""
    out: list[dict[str, Any]] = []
    for sd in rules_def.get("stats", ()):
        if not isinstance(sd, Mapping):
            continue
        sid = str(sd.get("id", ""))
        if not sid or sid in _NON_TRAINABLE_STATS:
            continue
        if sd.get("display", "value") != "value":
            continue
        out.append(dict(sd))
    return out


def collect_available_skills(
    rules_def: Mapping[str, Any], world_concept: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Return the ruleset's skills, named for the world's technology."""
    from udom.rules.content import infer_tech_era

    guns = infer_tech_era(dict(world_concept or {})) in _GUN_ERAS
    out: list[dict[str, Any]] = []
    for entry in rules_def.get("skills", ()):
        sid = str(entry["id"])
        known = _BY_ID.get(sid)
        row = {
            "id": sid,
            "name": str(entry.get("name") or sid.replace("_", " ").title()),
            "governing_stat": str(entry.get("governing_stat") or "wil"),
            "desc": str(entry.get("desc") or (known.desc if known else "")),
            "tag": known.tag if known else "Chk",
        }
        if known is not None and guns:
            row["name"] = known.gun_name
        out.append(row)
    return out


def _learn_abilities(player: Entity) -> list[str]:
    """Add the abilities that the hero's skills teach, and return the new ones."""
    ranks = skill_ranks(player.state)
    known = list(player.state.get("abilities", ()))
    new = [a for sid, a in _TEACHES.items() if ranks[sid] and a not in known]
    if new:
        player.state["abilities"] = known + new
    return new


def init_character_skills(player: Entity) -> None:
    """Clean up a new hero's skill ranks and add the abilities that they teach."""
    player.state["skills"] = {s: r for s, r in skill_ranks(player.state).items() if r}
    _learn_abilities(player)


def refund_old_skills(player: Entity) -> int | None:
    """Give a hero from before the skill rework the points back.

    Those heroes carry ``skill_defs``: skills that were invented for their world. Returns the
    number of points, or ``None`` for a hero with today's skills.
    """
    if "skill_defs" not in player.state:
        return None
    del player.state["skill_defs"]
    old = player.state.get("skills")
    points = sum(max(0, int(r or 0)) for r in old.values()) if isinstance(old, dict) else 0
    player.state["skills"] = {}
    player.state["pending_skill_pts"] = pending_points(player)[1] + points
    return points


def player_skill_rows(
    player: Entity,
    rules_def: Mapping[str, Any],
    world_concept: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return available skills enriched with the hero's current ``rank``, best first."""
    raw = player.state.get("skills", {})
    ranks = raw if isinstance(raw, Mapping) else {}
    rows = [
        {**sdef, "rank": int(ranks.get(sdef["id"], 0) or 0)}
        for sdef in collect_available_skills(rules_def, world_concept)
    ]
    rows.sort(key=lambda r: (-r["rank"], r["name"].lower()))
    return rows


_STAT_BENEFITS: dict[str, tuple[str, list[str]]] = {
    "str": (
        "Raw physical power and leverage for combat and strenuous tasks.",
        [
            "Raises melee damage (+0.5 max / +0.25 min per point above 8).",
            "Kicks in locked doors (+3% per point) with less risk of injury.",
        ],
    ),
    "dex": (
        "Agility, precision, and reflexes in combat and movement.",
        [
            "Raises melee/ranged To-Hit (+0.8/pt) and Defense (+0.6/pt).",
            "Boosts player Speed (+2 per point), ranged damage, and lockpicking.",
        ],
    ),
    "con": (
        "Stamina, vitality, and bodily resilience against hardship.",
        [
            "Increases future level-up HP gain (+0.25 * CON).",
            "Strengthens recovery abilities and endurance checks.",
        ],
    ),
    "int": (
        "Cunning, memory, and mastery of old or strange knowledge.",
        [
            "Raises energy ability power (+0.8/pt).",
            "Boosts First Aid (+1% per point) and technical checks.",
        ],
    ),
    "wil": (
        "Resolve, focus, and spiritual attunement to world laws.",
        [
            "Raises energy ability power (+0.5/pt) and future level-up PP gain.",
            "Strengthens healing and energy abilities, perception, and faith.",
        ],
    ),
    "cha": (
        "Presence, persuasion, and sway over mortals and factions.",
        [
            "Boosts bargaining, diplomacy, bluffing, and NPC checks.",
            "Helps resolve free-text social GM encounters smoothly.",
        ],
    ),
}


def _stat_mod(value: float) -> int:
    return int((float(value) - 10.0) * 0.5)


def describe_stat_benefit(
    stat_def: Mapping[str, Any],
    rules_def: Mapping[str, Any],
    player: Entity,
    world_concept: Mapping[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Return ``(summary, bullet_lines)`` explaining what raising ``stat_def`` does."""
    sid = str(stat_def.get("id", ""))
    cur = float(player.stats.get(sid, 10.0))
    nxt = cur + 1.0
    cur_m = _stat_mod(cur)
    nxt_m = _stat_mod(nxt)
    custom_desc = str(stat_def.get("desc") or "").strip()
    base_summary, base_bullets = _STAT_BENEFITS.get(
        sid,
        (
            "Core ruleset attribute governing related checks and formulas.",
            ["Increases derived checks linked to this attribute."],
        ),
    )
    summary = custom_desc or base_summary
    bullets = list(base_bullets)
    if nxt_m > cur_m:
        bullets.append(
            f"d20 check modifier: {cur_m:+d} -> {nxt_m:+d} (immediate +1 on governed skills!)."
        )
    else:
        bullets.append(
            f"d20 check modifier: {cur_m:+d} (next +1 bonus arrives at an even score)."
        )
    governed = [
        str(sk["name"])
        for sk in collect_available_skills(rules_def, world_concept)
        if str(sk.get("governing_stat", "")).lower() == sid.lower()
    ]
    if governed:
        bullets.append(f"Governs skills: {', '.join(governed[:6])}.")
    return summary, bullets


def describe_skill_benefit(
    skill_row: Mapping[str, Any], player: Entity
) -> tuple[str, list[str]]:
    """Return ``(meaning, bullet_lines)`` explaining a skill and its rank-up benefit."""
    gov = str(skill_row.get("governing_stat", "wil")).lower()
    gov_val = float(player.stats.get(gov, 10.0))
    gov_mod = _stat_mod(gov_val)
    rank = int(skill_row.get("rank", 0) or 0)
    mastered = rank >= MAX_SKILL_RANK
    known = _BY_ID.get(str(skill_row.get("id", "")))

    meaning = str(skill_row.get("desc") or "").strip() or (
        f"Training in {skill_row.get('name')}, governed by {gov.upper()}."
    )
    bullets: list[str] = []
    if known is not None:
        bullets.append(f"Now (rank {rank}): {known.impact(rank)}.")
        if not mastered:
            bullets.append(f"Next (rank {rank + 1}): {known.impact(rank + 1)}.")
    bullets.append(
        f"Governing attribute: {gov.upper()} ({int(round(gov_val))} -> mod {gov_mod:+d})"
    )
    if mastered:
        bullets.append(
            f"Mastered at Rank {rank}/{MAX_SKILL_RANK} (total check bonus {gov_mod + rank:+d})."
        )
    else:
        bullets.append(
            f"Check bonus: {gov_mod + rank:+d} -> {gov_mod + rank + 1:+d} "
            "on d20 rolls in free-text GM actions (&)."
        )
    return meaning, bullets


def pending_points(player: Entity) -> tuple[int, int]:
    """Return ``(pending_stat_pts, pending_skill_pts)`` for ``player``."""
    return (
        max(0, int(player.state.get("pending_stat_pts", 0) or 0)),
        max(0, int(player.state.get("pending_skill_pts", 0) or 0)),
    )


def spend_stat_point(
    state: GameState,
    stat_id: str,
    rules_def: Mapping[str, Any],
) -> tuple[bool, str]:
    """Spend one pending stat point raising ``stat_id`` within ruleset bounds."""
    player = state.player()
    stat_pts, _ = pending_points(player)
    if stat_pts <= 0:
        return False, "No stat points available."
    sdef = next((s for s in trainable_stats(rules_def) if s["id"] == stat_id), None)
    if sdef is None:
        return False, f"Stat {stat_id!r} cannot be trained."
    max_val = float(sdef.get("max", 99))
    cur = float(player.stats.get(stat_id, 0.0))
    if cur >= max_val:
        return False, f"{sdef.get('name', stat_id)} is already at its maximum."
    new_val = min(max_val, cur + 1.0)
    player.stats[stat_id] = new_val
    player.state["pending_stat_pts"] = stat_pts - 1
    msg = f"Your {sdef.get('name', stat_id)} rises to {int(new_val)}!"
    state.add_message(msg, importance="important")
    append_event(
        state,
        "level_up",
        msg,
        actors=[f"e:{player.id}"],
        weight=0.5,
        tags=["growth", "stat", stat_id],
    )
    return True, msg


def spend_skill_point(
    state: GameState,
    skill_id: str,
    rules_def: Mapping[str, Any],
) -> tuple[bool, str]:
    """Spend one pending skill point raising ``skill_id`` rank up to ``MAX_SKILL_RANK``."""
    player = state.player()
    _, skill_pts = pending_points(player)
    if skill_pts <= 0:
        return False, "No skill points available."
    avail = collect_available_skills(rules_def, state.world_concept)
    sdef = next((s for s in avail if s["id"] == skill_id), None)
    if sdef is None:
        return False, f"Unknown skill {skill_id!r}."
    skills = player.state.setdefault("skills", {})
    if not isinstance(skills, dict):
        skills = {}
        player.state["skills"] = skills
    cur = int(skills.get(skill_id, 0) or 0)
    if cur >= MAX_SKILL_RANK:
        return False, f"{sdef['name']} is already mastered ({MAX_SKILL_RANK}/{MAX_SKILL_RANK})."
    new_rank = cur + 1
    skills[skill_id] = new_rank
    player.state["pending_skill_pts"] = skill_pts - 1
    verb = "learn" if cur == 0 else "improve"
    msg = f"You {verb} {sdef['name']} (Rank {new_rank}/{MAX_SKILL_RANK})!"
    state.add_message(msg, importance="important")
    append_event(
        state,
        "level_up",
        msg,
        actors=[f"e:{player.id}"],
        weight=0.45,
        tags=["growth", "skill", skill_id],
    )
    names = {a["id"]: a["name"] for a in rules_def.get("abilities", ())}
    for ability in _learn_abilities(player):
        state.add_message(
            f"You learn the ability {names.get(ability, ability)} (press z).", "important"
        )
    return True, msg
