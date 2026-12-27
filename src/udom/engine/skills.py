"""Dynamic, ruleset- and character-dependent skillset and level-up progression."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

MAX_SKILL_RANK = 10
MAX_EFFECT_RANK = 12
STAT_POINTS_PER_LEVEL = 1
SKILL_POINTS_PER_LEVEL = 2

_NON_TRAINABLE_STATS: frozenset[str] = frozenset({"level", "xp", "gold"})

SKILL_EFFECTS: dict[str, dict[str, str]] = {
    "combat": {"label": "Close Combat", "tag": "Dmg"},
    "evasion": {"label": "Evasion & Ambush", "tag": "Def"},
    "resilience": {"label": "Vitality & Armor", "tag": "Arm"},
    "arcana": {"label": "Ability Mastery", "tag": "Spl"},
    "sight": {"label": "Sight & Precision", "tag": "Hit"},
    "fortune": {"label": "Trade & Fortune", "tag": "Gld"},
    "recovery": {"label": "Recovery & Healing", "tag": "Hel"},
    "finesse": {"label": "Speed & Ranged", "tag": "Spd"},
}

_CORE_SKILL_EFFECTS: dict[str, str] = {
    "athletics": "combat",
    "stealth": "evasion",
    "endurance": "resilience",
    "lore": "arcana",
    "perception": "sight",
    "persuasion": "fortune",
    "survival": "recovery",
    "lockpicking": "finesse",
}

_STAT_DEFAULT_EFFECT: dict[str, str] = {
    "str": "combat",
    "dex": "evasion",
    "con": "resilience",
    "int": "arcana",
    "wil": "sight",
    "cha": "fortune",
}

_EFFECT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "recovery",
        ("heal", "mend", "patch", "tonic", "potion", "sooth", "salve", "rest", "surviv", "forag"),
    ),
    (
        "sight",
        ("sight", "perc", "spot", "track", "scout", "eye", "watch", "aim", "ambush", "detect"),
    ),
    (
        "evasion",
        ("stealth", "sneak", "acrobat", "dodge", "slip", "evad", "shadow", "hide", "veil", "fleet"),
    ),
    (
        "finesse",
        ("lock", "pick", "valve", "trap", "disarm", "sleight", "range", "bow", "quick", "speed"),
    ),
    (
        "fortune",
        (
            "persua",
            "bargain",
            "haggl",
            "barter",
            "negot",
            "merchant",
            "trade",
            "diplom",
            "tact",
            "silver",
            "charm",
            "gold",
            "loot",
            "luck",
        ),
    ),
    (
        "resilience",
        (
            "endur",
            "armor",
            "tough",
            "temper",
            "ward",
            "resist",
            "vital",
            "grit",
            "toxin",
            "hazard",
        ),
    ),
    (
        "arcana",
        (
            "lore",
            "arcan",
            "spell",
            "magic",
            "rune",
            "chant",
            "ritual",
            "coax",
            "craft",
            "clock",
            "mech",
            "device",
            "glyph",
        ),
    ),
    (
        "combat",
        ("athlet", "fight", "blade", "sword", "strike", "brawl", "heav", "force", "smash", "melee"),
    ),
)


def resolve_skill_effect(skill_def: Mapping[str, Any]) -> str:
    """Resolve a skill's mechanical hero effect domain."""
    explicit = str(skill_def.get("effect") or "").strip().lower()
    if explicit in SKILL_EFFECTS:
        return explicit
    raw_id = str(skill_def.get("id") or skill_def.get("name") or "").strip()
    sid = normalize_skill_id(raw_id) if raw_id else ""
    if sid in _CORE_SKILL_EFFECTS:
        return _CORE_SKILL_EFFECTS[sid]
    blob = " ".join(
        str(skill_def.get(k) or "") for k in ("id", "name", "desc")
    ).lower()
    for effect, words in _EFFECT_KEYWORDS:
        if any(w in blob for w in words):
            return effect
    gov = str(skill_def.get("governing_stat") or "wil").strip().lower()
    return _STAT_DEFAULT_EFFECT.get(gov, "sight")


def skill_effect_ranks(actor_state: Mapping[str, Any] | None) -> dict[str, int]:
    """Aggregate an actor's trained skill ranks by mechanical effect domain."""
    totals = {k: 0 for k in SKILL_EFFECTS}
    if not isinstance(actor_state, Mapping):
        return totals
    ranks_raw = actor_state.get("skills")
    if not isinstance(ranks_raw, Mapping):
        return totals
    sdefs_raw = actor_state.get("skill_defs")
    sdefs = sdefs_raw if isinstance(sdefs_raw, Mapping) else {}
    for raw_sid, raw_rank in ranks_raw.items():
        try:
            rank = max(0, int(raw_rank or 0))
        except (TypeError, ValueError):
            continue
        if rank <= 0:
            continue
        sid = normalize_skill_id(str(raw_sid))
        meta = sdefs.get(sid) or sdefs.get(raw_sid)
        if isinstance(meta, Mapping):
            eff = resolve_skill_effect({**meta, "id": sid})
        else:
            eff = resolve_skill_effect({"id": sid})
        totals[eff] = min(MAX_EFFECT_RANK, totals[eff] + rank)
    return totals

_DEFAULT_SKILL_DESCS: dict[str, str] = {
    "athletics": "Climbing, forcing doors, leaping hazards, and feats of raw strength.",
    "stealth": "Moving unseen, slipping past foes, and hiding in shadows.",
    "endurance": "Resisting fatigue, harsh terrain, toxins, and physical strain.",
    "lore": "Deciphering ruins, arcane mechanisms, world laws, and forgotten history.",
    "perception": "Spotting hidden seams, ambushes, tracks, and subtle omens.",
    "persuasion": "Bargaining, swaying NPCs, diplomacy, and winning favor.",
    "survival": "Foraging, reading trails, weathering the wilds, and sensing danger.",
    "lockpicking": "Opening locked chests, disarming mechanisms, and delicate sleight of hand.",
}


def normalize_skill_id(raw_id: str) -> str:
    """Normalize a skill ID to lowercase ``[a-z0-9_]+``."""
    clean = re.sub(r"[^a-z0-9_]+", "_", raw_id.strip().lower()).strip("_")
    return clean[:32] or "custom_skill"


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


def _normalize_skill_def(
    raw: Mapping[str, Any],
    valid_stat_ids: set[str],
    default_stat_id: str,
) -> dict[str, Any] | None:
    raw_id = str(raw.get("id") or raw.get("name") or "").strip()
    if not raw_id:
        return None
    sid = normalize_skill_id(raw_id)
    name = str(raw.get("name") or sid.replace("_", " ").title()).strip()[:40]
    gov = str(raw.get("governing_stat") or default_stat_id).strip().lower()
    if valid_stat_ids and gov not in valid_stat_ids:
        gov = default_stat_id
    desc = str(raw.get("desc") or "").strip()[:120] or _DEFAULT_SKILL_DESCS.get(sid, "")
    eff_in = {"id": sid, "name": name, "governing_stat": gov, "desc": desc}
    if raw.get("effect"):
        eff_in["effect"] = raw.get("effect")
    return {
        "id": sid,
        "name": name,
        "governing_stat": gov,
        "desc": desc,
        "effect": resolve_skill_effect(eff_in),
    }


def collect_available_skills(
    rules_def: Mapping[str, Any],
    world_concept: Mapping[str, Any] | None = None,
    player_state: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Merge skills from the ruleset, world concept, and character ``skill_defs``."""
    t_stats = trainable_stats(rules_def)
    valid_stat_ids = {str(s["id"]) for s in t_stats}
    default_stat = str(t_stats[0]["id"]) if t_stats else "wil"

    merged: dict[str, dict[str, Any]] = {}

    def _add(raw_entry: Any) -> None:
        if not isinstance(raw_entry, Mapping):
            return
        norm = _normalize_skill_def(raw_entry, valid_stat_ids, default_stat)
        if norm is None:
            return
        sid = norm["id"]
        if sid not in merged:
            merged[sid] = norm
        elif not merged[sid].get("desc") and norm.get("desc"):
            merged[sid]["desc"] = norm["desc"]

    for entry in rules_def.get("skills", ()):
        _add(entry)
    if world_concept:
        for entry in world_concept.get("world_skills", ()):
            _add(entry)
    if player_state:
        sdefs = player_state.get("skill_defs", {})
        if isinstance(sdefs, Mapping):
            for entry in sdefs.values():
                _add(entry)

    return list(merged.values())


def init_character_skills(
    player: Entity,
    rules_def: Mapping[str, Any],
    world_concept: Mapping[str, Any] | None = None,
    backstory_data: Mapping[str, Any] | None = None,
) -> None:
    """Initialize a character's dynamic ``skills`` ranks and ``skill_defs`` metadata."""
    t_stats = trainable_stats(rules_def)
    valid_stat_ids = {str(s["id"]) for s in t_stats}
    default_stat = str(t_stats[0]["id"]) if t_stats else "wil"

    skills_raw = player.state.get("skills")
    skills: dict[str, int] = {}
    if isinstance(skills_raw, Mapping):
        for k, v in skills_raw.items():
            sid = normalize_skill_id(str(k))
            try:
                skills[sid] = max(0, min(MAX_SKILL_RANK, int(v)))
            except (TypeError, ValueError):
                continue

    skill_defs_raw = player.state.get("skill_defs")
    skill_defs: dict[str, dict[str, Any]] = {}
    if isinstance(skill_defs_raw, Mapping):
        for k, v in skill_defs_raw.items():
            if isinstance(v, Mapping):
                norm = _normalize_skill_def(
                    {**v, "id": v.get("id", k)}, valid_stat_ids, default_stat
                )
                if norm is not None:
                    skill_defs[norm["id"]] = norm

    # Ensure ruleset skills referenced by create_character() have metadata entries.
    ruleset_map: dict[str, dict[str, Any]] = {}
    for entry in rules_def.get("skills", ()):
        if isinstance(entry, Mapping):
            norm = _normalize_skill_def(entry, valid_stat_ids, default_stat)
            if norm is not None:
                ruleset_map[norm["id"]] = norm
                if norm["id"] in skills and norm["id"] not in skill_defs:
                    skill_defs[norm["id"]] = norm

    # Register world-specific skills and grant rank 1 in the best stat match.
    world_entries: list[dict[str, Any]] = []
    if world_concept:
        for entry in world_concept.get("world_skills", ()):
            if isinstance(entry, Mapping):
                norm = _normalize_skill_def(entry, valid_stat_ids, default_stat)
                if norm is not None:
                    skill_defs[norm["id"]] = norm
                    world_entries.append(norm)

    if world_entries:
        top_stats: set[str] = set()
        if t_stats:
            max_val = max(float(player.stats.get(str(s["id"]), 0.0)) for s in t_stats)
            top_stats = {
                str(s["id"])
                for s in t_stats
                if float(player.stats.get(str(s["id"]), 0.0)) >= max_val
            }
        chosen = next(
            (w for w in world_entries if w["governing_stat"] in top_stats),
            world_entries[0],
        )
        skills[chosen["id"]] = max(1, skills.get(chosen["id"], 0))

    # Register and grant backstory-authored bespoke starting skills.
    if backstory_data:
        for entry in backstory_data.get("starting_skills", ()):
            if not isinstance(entry, Mapping):
                continue
            norm = _normalize_skill_def(entry, valid_stat_ids, default_stat)
            if norm is None:
                continue
            skill_defs[norm["id"]] = norm
            try:
                raw_rank = int(entry.get("rank", 1) or 1)
            except (TypeError, ValueError):
                raw_rank = 1
            rank = max(1, min(2, raw_rank))
            skills[norm["id"]] = max(skills.get(norm["id"], 0), rank)

    player.state["skills"] = skills
    player.state["skill_defs"] = skill_defs


def _skill_source_map(
    rules_def: Mapping[str, Any],
    world_concept: Mapping[str, Any] | None,
    player_state: Mapping[str, Any] | None,
) -> dict[str, str]:
    sources: dict[str, str] = {}
    for entry in rules_def.get("skills", ()):
        if isinstance(entry, Mapping):
            raw_id = str(entry.get("id") or entry.get("name") or "").strip()
            if raw_id:
                sources.setdefault(normalize_skill_id(raw_id), "ruleset")
    if world_concept:
        for entry in world_concept.get("world_skills", ()):
            if isinstance(entry, Mapping):
                raw_id = str(entry.get("id") or entry.get("name") or "").strip()
                if raw_id:
                    sources[normalize_skill_id(raw_id)] = "world"
    if player_state:
        sdefs = player_state.get("skill_defs", {})
        if isinstance(sdefs, Mapping):
            for k, v in sdefs.items():
                if isinstance(v, Mapping):
                    sid = normalize_skill_id(str(v.get("id") or k))
                    sources.setdefault(sid, "character")
    return sources


def player_skill_rows(
    player: Entity,
    rules_def: Mapping[str, Any],
    world_concept: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return available skills enriched with current ``rank`` and ``source``."""
    ranks = player.state.get("skills", {})
    rank_map = ranks if isinstance(ranks, Mapping) else {}
    sources = _skill_source_map(rules_def, world_concept, player.state)
    rows: list[dict[str, Any]] = []
    for sdef in collect_available_skills(rules_def, world_concept, player.state):
        sid = sdef["id"]
        rows.append(
            {
                **sdef,
                "rank": int(rank_map.get(sid, 0) or 0),
                "source": sources.get(sid, "ruleset"),
            }
        )
    rows.sort(key=lambda r: (0 if r["rank"] > 0 else 1, -r["rank"], r["name"].lower()))
    return rows


_STAT_BENEFITS: dict[str, tuple[str, list[str]]] = {
    "str": (
        "Raw physical power and leverage for combat and strenuous tasks.",
        [
            "Raises melee damage (+0.5 max / +0.25 min per point above 8).",
            "Improves physical ability checks (forcing doors, climbing, lifting).",
        ],
    ),
    "dex": (
        "Agility, precision, and reflexes in combat and movement.",
        [
            "Raises melee/ranged To-Hit (+0.8/pt) and Defense (+0.6/pt).",
            "Boosts player Speed (+2 per point) and ranged damage.",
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
            "Boosts lore, investigation, and technical checks.",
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
        for sk in collect_available_skills(rules_def, world_concept, player.state)
        if str(sk.get("governing_stat", "")).lower() == sid.lower()
    ]
    if governed:
        bullets.append(f"Governs skills: {', '.join(governed[:6])}.")
    return summary, bullets


def _format_effect_impact(effect: str, cur_eff: int, nxt_eff: int) -> str:
    """Format concrete current -> next-rank hero bonuses for ``effect``."""
    if effect == "combat":
        return (
            f"Melee dmg +{cur_eff // 2}/+{cur_eff} -> +{nxt_eff // 2}/+{nxt_eff}, "
            f"To-Hit +{cur_eff * 0.4:.1f} -> +{nxt_eff * 0.4:.1f}"
        )
    if effect == "evasion":
        cur_crit = max(16, 20 - cur_eff // 3)
        nxt_crit = max(16, 20 - nxt_eff // 3)
        crit_txt = (
            f"Crit {cur_crit}+ -> {nxt_crit}+"
            if nxt_crit < cur_crit
            else f"Crit {cur_crit}+ (19+ at R3, 18+ at R6)"
        )
        return f"Defense +{cur_eff * 0.8:.1f} -> +{nxt_eff * 0.8:.1f}; {crit_txt}"
    if effect == "resilience":
        return (
            f"Armor +{cur_eff * 0.5:.1f} -> +{nxt_eff * 0.5:.1f}, "
            f"Hazard/DoT -{cur_eff // 3} -> -{nxt_eff // 3}, "
            f"Lvl HP +{cur_eff // 2} -> +{nxt_eff // 2}"
        )
    if effect == "arcana":
        cur_pp = cur_eff // 4
        nxt_pp = nxt_eff // 4
        pp_txt = (
            f"PP cost -{cur_pp} -> -{nxt_pp}"
            if nxt_pp > cur_pp
            else f"PP cost -{cur_pp} (-1 at R4, -2 at R8)"
        )
        return f"Spell Power +{cur_eff * 1.2:.1f} -> +{nxt_eff * 1.2:.1f}; {pp_txt}"
    if effect == "sight":
        return (
            f"To-Hit +{cur_eff * 0.8:.1f} -> +{nxt_eff * 0.8:.1f}; "
            f"Vision +{cur_eff // 3} -> +{nxt_eff // 3} tiles (+1 at R3/6/9)"
        )
    if effect == "fortune":
        return (
            f"Shop -{cur_eff * 4}% -> -{nxt_eff * 4}%, "
            f"Kill Gold +{cur_eff * 10}% -> +{nxt_eff * 10}%"
        )
    if effect == "recovery":
        cur_h, nxt_h = max(5, 10 - cur_eff // 2), max(5, 10 - nxt_eff // 2)
        return (
            f"Heal/Potion +{cur_eff * 10}% -> +{nxt_eff * 10}%; "
            f"HP regen every {cur_h}t -> {nxt_h}t"
        )
    return (
        f"Speed +{cur_eff * 3} -> +{nxt_eff * 3}, "
        f"Ranged dmg +{cur_eff // 2} -> +{nxt_eff // 2}, "
        f"Gold +{cur_eff * 8}% -> +{nxt_eff * 8}%"
    )


def describe_skill_benefit(
    skill_row: Mapping[str, Any],
    player: Entity,
    rules_def: Mapping[str, Any],
) -> tuple[str, list[str]]:
    """Return ``(meaning, bullet_lines)`` explaining a skill and its rank-up benefit."""
    sid = str(skill_row.get("id", ""))
    gov = str(skill_row.get("governing_stat", "wil")).lower()
    gov_val = float(player.stats.get(gov, 10.0))
    gov_mod = _stat_mod(gov_val)
    rank = int(skill_row.get("rank", 0) or 0)
    next_rank = min(MAX_SKILL_RANK, rank + 1)
    cur_bonus = gov_mod + rank
    next_bonus = gov_mod + next_rank
    effect = resolve_skill_effect(skill_row)
    eff_totals = skill_effect_ranks(player.state)
    cur_eff = eff_totals.get(effect, 0)
    nxt_eff = min(MAX_EFFECT_RANK, cur_eff + (1 if rank < MAX_SKILL_RANK else 0))
    src_label = {
        "world": "World Skill (unique to this world)",
        "character": "Character Skill (from your hero's origins)",
        "ruleset": "Ruleset Skill (core world law)",
    }.get(str(skill_row.get("source", "ruleset")), "Skill")

    meaning = str(skill_row.get("desc") or "").strip()
    if not meaning:
        meaning = (
            f"Training in {skill_row.get('name', sid)}, governed by {gov.upper()}. "
            "Grants passive hero bonuses and improves related d20 checks."
        )
    impact = _format_effect_impact(effect, cur_eff, nxt_eff)
    eff_label = SKILL_EFFECTS[effect]["label"]
    bullets = [
        f"Hero Impact ({eff_label}, total R{cur_eff}): {impact}",
        f"Origin: {src_label}",
        f"Governing attribute: {gov.upper()} ({int(round(gov_val))} -> mod {gov_mod:+d})",
    ]
    if rank >= MAX_SKILL_RANK:
        bullets.append(
            f"Mastered at Rank {rank}/{MAX_SKILL_RANK} (total check bonus {cur_bonus:+d})."
        )
    else:
        bullets.append(
            f"Check bonus: {cur_bonus:+d} -> {next_bonus:+d} on d20 rolls (+1 per rank)."
        )
    bullets.append("Used in skill checks, NPC interactions, and free-text GM actions (&).")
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
    avail = collect_available_skills(rules_def, state.world_concept, player.state)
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
    skill_defs = player.state.setdefault("skill_defs", {})
    if isinstance(skill_defs, dict):
        skill_defs[skill_id] = dict(sdef)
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
    return True, msg
