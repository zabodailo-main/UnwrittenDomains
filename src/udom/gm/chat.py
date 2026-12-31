"""Interactive Game Master ('agy' session) chat, world lore canon, and God Mode ops."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from udom.ai.agy_info import model_context_window, model_display_name, model_quota_group
from udom.ai.budget import BudgetManager
from udom.ai.ollama_backend import (
    DEFAULT_LOCAL_HOST,
    check_ollama_health,
    is_local_model,
    strip_local_prefix,
)
from udom.ai.prompts import render_prompt
from udom.ai.provider import MODEL_OFF, AIProvider, AIRequest
from udom.config import DEFAULT_LOCAL_MODEL
from udom.engine import difficulty
from udom.engine.interact import interactions
from udom.engine.items import annotate_item_mentions, format_item_label
from udom.engine.ops import apply_ops
from udom.engine.skills import ability_cost, pending_points, trainable_stats
from udom.gm.adjudicator import _call_provider
from udom.gm.autopilot import (
    AUTOPILOT_INSTRUCTION,
    format_autopilot_help,
    in_sight,
    nearby_merchants,
    order_context,
)
from udom.gm.chat_subjects import find_item, find_npc, subject_of
from udom.gm.context import pack_gm_context
from udom.gm.handbook import look_up
from udom.gm.narrator import sanitize_ai_prose
from udom.gm.quests import (
    current_quest,
    describe,
    drop,
    goal,
    known_places,
    next_step,
    open_quests,
)
from udom.gods.pantheon import altar_god_for_pos, gods_to_choose, is_altar_shattered
from udom.gods.piety import PietyTracker
from udom.gods.religion import (
    DOMAIN_DESCRIPTIONS,
    PATRON_MIN_PIETY,
    compute_divine_effects,
    piety_tier,
    resolve_domain_profile,
)
from udom.rules.client import RulesInterface, snapshot_entity

if TYPE_CHECKING:
    from udom.engine.game import GameState

CONTEXT_WINDOW_TOKENS = 128_000
AUTO_COMPACT_THRESHOLD = 0.85
MAX_CHAT_HISTORY = 60
MAX_CHAT_CHARS = 4000  # `/help` is the longest text.
MAX_LORE_ENTRIES = 40
MAX_STORED_ILLUSTRATIONS = 5
_GLOBAL_LORE_KEYWORDS: tuple[str, ...] = (
    "world",
    "pantheon",
    "god",
    "deity",
    "cosmology",
    "old law",
    "world law",
)

GOD_ALLOWED_OPS: frozenset[str] = frozenset(
    {
        "reveal_all",
        "transform_terrain",
        "fill_rect",
        "spawn",
        "destroy",
        "move",
        "heal",
        "damage",
        "mod_stat",
        "set_stat",
        "give_item",
        "take_item",
        "grant_xp",
        "add_status",
        "remove_status",
        "piety",
        "message",
        "chronicle",
        "set_difficulty",
    }
)

_LOCAL_FAKE_ACTION_RE = re.compile(
    r"^\s*you\s+(descend|enter|step|walk|move|climb|ascend|dive|equip|unequip|"
    r"wield|wear|drop|pick\s+up|grab|buy|sell|drink|eat|use|sleep|attack|strike|"
    r"shoot|cast)\b",
    re.IGNORECASE,
)

_LOCAL_GAMER_MODE_RULES = (
    "GAMER mode: do NOT reveal hidden tiles or cheat. Leave god_ops empty ([]). "
    "Legal player actions are allowed via autopilot."
)
_LOCAL_GOD_MODE_RULES = (
    "GOD mode: you are omniscient over the current map and may edit it via god_ops "
    "(reveal_all, transform_terrain, fill_rect, spawn, destroy, move, heal, damage, "
    "mod_stat, set_stat, give_item, take_item, grant_xp, add_status, remove_status, piety, "
    "set_difficulty with level whimsical|heroic|grim)."
)

ILLUSTRATION_INSTRUCTION: str = (
    "You can send the player a picture. When the player asks to see, show, draw, or picture "
    "something, set `illustration` to `Name: description`, using the exact name from the context "
    "if it has one, then one sentence on the look, shape, and colors of that single subject. "
    "The game draws it and shows it below your reply, usually within a minute. Otherwise omit "
    "`illustration`. In GAMER mode never picture unseen secrets. Never put ASCII art in `reply`."
)
NO_DRAWING_INSTRUCTION: str = (
    " Drawing is paused at the moment: the game shows the closest picture it already has. Never "
    "say that you draw something new or that a new picture will appear."
)
PICTURE_STATUS_INSTRUCTION: str = (
    "\nWhen the player asks which pictures exist, are missing or are waiting, answer from this "
    "status, and name the command that helps. Otherwise don't mention it.\n"
)

UI_CONTROLS_SUMMARY: str = (
    "Move: arrows or 1-9 (7 9 1 3 diagonal), or without a numpad the letters around 'j': "
    "'y' 'u' 'i' up, 'h' left, 'k' right, 'n' 'm' ',' down. Wait: '.'. "
    "Interact: 'j' or '5' picks up, talks, trades, turns to an altar, takes stairs, opens or "
    "kicks locks and drinks from water, here or on the next tile. It asks if there are several "
    "things to do, and waits a turn if there are none. "
    "Drop: 'd'. Inventory (bag): 'b' or 'I'; 'j' on an item's page uses or equips it. "
    "Equip: 'e'. Use, eat, drink: 'q'. "
    "Shoot: 't' aims at the closest enemy, ENTER or j fires, Tab picks the next enemy. With "
    "a melee weapon in hand it first changes to the ranged one, which takes a turn. It throws "
    "readied knives or spears, or offers those in the pack if there is no ranged weapon. "
    "Swap between the last melee and ranged weapon: 'w'. Only one weapon is in hand at a time, "
    "and a two-handed one (2H) leaves no room for a shield. Ammo is used from the pack and is "
    "never equipped or thrown. Hitting with a ranged weapon in melee is weak (-2 to hit), and "
    "shooting at an adjacent enemy has -4 to hit. "
    "Drink: 'q' lists the waterskin first ('j' next to water, or walking into it: the hero drinks "
    "his fill and refills the skin; new dungeon floors have a spring, towns a well). Sleep: 'Z'. "
    "Trade: 'j' next to a merchant, or walk into one (one stands at every dungeon entrance). "
    "Gold and containers ('&'): walk onto them. Loot all in sight: 'l' or 'L' (like 'G'). "
    "Locked doors and chests: walk into them to try a lockpick (a failure breaks it), or kick "
    "them: 'j' (strength and athletics help, and it can hurt). Look mode shows the odds. "
    "Ability: 'z'/'a'. Stairs, enter, leave: 'j' (or walk off any town border). "
    "Look: 'X'/'x'; 'j' there walks to the spot, also an unexplored one, fetches an item, "
    "or attacks: strikes with a melee weapon, aims with a ranged one. "
    "Character & Skills Sheet / level-up points: '@'. "
    "Free-text GM action: '&'. Talk to NPC, or ask for a quest: 'j'. Open quests: 'J'. "
    "Walk to the quest goal: 'g' (stops for enemies, wounds) or 'G' (only "
    "for low life, needs, harmful effects). "
    "Altar hub: 'j' (when standing on an altar: "
    "'p' pray for law, 's' sacrifice item, 'o' swear patron oath at +20 favor, 'c' convert "
    "altar, 'X' desecrate altar). Favor/wrath tiers strongly shift d20 rolls, combat, magic, "
    "skill checks, healing, loot, and trade; full roll math appears in cyan in '[M] history'. "
    "Chronicle: 'C'. Codex (laws/gods/races/classes): 'K'. Hall of Legends: 'H'. "
    "Message Log: 'M'. Radial Menu: Tab. Settings & AI Budget: '='. "
    "This GM Chat: '/'. GM Chat sided (beside the map) or folded (below it): '\\'. "
    "Focus map from GM Chat: Tab (keeps draft) or ESC. "
    "Pressing numpad 1-9 on an empty GM chat prompt focuses the map and moves immediately. "
    "GM Chat input: Up/Down or Ctrl+P/N history, Left/Right or Ctrl+B/F, "
    "Ctrl+Left/Right or Alt+B/F, Home/Ctrl+A, End/Ctrl+E, Ctrl+W/Alt+Backspace delete word, "
    "Alt+D, Ctrl+U/K, Ctrl+Y yank, Delete/Ctrl+D, Ctrl+T transpose. "
    "Scroll GM Chat: PgUp/PgDn, wheel, Ctrl+Up/Down, Ctrl+L. "
    "Help: '?'. Save & Quit: 'S'. Quit: 'Q'. "
    "Level-ups trigger automatically on XP threshold (+1 stat & +2 skill pts), up to the "
    "highest level in `leveling`."
)


def render_ascii_snapshot(
    state: GameState,
    rules_def: dict[str, Any],
    *,
    god_mode: bool = False,
    radius: int = 8,
) -> str:
    """Render compact ASCII snapshot of visible tiles (or entire map in God Mode)."""
    level = state.current_level()
    player = state.player()
    tdefs = {str(t["id"]): t for t in rules_def.get("terrain", ())}
    px, py = (player.pos[1], player.pos[2]) if player.pos is not None else (0, 0)

    if god_mode:
        x0, y0, x1, y1 = 0, 0, level.width - 1, level.height - 1
    else:
        x0 = max(0, px - radius)
        y0 = max(0, py - radius)
        x1 = min(level.width - 1, px + radius)
        y1 = min(level.height - 1, py + radius)

    actors: dict[tuple[int, int], str] = {}
    for ent in state.entities.actors_on(level.id):
        if ent.pos is None:
            continue
        if god_mode or ent.id == player.id or (ent.pos[1], ent.pos[2]) in level.visible:
            actors[(ent.pos[1], ent.pos[2])] = ent.glyph
    items: dict[tuple[int, int], str] = {}
    for ent in state.entities.items_on(level.id):
        if ent.pos is None:
            continue
        if god_mode or (ent.pos[1], ent.pos[2]) in level.visible:
            items[(ent.pos[1], ent.pos[2])] = ent.glyph

    lines: list[str] = []
    for y in range(y0, y1 + 1):
        row: list[str] = []
        for x in range(x0, x1 + 1):
            if (x, y) in actors:
                row.append(actors[(x, y)])
            elif (x, y) in items:
                row.append(items[(x, y)])
            elif god_mode or (x, y) in level.visible or level.is_remembered(x, y):
                tid = level.tile_at(x, y)
                row.append(str(tdefs.get(tid, {}).get("glyph", "?")))
            else:
                row.append(" ")
        lines.append("".join(row))
    return "\n".join(lines)


def format_role_models(
    settings: dict[str, Any] | None,
    *,
    local_host: str | None = None,
    probe: bool = True,
) -> str:
    """Format a compact per-aspect model routing table showing ``[LOCAL]`` vs ``[AGY]``."""
    from udom.config import ROLE_DEFAULTS

    roles = (settings or {}).get("roles")
    if not isinstance(roles, dict):
        roles = ROLE_DEFAULTS
    lai = (settings or {}).get("local_ai")
    host = local_host or (
        str(lai.get("host") or DEFAULT_LOCAL_HOST) if isinstance(lai, dict) else DEFAULT_LOCAL_HOST
    )
    lines: list[str] = ["Model routing by aspect:"]
    for rname in (
        "gm",
        "flavor",
        "genesis",
        "law_patch",
        "arc",
        "map",
        "content",
        "summarize",
        "illustration",
        "loading_art",
    ):
        rcfg = roles.get(rname) if isinstance(roles.get(rname), dict) else {}
        mid = str(rcfg.get("model") or (ROLE_DEFAULTS.get(rname) or {}).get("model", ""))
        tag = "LOCAL" if is_local_model(mid) else "OFF  " if mid == MODEL_OFF else "AGY  "
        lines.append(f"  {rname:<12} [{tag}] {mid}")
    if probe:
        ok, pulled, err = check_ollama_health(host, timeout_s=0.6)
        if ok:
            missing = f"none (run: ollama pull {DEFAULT_LOCAL_MODEL})"
            pulled_txt = ", ".join(pulled[:5]) or missing
            lines.append(f"Ollama ({host}): online | pulled: {pulled_txt}")
        else:
            lines.append(f"Ollama ({host}): offline ({err or 'unreachable'})")
    lines.append("Switch: /model <aspect|all> <id|local|agy> or /model <aspect>")
    return "\n".join(lines)


def _compact_context_for_local(
    state: GameState,
    rules: RulesInterface,
    ctx: dict[str, Any],
) -> dict[str, Any]:
    """Aggressively trim context for small local models (<=8k ctx, fast iGPU/CPU latency)."""
    compact: dict[str, Any] = {}
    for key in (
        "world_name",
        "mode",
        "turn",
        "level_id",
        "level_name",
        "level_kind",
        "level_size",
        "danger",
        "boss",
        "money_name",
        "energy_name",
        "current_altar",
        "interact_key_now",
        "level_up_pending",
        "leveling",
        "ranged_loadout",
        "ability_defs",
        "divine_effects",
        "in_sight",
        "nearby_merchants",
        "last_autopilot_run",
        "patron_god_id",
        "quests",
        "difficulty",
    ):
        if key in ctx and ctx[key] is not None:
            compact[key] = ctx[key]

    compact["ascii_map"] = render_ascii_snapshot(
        state, rules.define(), god_mode=state.god_mode, radius=5
    )

    wc = ctx.get("world_concept")
    if isinstance(wc, dict):
        compact["world_concept"] = {
            k: wc[k] for k in ("name", "premise", "tone") if k in wc
        }

    player_raw = ctx.get("player")
    if isinstance(player_raw, dict):
        p_slim: dict[str, Any] = {
            k: player_raw[k]
            for k in (
                "id",
                "name",
                "race",
                "class",
                "pos",
                "level",
                "xp",
                "gold",
                "needs",
                "statuses",
                "waterskin",
                "stats",
            )
            if k in player_raw
        }
        skills_raw = player_raw.get("skills")
        if isinstance(skills_raw, list):
            trained = [s for s in skills_raw if isinstance(s, dict) and s.get("rank", 0)]
            chosen_sk = trained or skills_raw
            p_slim["skills"] = [
                {
                    "id": s.get("id"),
                    "name": s.get("name"),
                    "rank": s.get("rank", 0),
                }
                for s in chosen_sk
                if isinstance(s, dict)
            ]
        compact["player"] = p_slim

    inv_raw = ctx.get("inventory")
    if isinstance(inv_raw, list):
        compact["inventory"] = [
            {
                "id": it.get("id"),
                "name": it.get("name"),
                "slot": it.get("slot"),
                "equipped": bool(it.get("equipped_slot")),
                "stats_text": it.get("stats_text", ""),
            }
            for it in inv_raw
            if isinstance(it, dict)
        ]

    adj_raw = ctx.get("adjacent_entities")
    if isinstance(adj_raw, list):
        adj_slim: list[dict[str, Any]] = []
        for e in adj_raw[:12]:
            if not isinstance(e, dict):
                continue
            item: dict[str, Any] = {
                "id": e.get("id"),
                "kind": e.get("kind"),
                "name": e.get("name"),
                "x": e.get("x"),
                "y": e.get("y"),
                "distance": e.get("distance"),
            }
            if e.get("kind") == "item":
                item["stats_text"] = e.get("stats_text", "")
            elif e.get("hp") is not None:
                item["hp"] = e.get("hp")
            adj_slim.append(item)
        compact["adjacent_entities"] = adj_slim

    pstat = ctx.get("pantheon_status")
    if isinstance(pstat, list):
        compact["pantheon_status"] = [
            {
                "id": g.get("id"),
                "name": g.get("name"),
                "domain": g.get("domain"),
                "favor": g.get("favor", 0),
                "tier": g.get("tier", ""),
                "is_patron": bool(g.get("is_patron")),
            }
            for g in pstat[:8]
            if isinstance(g, dict)
        ]

    laws = ctx.get("active_laws")
    if isinstance(laws, list):
        compact["active_laws"] = [
            {"title": law.get("title", ""), "text": law.get("text", "")}
            for law in laws[:5]
            if isinstance(law, dict)
        ]

    if isinstance(ctx.get("recent_chronicle"), list):
        compact["recent_chronicle"] = ctx["recent_chronicle"][-3:]
    if isinstance(ctx.get("gm_lore"), list):
        compact["gm_lore"] = ctx["gm_lore"][-5:]
    if isinstance(ctx.get("recent_messages"), list):
        compact["recent_messages"] = ctx["recent_messages"][-5:]
    if isinstance(ctx.get("active_threads"), list):
        compact["active_threads"] = ctx["active_threads"][:3]

    if isinstance(compact.get("in_sight"), list):
        compact["in_sight"] = compact["in_sight"][:20]
    if isinstance(compact.get("nearby_merchants"), list):
        m_slim: list[dict[str, Any]] = []
        for m in compact["nearby_merchants"]:
            if not isinstance(m, dict):
                continue
            stock_raw = m.get("stock")
            stock_slim = (
                [
                    {
                        k: it[k]
                        for k in ("id", "name", "price", "stats_text")
                        if k in it
                    }
                    for it in stock_raw[:15]
                    if isinstance(it, dict)
                ]
                if isinstance(stock_raw, list)
                else []
            )
            entry = {k: m[k] for k in ("id", "name", "pos") if k in m}
            entry["stock"] = stock_slim
            m_slim.append(entry)
        compact["nearby_merchants"] = m_slim

    compact["controls_guide"] = (
        "Move: arrows or 1-9. Wait: . Pickup: , Equip: e Use: q Drop: d "
        "Drink: D Sleep: Z Ability: z Look: x "
        "Altar hub: P (pray/sacrifice/patron/convert/desecrate). "
        "Char: @ Codex: K Log: M Settings: = Chat: / Fold: \\"
    )
    return compact


def pack_chat_context(
    state: GameState,
    rules: RulesInterface,
    *,
    god_mode: bool = False,
) -> dict[str, Any]:
    """Pack comprehensive world, UI, screen, lore, and player context for GM chat."""
    rdef = rules.define()
    level = state.current_level()
    player = state.player()
    radius = max(level.width, level.height) if god_mode else 6
    ctx = pack_gm_context(state, rules, radius=radius, chronicle_limit=12)
    ctx["mode"] = "GOD" if god_mode else "GAMER"
    ctx["level_name"] = level.name
    ctx["level_kind"] = level.kind
    ctx["level_size"] = [level.width, level.height]
    ctx["level_feeling"] = getattr(level, "feeling", "")
    ctx["ascii_map"] = render_ascii_snapshot(state, rdef, god_mode=god_mode, radius=8)
    ctx["recent_messages"] = [
        {"turn": m.turn, "text": m.text, "importance": m.importance}
        for m in state.story_messages()[-12:]
    ]
    ctx["world_concept"] = dict(state.world_concept)
    fights = difficulty.current(state)
    ctx["difficulty"] = f"{fights.name}: {fights.summary}. /difficulty changes it."
    ctx["pantheon"] = [
        {
            "id": str(g.get("id", "")),
            "name": str(g.get("name", "")),
            "domain": str(g.get("domain", "")),
        }
        for g in state.pantheon[:8]
    ]
    ctx["patron_god_id"] = state.patron_god_id
    ctx["pantheon_status"] = [
        {
            "id": str(g.get("id", "")),
            "name": str(g.get("name", "")),
            "domain": str(g.get("domain", "")),
            "profile": resolve_domain_profile(g),
            "perks": DOMAIN_DESCRIPTIONS[resolve_domain_profile(g)],
            "favor": int(state.piety.get(str(g.get("id", "")), 0)),
            "tier": piety_tier(int(state.piety.get(str(g.get("id", "")), 0))).label,
            "is_patron": state.patron_god_id == str(g.get("id", "")),
        }
        for g in state.pantheon[:8]
    ]
    div_eff = compute_divine_effects(state.piety, state.pantheon, state.patron_god_id)
    if div_eff:
        ctx["divine_effects"] = div_eff
    if player.pos is not None and level.tile_at(player.pos[1], player.pos[2]) == "altar":
        _, ax, ay = player.pos
        shattered = is_altar_shattered(state.altar_overrides, level.id, ax, ay)
        agod = (
            None
            if shattered
            else altar_god_for_pos(
                state.pantheon, level.id, ax, ay, overrides=state.altar_overrides
            )
        )
        if shattered:
            ctx["current_altar"] = {"shattered": True, "actions": ["convert_altar"]}
        elif agod is not None:
            agid = str(agod.get("id", ""))
            afav = int(state.piety.get(agid, 0))
            pt = PietyTracker(rdef)
            pray_ok, pray_reason = pt.can_pray(state, agid)
            ctx["current_altar"] = {
                "shattered": False,
                "god_id": agid,
                "god_name": str(agod.get("name", agid)),
                "domain": str(agod.get("domain", "")),
                "profile": resolve_domain_profile(agod),
                "favor": afav,
                "tier": piety_tier(afav).label,
                "is_patron": state.patron_god_id == agid,
                "can_pray": pray_ok,
                "pray_reason": pray_reason,
                "can_swear_patron": afav >= PATRON_MIN_PIETY and state.patron_god_id != agid,
                "actions": [
                    "pray",
                    "sacrifice",
                    "swear_patron",
                    "convert_altar",
                    "desecrate_altar",
                ],
            }
    if "current_altar" in ctx:
        owner = ctx["current_altar"].get("god_id", "")
        ctx["current_altar"]["keys_to_consecrate"] = {
            str(g["name"]): f"j, c, {letter}" for letter, g in gods_to_choose(state.pantheon, owner)
        }
    ctx["gm_lore"] = select_lore_for_context(state, limit=20)
    ctx["quests"] = [
        {"goal": goal(q), "from": q["from"], "next": next_step(state, q)}
        for q in open_quests(state)
    ]
    ctx["known_places"] = known_places(state)
    ctx["derived_stats"] = rules.derive(snapshot_entity(player, state.entities))
    ctx["abilities"] = [
        a["name"] for a in rdef["abilities"] if a["id"] in player.state.get("abilities", ())
    ]
    known_ab_ids = set(player.state.get("abilities", ()))
    ctx["ability_defs"] = [
        {
            "id": str(a["id"]),
            "name": str(a.get("name", a["id"])),
            "targeting": str(a.get("targeting", "self")),
            "range": int(a.get("range", 0) or 0),
            "cost": {
                **a.get("cost", {}),
                "amount": ability_cost(
                    a, player.state, equipment=player.equipment, store=state.entities
                ),
            },
        }
        for a in rdef.get("abilities", ())
        if a.get("id") in known_ab_ids
    ]
    xp_table = rdef.get("xp_table", ())
    hero_level = int(player.stats.get("level", 1))
    ctx["leveling"] = {
        "highest_level": len(xp_table),
        "xp_for_next_level": (
            xp_table[hero_level] if hero_level < len(xp_table) else "none, at the highest level"
        ),
    }
    sp, kp = pending_points(player)
    if sp > 0 or kp > 0:
        ctx["level_up_pending"] = {
            "stat_points": sp,
            "skill_points": kp,
            "trainable_stats": [str(s["id"]) for s in trainable_stats(rdef)],
        }
    from udom.engine.items import (
        ammo_type_label,
        is_launcher,
        item_ammo_type,
        item_qty,
        total_matching_ammo,
    )

    eq_r = state.entities.get(player.equipment.get("ranged", -1))
    eq_m = state.entities.get(player.equipment.get("missile", -1))
    if eq_r is not None and is_launcher(eq_r, rdef):
        atype = item_ammo_type(eq_r, rdef)
        ctx["ranged_loadout"] = {
            "weapon": eq_r.name,
            "ammo_type": atype,
            "ammo_label": ammo_type_label(atype, rdef),
            "total_ammo": total_matching_ammo(player, eq_r, state.entities, rdef),
        }
    elif eq_m is not None:
        ctx["ranged_loadout"] = {
            "weapon": None,
            "ready_to_throw": eq_m.name,
            "total_ammo": item_qty(eq_m),
        }
    ctx["controls_guide"] = UI_CONTROLS_SUMMARY
    ctx["interact_key_now"] = [i.label for i in interactions(state, rdef)] or ["Wait a turn"]
    if god_mode:
        ctx["known_item_templates"] = {
            str(t["id"]): format_item_label(t, rules_def=rdef)
            for t in rdef.get("item_templates", ())
        }
        ctx["known_monster_templates"] = {
            str(t["id"]): str(t["name"]) for t in rdef.get("monster_templates", ())
        }
        ctx["all_level_entities"] = [
            {
                "id": e.id,
                "kind": e.kind,
                "name": e.name,
                "template_id": e.template_id,
                "pos": [e.pos[1], e.pos[2]],
            }
            for e in state.entities.all()
            if e.pos is not None and e.pos[0] == level.id
        ][:50]
    return ctx


def estimate_context_tokens(ctx: dict[str, Any]) -> int:
    """Fast deterministic token estimate (~4 chars/token) for offline or pre-call display."""
    raw = json.dumps(ctx, ensure_ascii=False, separators=(",", ":"))
    return max(1, len(raw) // 4)


def estimate_model_context_tokens(
    state: GameState,
    rules: RulesInterface,
    model: str,
) -> int:
    """Estimate context tokens matching what ``send_chat_message`` sends for ``model``."""
    ctx = pack_chat_context(state, rules, god_mode=state.god_mode)
    if is_local_model(model):
        ctx = _compact_context_for_local(state, rules, ctx)
    return estimate_context_tokens(ctx)


def _fmt_k(n: int) -> str:
    if n >= 10_000:
        return f"{round(n / 1000.0)}k"
    if n >= 1000:
        return f"{n / 1000.0:.1f}k"
    return str(n)


def format_session_status_bar(
    state: GameState,
    budget: BudgetManager | None = None,
    *,
    model: str = "offline",
    context_tokens: int = 0,
    context_window: int | None = None,
) -> str:
    """Compact ``agy``-style status bar with mode, model, context %, tokens, and lore count."""
    mode = "GOD" if state.god_mode else "GAMER"
    win = context_window if context_window is not None else model_context_window(model)
    usage = state.gm_last_usage or (budget.last_usage if budget is not None else {})
    in_tok = int(usage.get("input_tokens", 0) or 0)
    ctx_used = in_tok if in_tok > 0 else max(0, int(context_tokens))
    pct = min(100, int(round((ctx_used / max(1, win)) * 100)))
    out_tok = int(usage.get("output_tokens", 0) or 0)
    cache_tok = int(usage.get("cache_read_tokens", 0) or 0)
    gm_rem = budget.remaining_summary("gm") if budget is not None else "offline"
    tok_part = f"In:{_fmt_k(in_tok)} Out:{_fmt_k(out_tok)}" if in_tok else "Est"
    if cache_tok:
        tok_part += f" C:{_fmt_k(cache_tok)}"
    short_model = model if len(model) <= 18 else model[:15] + "..."
    return (
        f" {mode} | {short_model} | Ctx:{_fmt_k(ctx_used)}/{_fmt_k(win)} ({pct}%) "
        f"| {tok_part} | GM:{gm_rem} | Lore:{len(state.gm_lore)}"
    )


def reveal_entire_level(state: GameState) -> int:
    """Reveal and remember every tile on ``state.current_level()`` (God Mode)."""
    level = state.current_level()
    count = 0
    for y in range(level.height):
        for x in range(level.width):
            level.visible.add((x, y))
            level.memory.add(level.index(x, y))
            count += 1
    return count


def _infer_lore_scope(state: GameState, topic: str, fact: str) -> str:
    low = f"{topic} {fact}".lower()
    if state.world_name and state.world_name.lower() in low:
        return "global"
    for god in state.pantheon:
        gname = str(god.get("name", "")).strip().lower()
        if gname and gname in low:
            return "global"
    if any(kw in low for kw in _GLOBAL_LORE_KEYWORDS):
        return "global"
    return state.current_level_id or "global"


def select_lore_for_context(state: GameState, limit: int = 20) -> list[dict[str, str]]:
    """Return global lore plus lore scoped to the player's current location."""
    cur_lid = state.current_level_id
    scoped = [
        entry
        for entry in state.gm_lore
        if entry.get("scope", "global") in ("global", "", cur_lid)
    ]
    return scoped[-limit:]


def _record_lore(
    state: GameState,
    topic: str,
    fact: str,
    *,
    scope: str | None = None,
) -> bool:
    clean_t = topic.strip()[:48]
    clean_f = fact.strip()[:220]
    if not clean_f:
        return False
    if any(item.get("fact", "").lower() == clean_f.lower() for item in state.gm_lore):
        return False
    resolved_scope = scope if scope is not None else _infer_lore_scope(state, clean_t, clean_f)
    place = ""
    if resolved_scope != "global" and resolved_scope in state.levels:
        place = str(state.levels[resolved_scope].name)
    state.gm_lore.append(
        {
            "topic": clean_t or "World Lore",
            "fact": clean_f,
            "scope": resolved_scope,
            "place": place,
        }
    )
    if len(state.gm_lore) > MAX_LORE_ENTRIES:
        state.gm_lore = state.gm_lore[-MAX_LORE_ENTRIES:]
    return True


def compact_gm_session(
    state: GameState,
    *,
    clear_history: bool = False,
    reason: str = "",
    announce: bool = True,
) -> bool:
    """Reset the active ``agy`` GM session so context refreshes cleanly for the current area."""
    had_state = (
        bool(state.gm_conversation_id)
        or bool(state.gm_last_usage)
        or (clear_history and bool(state.gm_chat_history))
    )
    state.gm_conversation_id = None
    state.gm_last_usage = {}
    if clear_history:
        state.gm_chat_history.clear()
    if announce and reason:
        _append_chat(state, "gm", reason, kind="system")
    return had_state


def _append_chat(
    state: GameState,
    role: str,
    text: str,
    *,
    kind: str = "chat",
    reasoning: str = "",
    thinking_tokens: int = 0,
    art: dict[str, Any] | None = None,
    npc: int | None = None,
) -> None:
    """Add a chat entry. ``npc`` is the creature it is about, by default the one it names."""
    cleaned = text.strip()
    if not cleaned:
        return
    entry: dict[str, Any] = {
        "turn": state.turn,
        "role": role,
        "kind": kind,
        "text": cleaned[:MAX_CHAT_CHARS],
        "level_id": state.current_level_id,
        "seq": state.next_seq(),
    }
    if reasoning:
        entry["reasoning"] = reasoning.strip()[:600]
    if thinking_tokens > 0:
        entry["thinking_tokens"] = int(thinking_tokens)
    if art is not None:
        entry["art"] = art
    if npc is None:
        npc = find_npc(state, entry)
    if npc is not None:
        entry["npc"] = npc
    else:
        item = find_item(state, entry)
        if item:
            entry["item"] = item
    subject = subject_of(entry)
    if art is not None and subject is not None:
        for old in state.gm_chat_history:
            if subject_of(old) == subject:
                old.pop("art", None)  # Its messages need one place to go.
    state.gm_chat_history.append(entry)
    if art is not None:
        # Pixel data is saved with the run, so keep only the newest pictures.
        with_art = [m for m in state.gm_chat_history if "art" in m]
        for old in with_art[:-MAX_STORED_ILLUSTRATIONS]:
            del old["art"]
    if len(state.gm_chat_history) > MAX_CHAT_HISTORY:
        state.gm_chat_history = state.gm_chat_history[-MAX_CHAT_HISTORY:]


def apply_god_ops(
    state: GameState,
    ops: Sequence[Any],
    rules: RulesInterface,
) -> tuple[int, list[str]]:
    """Apply map/entity-editing God Mode ops. HARD-BLOCKED unless ``state.god_mode`` is True."""
    if not state.god_mode:
        return 0, ["God ops are restricted in Gamer Mode. Enable /god first."]

    rdef = rules.define()
    level = state.current_level()
    known_terrain = {str(t["id"]) for t in rdef.get("terrain", ())}
    applied = 0
    notes: list[str] = []

    for raw_op in list(ops)[:12]:
        if not isinstance(raw_op, dict):
            notes.append("Skipped invalid op (not a dict).")
            continue
        name = str(raw_op.get("op", ""))
        if name not in GOD_ALLOWED_OPS:
            notes.append(f"Rejected unknown god op: {name!r}.")
            continue

        if name == "set_difficulty":
            if difficulty.find(str(raw_op.get("level", ""))) is None:
                notes.append("set_difficulty requires level whimsical, heroic or grim.")
                continue
            notes.append(difficulty.change(state, str(raw_op["level"])))
            applied += 1
            continue

        if name == "reveal_all":
            cnt = reveal_entire_level(state)
            notes.append(f"Revealed entire map ({cnt} tiles).")
            applied += 1
            continue

        if name == "transform_terrain":
            pos = raw_op.get("pos")
            tid = str(raw_op.get("terrain") or "")
            if (
                not isinstance(pos, (list, tuple))
                or len(pos) != 2
                or not all(isinstance(v, int) and not isinstance(v, bool) for v in pos)
            ):
                notes.append("transform_terrain requires [x, y].")
                continue
            if tid not in known_terrain:
                notes.append(f"Unknown terrain id: {tid!r}.")
                continue
            tx, ty = int(pos[0]), int(pos[1])
            if not level.in_bounds(tx, ty):
                notes.append(f"Out of bounds: ({tx}, {ty}).")
                continue
            level.set_tile(tx, ty, tid)
            level.visible.add((tx, ty))
            level.memory.add(level.index(tx, ty))
            notes.append(f"Changed ({tx}, {ty}) to {tid}.")
            applied += 1
            continue

        if name == "fill_rect":
            tid = str(raw_op.get("terrain") or "")
            if tid not in known_terrain:
                notes.append(f"Unknown terrain id: {tid!r}.")
                continue
            try:
                x1, y1 = int(raw_op["x1"]), int(raw_op["y1"])
                x2, y2 = int(raw_op["x2"]), int(raw_op["y2"])
            except (KeyError, TypeError, ValueError):
                notes.append("fill_rect requires integer x1, y1, x2, y2.")
                continue
            lo_x, hi_x = max(0, min(x1, x2)), min(level.width - 1, max(x1, x2))
            lo_y, hi_y = max(0, min(y1, y2)), min(level.height - 1, max(y1, y2))
            filled = 0
            for y in range(lo_y, hi_y + 1):
                for x in range(lo_x, hi_x + 1):
                    level.set_tile(x, y, tid)
                    level.visible.add((x, y))
                    level.memory.add(level.index(x, y))
                    filled += 1
            notes.append(f"Filled {filled} tiles ({lo_x},{lo_y})..({hi_x},{hi_y}) with {tid}.")
            applied += 1
            continue

        res = apply_ops(state, [raw_op], rdef)
        if res.applied:
            applied += res.applied
            notes.append(f"Applied {name}.")
            if res.xp_granted:
                from udom.engine.actions import check_level_up

                check_level_up(state, state.player(), rules)
        for err in res.rejected:
            notes.append(f"{err.op}: {err.reason}")

    return applied, notes


def _format_lore_list(state: GameState) -> str:
    if not state.gm_lore:
        return (
            "No extra GM lore recorded yet. "
            "Ask about any place, god, or mystery to create canon."
        )
    lines: list[str] = []
    for e in state.gm_lore:
        topic = str(e.get("topic", "Lore"))
        place = str(e.get("place", "")).strip()
        label = f"{topic} @ {place}" if place and e.get("scope", "global") != "global" else topic
        lines.append(f"- [{label}] {e.get('fact', '')}")
    return "\n".join(lines)


def handle_chat_command(
    state: GameState,
    text: str,
    rules: RulesInterface,
    *,
    budget: BudgetManager | None = None,
    model: str = "offline",
) -> dict[str, Any] | None:
    """Handle instant slash commands. Returns response dict, or ``None`` for normal chat."""
    stripped = text.strip()
    if not stripped.startswith("/"):
        wanted = difficulty.asked_for(stripped)
        if not wanted:
            return None
        stripped = f"/difficulty {wanted}"
    parts = stripped.split()
    cmd = parts[0].lower()
    args = parts[1:]

    if cmd == "/comment":
        # Signal caller to run commentary prompt instead of instant reply.
        return None

    if cmd == "/autopilot" or (cmd == "/help" and args and args[0].lower() == "autopilot"):
        return {"reply": format_autopilot_help(), "kind": "system", "applied": 0, "notes": []}

    if cmd == "/help":
        reply = (
            "GM Session Commands:\n"
            "  /comment | /compact | /clear\n"
            "  /library [sync | share on|off]\n"
            "  /draw [new] [subj] | /view | /autoart [on|off] | /pixelart [on|off] | /deco\n"
            "  /web [subj] copies a prompt to draw on the web | /import [file] adds the picture\n"
            "  /web hero does the same for your turning picture on the character screen (@)\n"
            "  /context | /model [aspect] [id|local|agy|roles] | /think | /lore | /god\n"
            "  /quests [drop N] | /difficulty [level]\n"
            "  Keys: \\ (fold), Tab/ESC (map), Up/Dn (hist), Ctrl+W/U/K/A/E, PgUp/PgDn\n"
            '  Autopilot: /autopilot for full list (zero-LLM & AI); '
            '"explore", "loot", "continue" (any key stops)\n'
            "  /autopilot go [goal]: the GM plays (level 10, quest, survive...)\n"
            "God Mode only:\n"
            "  /reveal | /heal | /xp <N> | /tp <x> <y> | /tile <x> <y> <terrain>\n"
            "  /spawn <tpl> [x y] | /give <tpl> | /stat <id> <val>\n\n"
            f"Game Controls: {UI_CONTROLS_SUMMARY}"
        )
        return {"reply": reply, "kind": "system", "applied": 0, "notes": []}

    if cmd == "/context":
        est = estimate_model_context_tokens(state, rules, model)
        win = model_context_window(model)
        usage = (
            state.gm_last_usage
            if is_local_model(model)
            else (state.gm_last_usage or (budget.last_usage if budget is not None else {}))
        )
        conv = state.gm_conversation_id or "(none — starts on next live message)"
        rem = budget.remaining_summary("gm") if budget is not None else "offline"
        art_rem = budget.remaining_summary("illustration") if budget is not None else "offline"
        tot = budget.total_tokens_all() if budget is not None else 0
        cached = budget.total_cached_tokens_all() if budget is not None else 0
        local = budget.total_local_tokens_all() if budget is not None else 0
        _, grp_name = model_quota_group(model)
        reply = (
            f"Mode: {'GOD' if state.god_mode else 'GAMER'} | "
            f"Difficulty: {difficulty.current(state).name} | "
            f"Model: {model_display_name(model)} ({grp_name})\n"
            f"Session ID: {conv}\n"
            f"Context: {_fmt_k(max(est, int(usage.get('input_tokens', 0) or 0)))} / "
            f"{_fmt_k(win)} tokens | Last usage: in={usage.get('input_tokens', 0)} "
            f"out={usage.get('output_tokens', 0)} think={usage.get('thinking_tokens', 0)} "
            f"cache={usage.get('cache_read_tokens', 0)}\n"
            f"GM calls remaining: {rem} | Illustration calls remaining: {art_rem}\n"
            f"Cumulative run tokens: {tot} new, plus {cached} cached, {local} local\n"
            f"Lore facts: {len(state.gm_lore)} | Chat messages: {len(state.gm_chat_history)}"
        )
        return {"reply": reply, "kind": "system", "applied": 0, "notes": []}

    if cmd in ("/compact", "/new"):
        compact_gm_session(state, clear_history=False, announce=False)
        place = state.current_level().name
        return {
            "reply": (
                f"GM session compacted for {place}. "
                "Context reset; world state, /lore, and visible chat kept."
            ),
            "kind": "system",
            "applied": 0,
            "notes": [],
        }

    if cmd == "/clear":
        compact_gm_session(state, clear_history=True, announce=False)
        return {
            "reply": (
                "GM session and chat history cleared (world state and /lore preserved)."
            ),
            "kind": "system",
            "applied": 0,
            "notes": [],
        }

    if cmd == "/lore":
        return {"reply": _format_lore_list(state), "kind": "lore", "applied": 0, "notes": []}

    if cmd in ("/quests", "/quest"):
        dropping = len(args) >= 2 and args[0].lower() == "drop"
        reply = drop(state, args[1]) if dropping else describe(state)
        return {"reply": reply, "kind": "system", "applied": 0, "notes": []}

    if cmd == "/difficulty":
        reply = difficulty.change(state, args[0] if args else "")
        return {"reply": reply, "kind": "system", "applied": 0, "notes": []}

    if cmd == "/god":
        target = args[0].lower() if args else ("off" if state.god_mode else "on")
        if target in ("on", "true", "1"):
            state.god_mode = True
            cnt = reveal_entire_level(state)
            msg = (
                f"GOD MODE ENABLED. Entire map revealed ({cnt} tiles). "
                "You may inspect and edit anything on this level."
            )
            state.add_message("God Mode enabled.", importance="high")
            return {"reply": msg, "kind": "god", "applied": 1, "notes": [msg]}
        if target in ("off", "false", "0"):
            state.god_mode = False
            msg = "God Mode disabled. Returned to Gamer Mode (map edits restricted)."
            state.add_message("God Mode disabled.", importance="normal")
            return {"reply": msg, "kind": "god", "applied": 0, "notes": [msg]}
        return {"reply": "Usage: /god [on|off]", "kind": "system", "applied": 0, "notes": []}

    god_cmds = {"/reveal", "/heal", "/xp", "/tp", "/tile", "/spawn", "/give", "/stat"}
    if cmd in god_cmds:
        if not state.god_mode:
            return {
                "reply": "Restricted in Gamer Mode. Use /god to enable God Mode.",
                "kind": "system",
                "applied": 0,
                "notes": [],
            }
        player = state.player()
        px, py = (player.pos[1], player.pos[2]) if player.pos is not None else (0, 0)
        ops: list[dict[str, Any]] = []
        if cmd == "/reveal":
            ops.append({"op": "reveal_all"})
        elif cmd == "/heal":
            ops.append({"op": "heal", "target": player.id, "amount": 9999})
        elif cmd == "/xp" and args:
            try:
                ops.append({"op": "grant_xp", "target": player.id, "amount": max(0, int(args[0]))})
            except ValueError:
                return {"reply": "Usage: /xp <amount>", "kind": "system", "applied": 0, "notes": []}
        elif cmd == "/tp" and len(args) >= 2:
            try:
                ops.append({"op": "move", "target": player.id, "pos": [int(args[0]), int(args[1])]})
            except ValueError:
                return {"reply": "Usage: /tp <x> <y>", "kind": "system", "applied": 0, "notes": []}
        elif cmd == "/tile" and len(args) >= 3:
            try:
                ops.append(
                    {
                        "op": "transform_terrain",
                        "pos": [int(args[0]), int(args[1])],
                        "terrain": args[2],
                    }
                )
            except ValueError:
                return {
                    "reply": "Usage: /tile <x> <y> <terrain>",
                    "kind": "system",
                    "applied": 0,
                    "notes": [],
                }
        elif cmd == "/spawn" and args:
            try:
                sx = int(args[1]) if len(args) >= 3 else px + 1
                sy = int(args[2]) if len(args) >= 3 else py
            except ValueError:
                return {
                    "reply": "Usage: /spawn <template_id> [x y]",
                    "kind": "system",
                    "applied": 0,
                    "notes": [],
                }
            ops.append({"op": "spawn", "template_id": args[0], "pos": [sx, sy]})
        elif cmd == "/give" and args:
            cnt = 1
            if len(args) >= 2:
                try:
                    cnt = max(1, min(20, int(args[1])))
                except ValueError:
                    cnt = 1
            ops.append(
                {
                    "op": "give_item",
                    "target": player.id,
                    "template_id": args[0],
                    "count": cnt,
                }
            )
        elif cmd == "/stat" and len(args) >= 2:
            try:
                ops.append(
                    {
                        "op": "set_stat",
                        "target": player.id,
                        "stat": args[0],
                        "value": float(args[1]),
                    }
                )
            except ValueError:
                return {
                    "reply": "Usage: /stat <id> <value>",
                    "kind": "system",
                    "applied": 0,
                    "notes": [],
                }
        else:
            return {
                "reply": f"Incomplete arguments for {cmd}. See /help.",
                "kind": "system",
                "applied": 0,
                "notes": [],
            }
        applied, notes = apply_god_ops(state, ops, rules)
        return {
            "reply": " ".join(notes) if notes else "Done.",
            "kind": "god",
            "applied": applied,
            "notes": notes,
        }

    return {
        "reply": f"Unknown command {cmd!r}. Try /help.",
        "kind": "system",
        "applied": 0,
        "notes": [],
    }


def item_note(open_item: dict[str, Any] | None) -> str:
    """Return what to add to a message written on an item's page, so that "it" is clear."""
    if not open_item:
        return ""
    return (
        f"\n(The player has the page of {open_item['name']} open, item_id {open_item['id']}. "
        '"It" and "this" mean that item.)'
    )


_ITEM_ADVICE = (
    "\n(`open_item` in the context says what the page shows. If the player asks for advice, "
    'compare it with their other things and name one short order they can type, like "equip it". '
    "Act only on a clear order.)"
)


def _offline_reply(
    state: GameState,
    user_text: str,
    rules: RulesInterface,
    open_item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """World-aware offline GM fallback answering UI, screen, lore, and God requests."""
    low = user_text.lower()
    level = state.current_level()
    player = state.player()
    god_ops: list[dict[str, Any]] = []
    new_lore: list[dict[str, str]] = []

    if state.god_mode and ("reveal" in low or "open the map" in low or "show everything" in low):
        god_ops.append({"op": "reveal_all"})
        return {
            "reply": f"The veil parts across {level.name}; every tile lies open to your sight.",
            "new_lore": [],
            "god_ops": god_ops,
        }
    if state.god_mode and "heal me" in low:
        god_ops.append({"op": "heal", "target": player.id, "amount": 9999})
        return {
            "reply": "Your wounds close completely under your will.",
            "new_lore": [],
            "god_ops": god_ops,
        }
    if not state.god_mode and any(
        k in low
        for k in ("reveal map", "open the map", "god mode", "spawn ", "teleport", "heal me")
    ):
        return {
            "reply": (
                "Editing the map, revealing hidden tiles, or granting cheats is restricted in "
                "Gamer Mode. Type /god on if you want to enter God Mode."
            ),
            "new_lore": [],
            "god_ops": [],
        }

    # Without a model the handbook itself is the answer to "how do I ...?".
    asks = re.search(r"\b(how|why|what|where|when|can i|explain|help)\b", low)
    if asks and not open_item and not re.search(r"\b(keys?|controls?|ui)\b", low):
        found = look_up(state, rules, user_text, limit=1)
        if found:
            quest = current_quest(state)
            step = f"Your quest: {next_step(state, quest)}\n\n" if quest and "quest" in low else ""
            return {"reply": step + found[0], "new_lore": [], "god_ops": []}

    if re.search(r"\b(keys?|controls?|exit|leave|ui|how do i|level)\b", low):
        return {"reply": UI_CONTROLS_SUMMARY, "new_lore": [], "god_ops": []}

    if open_item:
        return {
            "reply": (
                f"{open_item['name']}: {open_item['details']}. Without live AI I can only carry "
                'out plain orders, like "equip it", "use it" or "drop it".'
            ),
            "new_lore": [],
            "god_ops": [],
        }

    if any(k in low for k in ("lore", "history", "story", "why", "who", "origin")):
        wname = state.world_name
        fact = (
            f"Travelers in {level.name} whisper that the stones of {wname} "
            f"remember oaths spoken near altars before the player arrived."
        )
        new_lore.append({"topic": level.name, "fact": fact})
        return {
            "reply": f"{fact} (Offline note recorded into /lore; enable live AI for richer tales.)",
            "new_lore": new_lore,
            "god_ops": [],
        }

    # Screen commentary / default observation.
    nearby = [
        e.name
        for e in state.entities.actors_on(level.id)
        if e.id != player.id
        and e.pos is not None
        and (state.god_mode or (e.pos[1], e.pos[2]) in level.visible)
    ]
    near_txt = ", ".join(nearby[:5]) if nearby else "no other souls in sight"
    story = state.story_messages()
    last_msg = story[-1].text if story else "silence"
    return {
        "reply": (
            f"You stand in {level.name} (danger {level.danger}, turn {state.turn}) of "
            f"{state.world_name}. Nearby: {near_txt}. Last event: '{last_msg}'. "
            "Ask about controls, lore, or enable /god to reshape this map."
        ),
        "new_lore": [],
        "god_ops": [],
    }


def handover_model(provider: AIProvider | None, model: str) -> str:
    """Return the online model that can take over from the local ``model``, or ``""``."""
    find = getattr(provider, "handover_model", None)
    return str(find("gm")) if is_local_model(model) and callable(find) else ""


def _ask_for_order(
    state: GameState,
    rules: RulesInterface,
    prompt_id: str,
    *,
    provider: AIProvider,
    budget: BudgetManager | None,
    model: str,
    **fields: str,
) -> dict[str, Any]:
    """Return the GM model's still unchecked ``autopilot`` steps in a dict, or an empty one."""
    req = AIRequest(
        role="gm",
        kind="gm_order",
        # Only the local schema ties each action to its own fields, with `anyOf`.
        schema_id="gm_order" if is_local_model(model) else "gm_order_flat",
        prompt=render_prompt(prompt_id, context=order_context(state, rules), **fields),
        model=model,
        max_latency_s=30.0,
    )
    try:
        resp = _call_provider(provider, req)
    except Exception:  # like the chat itself: a failed call must not end the game
        return {}
    if budget is not None:
        budget.record("gm", resp.usage)
        state.budget = budget.to_dict()
    data = resp.data if resp.error is None and isinstance(resp.data, dict) else {}
    return {"autopilot": data["steps"]} if data.get("steps") else {}


def repair_order(
    state: GameState,
    user_text: str,
    rejected: Any,
    problem: str,
    rules: RulesInterface,
    *,
    provider: AIProvider,
    budget: BudgetManager | None = None,
    model: str,
) -> dict[str, Any]:
    """Ask ``model`` once to correct its refused order. The prompt is short and has no history."""
    return _ask_for_order(
        state,
        rules,
        "gm_order_repair",
        provider=provider,
        budget=budget,
        model=model,
        user_message=user_text.strip(),
        rejected=json.dumps(rejected, sort_keys=True)[:600],
        problem=problem,
    )


_QUESTION_WORDS = frozenset(
    "am are did do does how is should was were what when where which who whose why".split()
)


def _is_question(text: str) -> bool:
    """Whether ``text`` asks something. "Can you ...?" may still be an order."""
    words = re.findall(r"[a-z]+", text.lower())
    if not words or words[0] not in _QUESTION_WORDS:
        return False
    if words[:2] in (["how", "about"], ["why", "don"], ["why", "not"]):
        return False
    # "Do a loot run" is an order.
    return words[0] != "do" or text.rstrip().endswith("?") or words[1:2] in (["i"], ["you"], ["we"])


def local_order(
    state: GameState,
    user_text: str,
    rules: RulesInterface,
    *,
    provider: AIProvider,
    budget: BudgetManager | None = None,
    model: str,
) -> dict[str, Any]:
    """Ask a local ``model`` only which actions the player wants. Empty if it finds none.

    Small models do this far better than they fill in the full chat answer.
    """
    recent = [m for m in state.gm_chat_history if m.get("role") in ("user", "gm")][-4:]
    return _ask_for_order(
        state,
        rules,
        "gm_order",
        provider=provider,
        budget=budget,
        model=model,
        user_message=user_text.strip(),
        history="\n".join(f"{m['role']}: {str(m['text'])[:160]}" for m in recent) or "(none)",
    )


def send_chat_message(
    state: GameState,
    user_text: str,
    rules: RulesInterface,
    *,
    provider: AIProvider | None = None,
    budget: BudgetManager | None = None,
    model: str = "gemini-helium-low",
    show_reasoning: bool = False,
    can_illustrate: bool = False,
    can_draw: bool = True,
    picture_status: str = "",
    can_walk: bool = False,
    handover: bool = False,
    last_run: dict[str, Any] | None = None,
    open_item: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Process one user turn in the Game Master session chat.

    With ``handover``, ``user_text`` is already in the chat and another model failed at it.
    ``last_run`` is the autopilot's report on what it did last. ``open_item`` is the item whose
    page the player writes from, with its ``id``, ``name`` and ``details``.

    Without ``can_draw``, pictures only come from the library, and the GM must say so.
    ``picture_status`` tells which pictures exist and which web prompt waits.

    The result's ``illustration`` is a picture subject the caller should draw, or empty.
    Its ``autopilot`` is an unchecked order to walk the hero, or ``None``.
    """
    picture_rules = "Omit `illustration`."
    if can_illustrate:
        picture_rules = ILLUSTRATION_INSTRUCTION + ("" if can_draw else NO_DRAWING_INSTRUCTION)
    if picture_status:
        picture_rules += PICTURE_STATUS_INSTRUCTION + picture_status
    cleaned = user_text.strip()
    if not cleaned:
        return {"reply": "", "used_ai": False}

    cmd_res = None
    if not handover:
        _append_chat(state, "user", cleaned, kind="chat")
        cmd_res = handle_chat_command(state, cleaned, rules, budget=budget, model=model)
    if cmd_res is not None:
        _append_chat(state, "gm", str(cmd_res["reply"]), kind=str(cmd_res.get("kind", "system")))
        return {**cmd_res, "used_ai": False}

    effective_msg = (
        "Comment briefly on what is currently happening on screen and nearby dangers or hooks."
        if cleaned.lower() == "/comment"
        else cleaned
    )
    if handover:
        effective_msg += (
            "\n(A smaller model failed to turn this into a valid `autopilot`. "
            "Its last reply had no effect. Carry the order out.)"
        )

    payload: dict[str, Any] | None = None
    used_ai = False
    thinking_tokens = 0
    reasoning_text = ""
    provider_error = ""
    can_call = provider is not None and not state.offline_mode
    # Small models add an action to plain questions too, which would walk the hero away.
    only_asks = is_local_model(model) and not handover and _is_question(cleaned)
    may_act = can_walk and not only_asks
    if (
        can_call
        and provider is not None
        and may_act
        and is_local_model(model)
        and not (state.god_mode or handover or cleaned.startswith("/"))
    ):
        found = local_order(
            state,
            cleaned + item_note(open_item),
            rules,
            provider=provider,
            budget=budget,
            model=model,
        )
        if found:
            payload = {"reply": "On it.", **found}
            used_ai = True
    if can_call and provider is not None and payload is None:
        win = model_context_window(model)
        prev_in = int((state.gm_last_usage or {}).get("input_tokens", 0) or 0)
        if state.gm_conversation_id and prev_in >= int(win * AUTO_COMPACT_THRESHOLD):
            pct = min(100, int(round(prev_in / max(1, win) * 100)))
            compact_gm_session(
                state,
                clear_history=False,
                reason=(
                    f"GM context reached {pct}% — started a fresh session for "
                    f"{state.current_level().name}."
                ),
                announce=True,
            )
        ctx = pack_chat_context(state, rules, god_mode=state.god_mode)
        local_mode = is_local_model(model)
        if can_walk:
            ctx["in_sight"] = in_sight(state, rules.define())
            merchants = nearby_merchants(state, rules)
            if merchants:
                ctx["nearby_merchants"] = merchants
        if last_run:
            ctx["last_autopilot_run"] = last_run
        if local_mode:
            ctx = _compact_context_for_local(state, rules, ctx)
        asked = effective_msg
        if open_item:
            ctx["open_item"] = open_item
            asked += item_note(open_item) + _ITEM_ADVICE
        convo_msgs = [m for m in state.gm_chat_history if m.get("kind") != "narrator"]
        asked_before = [str(m["text"]) for m in convo_msgs if m.get("role") == "user"][:-1]
        pages = look_up(
            state, rules, cleaned, "".join(asked_before[-1:]), limit=2 if local_mode else 3
        )
        if pages:
            ctx["handbook"] = pages
        cur_lid = state.current_level_id
        local_msgs = [m for m in convo_msgs if m.get("level_id") in (None, "", cur_lid)]
        hist_cap = 4 if local_mode else 10
        if len(local_msgs) < 3:
            prior_msgs = [m for m in convo_msgs if m.get("level_id") not in (None, "", cur_lid)]
            chosen_msgs = [*prior_msgs[-2:], *local_msgs][-hist_cap:]
        else:
            chosen_msgs = local_msgs[-hist_cap:]
        hist_lines = [
            f"{m.get('role', 'user').upper()}: {str(m.get('text', ''))[:240]}"
            if local_mode
            else f"{m.get('role', 'user').upper()}: {m.get('text', '')}"
            for m in chosen_msgs
        ]
        reasoning_hint = (
            "Also populate `reasoning` with a concise 1-3 sentence summary of your reasoning."
            if show_reasoning
            else "Omit `reasoning`."
        )
        ctx_json = (
            json.dumps(ctx, sort_keys=True, separators=(",", ":"))
            if local_mode
            else json.dumps(ctx, sort_keys=True)
        )
        if local_mode:
            prompt = render_prompt(
                "gm_chat_local",
                mode="GOD" if state.god_mode else "GAMER",
                mode_rules=_LOCAL_GOD_MODE_RULES if state.god_mode else _LOCAL_GAMER_MODE_RULES,
                context=ctx_json,
                history="\n".join(hist_lines) or "(start of conversation)",
                user_message=asked,
                reasoning_instruction=reasoning_hint,
                illustration_instruction=picture_rules,
                autopilot_instruction=AUTOPILOT_INSTRUCTION if may_act else "Omit `autopilot`.",
            )
        else:
            prompt = render_prompt(
                "gm_chat",
                mode="GOD" if state.god_mode else "GAMER",
                context=ctx_json,
                history="\n".join(hist_lines) or "(start of conversation)",
                user_message=asked,
                reasoning_instruction=reasoning_hint,
                illustration_instruction=picture_rules,
                autopilot_instruction=AUTOPILOT_INSTRUCTION if may_act else "Omit `autopilot`.",
            )
        req = AIRequest(
            role="gm",
            kind="gm_chat",
            schema_id="gm_chat",
            prompt=prompt,
            model=model,
            max_latency_s=90.0 if local_mode else 35.0,
            conversation_id=None if local_mode else state.gm_conversation_id,
            keep_session=not local_mode,
        )
        try:
            resp = _call_provider(provider, req)
            if budget is not None:
                budget.record("gm", resp.usage)
                state.budget = budget.to_dict()
            if resp.usage and isinstance(resp.usage, dict):
                state.gm_last_usage = {
                    str(k): int(v)
                    for k, v in resp.usage.items()
                    if isinstance(v, (int, float))
                }
                thinking_tokens = int(resp.usage.get("thinking_tokens", 0) or 0)
            if getattr(resp, "conversation_id", None):
                state.gm_conversation_id = str(resp.conversation_id)
            if resp.error is None and isinstance(resp.data, dict) and resp.data.get("reply"):
                payload = resp.data
                used_ai = True
            elif resp.error:
                provider_error = str(resp.error)
        except Exception as exc:
            payload = None
            provider_error = str(exc)

    if payload is None:
        if is_local_model(model) and provider_error:
            err_low = provider_error.lower()
            if "timed out" in err_low or "timeout" in err_low:
                msg = (
                    f"Local LLM ({model}) timed out. Try again (first reply warms the model), "
                    "check GPU/CPU load, or switch with '/model agy'."
                )
            else:
                tag = strip_local_prefix(model)
                msg = (
                    f"Local LLM ({model}) failed: {provider_error} "
                    f"Run 'python3 tools/dev.py local-ai --model {tag}' to install/pull it, "
                    "or switch with '/model agy'."
                )
            payload = {"reply": msg, "new_lore": [], "god_ops": []}
        else:
            payload = _offline_reply(state, effective_msg, rules, open_item)

    if not may_act:
        payload.pop("autopilot", None)
    raw_reply = str(payload.get("reply", "")).strip()
    reply = (
        sanitize_ai_prose(raw_reply, collapse_whitespace=False)
        if raw_reply.startswith(("```", "{"))
        else raw_reply
    )
    if reply:
        reply = annotate_item_mentions(reply, state, rules.define())
    only_words = bool(
        is_local_model(model)
        and used_ai
        and can_walk
        and not payload.get("autopilot")
        and not state.god_mode
        and _LOCAL_FAKE_ACTION_RE.search(raw_reply)
    )
    if only_words and not handover_model(provider, model):
        reply = (
            f"{reply}\n"
            "[Local model replied in prose without issuing an autopilot action — "
            "your hero did not move. Try a direct order like 'descend', 'walk north', "
            "'equip <item>', or switch with '/model agy'.]"
        )
    if payload.get("reasoning"):
        reasoning_text = sanitize_ai_prose(str(payload["reasoning"]))
    lore_added = 0
    for item in payload.get("new_lore", ()) or ():
        if isinstance(item, dict) and _record_lore(
            state, str(item.get("topic", "World Lore")), str(item.get("fact", ""))
        ):
            lore_added += 1

    illustration = payload.get("illustration") if can_illustrate else None
    notes: list[str] = []
    god_ops = payload.get("god_ops")
    applied = 0
    if isinstance(god_ops, list) and god_ops:
        if state.god_mode:
            applied, notes = apply_god_ops(state, god_ops, rules)
        else:
            notes.append("Blocked god_ops in Gamer Mode.")

    if reply:
        _append_chat(
            state,
            "gm",
            reply,
            kind="chat",
            reasoning=reasoning_text,
            thinking_tokens=thinking_tokens,
        )
    if lore_added:
        _append_chat(
            state,
            "gm",
            f"Recorded {lore_added} new lore fact(s) into /lore.",
            kind="lore",
        )
    if notes:
        _append_chat(state, "gm", " | ".join(notes), kind="god" if state.god_mode else "system")

    return {
        "reply": reply,
        "used_ai": used_ai,
        "lore_added": lore_added,
        "applied": applied,
        "notes": notes,
        "illustration": illustration.strip() if isinstance(illustration, str) else "",
        "autopilot": payload.get("autopilot"),
        "only_words": only_words,
    }
