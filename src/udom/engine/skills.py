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
STAT_POINTS_PER_LEVEL = 1
SKILL_POINTS_PER_LEVEL = 2

_NON_TRAINABLE_STATS: frozenset[str] = frozenset({"level", "xp", "gold"})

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
    return {
        "id": sid,
        "name": name,
        "governing_stat": gov,
        "desc": desc,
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
    src_label = {
        "world": "World Skill (unique to this world)",
        "character": "Character Skill (from your hero's origins)",
        "ruleset": "Ruleset Skill (core world law)",
    }.get(str(skill_row.get("source", "ruleset")), "Skill")

    meaning = str(skill_row.get("desc") or "").strip()
    if not meaning:
        meaning = (
            f"Training in {skill_row.get('name', sid)}, governed by {gov.upper()}. "
            "Adds directly to related d20 checks and free-text GM actions (&)."
        )
    bullets = [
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
