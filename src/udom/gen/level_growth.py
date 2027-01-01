"""Level-up universe growth: mint new creatures and stat/skill-boosted gear per level."""

from __future__ import annotations

import asyncio
import copy
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import AIProvider, AIRequest, role_is_off
from udom.engine.items import format_item_stats, item_ammo_type
from udom.engine.rng import Rng, derive_seed
from udom.engine.skills import SKILLS, skill_bonus_key
from udom.engine.universe import grow_saved_universe
from udom.rules.client import RulesInterface
from udom.rules.content import (
    COLORS,
    KINDS,
    MAX_DESC,
    MAX_NAME,
    _name,
    _text,
    infer_tech_era,
    name_fits_slot,
)
from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState

KEY = "level_growth"
_CORE_ATTRS: tuple[str, ...] = ("str", "dex", "con", "int", "wil", "cha", "luck")
_GUN_ERAS: frozenset[str] = frozenset({"blackpowder", "modern", "scifi"})

_CREATURE_PREFIXES: dict[str, tuple[str, ...]] = {
    "ancient": ("Bronze", "Ochre", "Salt", "Sun", "Dust", "Ash"),
    "medieval": ("Gilded", "Cinder", "Hollow", "Iron", "Blighted", "Elder"),
    "blackpowder": ("Cinder", "Brine", "Rusted", "Brass", "Powder", "Gale"),
    "modern": ("Irradiated", "Rusted", "Scrap", "Feral", "Gutter", "Volt"),
    "scifi": ("Chrome", "Pulse", "Arc", "Phase", "Reactor", "Null"),
}
_CREATURE_NOUNS: dict[str, tuple[str, ...]] = {
    "ancient": ("Stalker", "Jackal", "Golem", "Warden", "Serpent", "Hunter"),
    "medieval": ("Warden", "Stalker", "Reaver", "Fiend", "Hound", "Sentinel"),
    "blackpowder": ("Corsair", "Hound", "Drifter", "Brute", "Sniper", "Reaper"),
    "modern": ("Raider", "Stalker", "Hound", "Scav", "Brute", "Mutant"),
    "scifi": ("Drone", "Stalker", "Sentinel", "Striker", "Wraith", "Hulk"),
}
_ITEM_PREFIXES: dict[str, tuple[str, ...]] = {
    "ancient": ("Heroic", "Gilded", "Ochre", "Mythic", "Forged", "Sacred"),
    "medieval": ("Masterwork", "Elder", "Gilded", "Runed", "Tempered", "Blessed"),
    "blackpowder": ("Captains", "Brass", "Gilded", "Rifled", "Engraved", "Hardy"),
    "modern": ("Tactical", "Veteran", "Custom", "Hardened", "Field", "Apex"),
    "scifi": ("Mk-II", "Quantum", "Overclocked", "Precision", "Prime", "Synth"),
}
_SLOT_SPECS: tuple[tuple[str, str, str, dict[str, str]], ...] = (
    ("weapon", "main_hand", "/", {"medieval": "Blade", "modern": "Machete", "scifi": "Vibroblade"}),
    ("weapon", "ranged", "}", {"medieval": "Longbow", "modern": "Carbine", "scifi": "Pulse Rifle"}),
    ("armor", "body", "[", {"medieval": "Cuirass", "modern": "Rig", "scifi": "Carapace"}),
    ("armor", "head", "[", {"medieval": "Helm", "modern": "Visor", "scifi": "Optic Helm"}),
    ("armor", "feet", "[", {"medieval": "Boots", "modern": "Greaves", "scifi": "Mag-Boots"}),
    (
        "shield",
        "off_hand",
        ")",
        {"medieval": "Buckler", "modern": "Riot Shield", "scifi": "Deflector"},
    ),
    ("ring", "ring_l", "=", {"medieval": "Signet", "modern": "Band", "scifi": "Coil Ring"}),
    ("ring", "ring_r", "=", {"medieval": "Seal", "modern": "Tracker Band", "scifi": "Data Ring"}),
    ("amulet", "neck", '"', {"medieval": "Talisman", "modern": "Dogtag", "scifi": "Core Pendant"}),
)
_AIS: tuple[str, ...] = ("chase", "pack", "ranged_kite", "wander", "flee_low_hp")
_CREATURE_GLYPHS: tuple[str, ...] = ("s", "r", "h", "d", "k", "W", "T", "V", "G", "D", "O")


def _era_bucket(tech_era: str) -> str:
    if tech_era in _GUN_ERAS:
        return "scifi" if tech_era == "scifi" else "modern"
    return "medieval"


def _skill_display(skill_id: str, tech_era: str) -> str:
    use_guns = tech_era in _GUN_ERAS
    for sk in SKILLS:
        if sk.id == skill_id:
            return sk.gun_name if use_guns else sk.name
    return skill_id.replace("_", " ").title()


def _unique_id(prefix: str, level: int, idx: int, taken: set[str]) -> str:
    base = f"{prefix}_lv{level}_{idx}"
    cand = base
    n = 1
    while cand in taken:
        cand = f"{base}_{n}"
        n += 1
    taken.add(cand)
    return cand


def _unique_name(name: str, taken: set[str]) -> str:
    clean = _name(name, MAX_NAME) or "Relic"
    if clean.lower() not in taken:
        taken.add(clean.lower())
        return clean
    for suffix in (" II", " III", " IV", " V"):
        cand = _name(clean[: MAX_NAME - len(suffix)].rstrip() + suffix, MAX_NAME)
        if cand and cand.lower() not in taken:
            taken.add(cand.lower())
            return cand
    return clean


def _pick_n(rng: Rng, items: list[str], count: int) -> list[str]:
    pool = list(items)
    rng.shuffle(pool)
    return pool[: max(0, min(count, len(pool)))]


def _available_ammo_types(rules_def: Mapping[str, Any]) -> list[str]:
    types: list[str] = []
    for tpl in rules_def.get("item_templates", ()):
        atype = item_ammo_type(tpl, rules_def)
        if atype and atype not in types:
            types.append(atype)
    return types


def plan_level_growth(
    state: GameState,
    rules_def: Mapping[str, Any],
    new_level: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build deterministic creature and boosted-item blueprints for ``new_level``."""
    lvl = max(2, int(new_level))
    rng = Rng(derive_seed(state.seed, f"level_growth:{lvl}"))
    wc = state.world_concept if isinstance(state.world_concept, dict) else {}
    tech_era = str(rules_def.get("tech_era") or infer_tech_era(wc, state.world_name))
    bucket = _era_bucket(tech_era)

    taken_item_ids = {str(t["id"]) for t in rules_def.get("item_templates", ())}
    taken_item_names = {str(t.get("name", "")).lower() for t in rules_def.get("item_templates", ())}
    taken_mon_ids = {str(t["id"]) for t in rules_def.get("monster_templates", ())}
    taken_mon_names = {
        str(t.get("name", "")).lower() for t in rules_def.get("monster_templates", ())
    }

    # --- 2 new creatures scaled around new_level and new_level + 1 ---
    creatures: list[dict[str, Any]] = []
    cprefs = _CREATURE_PREFIXES.get(tech_era, _CREATURE_PREFIXES["medieval"])
    cnouns = _CREATURE_NOUNS.get(tech_era, _CREATURE_NOUNS["medieval"])
    colors = sorted(COLORS)
    for idx in range(2):
        danger = max(1, min(20, lvl + idx))
        ai = rng.choice(list(_AIS))
        hp = int(round(6 + danger * 5.2 + rng.randint(0, max(2, danger))))
        atk = int(round(2 + danger * 1.45 + rng.randint(0, 1)))
        armor = max(0, (danger - 1) // 2 + rng.randint(0, 1))
        spd = rng.randint(85, 120)
        xp_val = int(round(12 + danger * 14 + danger * danger * 0.6))
        cid = _unique_id("foe", lvl, idx + 1, taken_mon_ids)
        cname = _unique_name(f"{rng.choice(cprefs)} {rng.choice(cnouns)}", taken_mon_names)
        kind = rng.choice(list(KINDS))
        tags = [kind]
        if ai == "ranged_kite":
            tags.append("ranged")
        elif ai == "pack":
            tags.append("pack")
        if danger >= 6 and rng.randint(1, 3) == 1:
            tags.append(rng.choice(["poison", "bleed", "fire", "regen"]))
        creatures.append(
            {
                "slot": f"c{idx + 1}",
                "id": cid,
                "name": cname,
                "desc": f"A tier-{danger} threat emerging as the frontier intensifies.",
                "glyph": rng.choice(list(_CREATURE_GLYPHS)),
                "color": rng.choice(colors),
                "danger": danger,
                "ai": ai,
                "faction": "hostile",
                "tags": list(dict.fromkeys(tags)),
                "stats": {
                    "hp": hp,
                    "hp_max": hp,
                    "str": 5 + danger,
                    "dex": 8 + (danger * 2) // 3,
                    "con": 5 + danger,
                    "int": 6 + danger // 3,
                    "wil": 6 + danger // 3,
                    "cha": 4,
                    "atk": atk,
                    "armor": armor,
                    "speed": spd,
                    "xp_value": xp_val,
                    "danger": danger,
                    "level": danger,
                },
            }
        )

    # --- 2 new equippable items with random attribute & skill boosts ---
    items: list[dict[str, Any]] = []
    iprefs = _ITEM_PREFIXES.get(tech_era, _ITEM_PREFIXES["medieval"])
    ammo_types = _available_ammo_types(rules_def)
    slot_pool = list(_SLOT_SPECS)
    rng.shuffle(slot_pool)
    max_val = 25 + 20 * lvl
    boost_cap = max(1, min(5, 1 + lvl // 2))
    skill_ids = [sk.id for sk in SKILLS]

    for idx in range(2):
        cat, slot, glyph, nouns_by_era = slot_pool[idx % len(slot_pool)]
        noun = nouns_by_era.get(bucket, nouns_by_era["medieval"])
        iid = _unique_id("relic", lvl, idx + 1, taken_item_ids)
        iname = _unique_name(f"{rng.choice(iprefs)} {noun}", taken_item_names)
        tags: list[str] = []
        stats: dict[str, int | float] = {}
        hands = 1
        if cat == "weapon":
            tags.append("weapon")
            if slot == "ranged":
                tags.append("ranged")
                atype = rng.choice(ammo_types) if ammo_types else "arrow_ammo"
                tags.append(f"ammo_type:{atype}")
                dmin = max(2, 1 + lvl // 2)
                dmax = dmin + max(2, 1 + lvl // 3)
                stats["dmg_min"] = dmin
                stats["dmg_max"] = dmax
                stats["to_hit"] = max(1, min(5, 1 + lvl // 4))
                stats["range"] = rng.randint(6, 8)
                hands = 2
            else:
                dmin = max(3, 2 + lvl // 2)
                dmax = dmin + max(3, 2 + lvl // 3)
                stats["dmg_min"] = dmin
                stats["dmg_max"] = dmax
                stats["to_hit"] = max(1, min(5, 1 + lvl // 3))
                hands = 2 if rng.randint(1, 3) == 1 else 1
        elif cat == "armor":
            tags.append("armor")
            base_arm = 2 if slot == "body" else 1
            stats["armor"] = base_arm + max(0, lvl // 3)
        elif cat == "shield":
            tags.append("shield")
            stats["armor"] = 2 + max(0, lvl // 3)
        else:
            tags.append("jewelry")
            if rng.randint(1, 2) == 1:
                stats["armor"] = max(1, lvl // 4)

        # Guarantee attribute boost on item 0, skill boost on item 1, and random extra boosts.
        attr_count = 1 + (1 if rng.randint(1, 3) == 1 else 0)
        if idx == 0 or rng.randint(1, 2) == 1:
            for attr in _pick_n(rng, list(_CORE_ATTRS), attr_count):
                stats[f"{attr}_bonus"] = rng.randint(1, boost_cap)

        skill_count = 1 + (1 if (lvl >= 5 and rng.randint(1, 3) == 1) else 0)
        if idx == 1 or rng.randint(1, 2) == 1:
            for sid in _pick_n(rng, skill_ids, skill_count):
                stats[skill_bonus_key(sid)] = rng.randint(1, boost_cap)

        # Guarantee every single generated item has at least one boost.
        if not any(k.endswith("_bonus") for k in stats):
            sid = rng.choice(skill_ids)
            stats[skill_bonus_key(sid)] = rng.randint(1, boost_cap)

        stats["value"] = max(20, min(max_val, 18 + lvl * 16))
        entry: dict[str, Any] = {
            "slot_code": f"i{idx + 1}",
            "id": iid,
            "name": iname,
            "desc": f"Level-{lvl} relic imbued with honed prowess.",
            "glyph": glyph,
            "color": rng.choice(colors),
            "category": cat,
            "slot": slot,
            "tags": tags,
            "stats": stats,
        }
        if cat == "weapon":
            entry["hands"] = hands
        items.append(entry)

    return items, creatures


def _strip_internal(
    items: list[dict[str, Any]], creatures: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    clean_i = [{k: v for k, v in it.items() if k != "slot_code"} for it in items]
    clean_c = [{k: v for k, v in cr.items() if k != "slot"} for cr in creatures]
    return clean_i, clean_c


def _apply_ai_theming(
    items: list[dict[str, Any]],
    creatures: list[dict[str, Any]],
    data: dict[str, Any],
    rules_def: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    taken_item_names = {str(t.get("name", "")).lower() for t in rules_def.get("item_templates", ())}
    taken_mon_names = {
        str(t.get("name", "")).lower() for t in rules_def.get("monster_templates", ())
    }
    ai_creatures = {
        str(e.get("slot", "")): e
        for e in (data.get("creatures") if isinstance(data.get("creatures"), list) else ())
        if isinstance(e, dict)
    }
    ai_items = {
        str(e.get("slot", "")): e
        for e in (data.get("items") if isinstance(data.get("items"), list) else ())
        if isinstance(e, dict)
    }

    out_c: list[dict[str, Any]] = []
    for raw in creatures:
        c = copy.deepcopy(raw)
        ov = ai_creatures.get(str(c.get("slot", "")))
        if ov:
            nm = _name(ov.get("name"), MAX_NAME)
            if nm and nm.lower() not in taken_mon_names:
                c["name"] = nm
            if desc := _text(ov.get("desc"), MAX_DESC):
                c["desc"] = desc
            gl = str(ov.get("glyph") or "")
            if len(gl) == 1 and gl.isascii() and gl.isalpha():
                c["glyph"] = gl
            col = str(ov.get("color") or "").strip().lower()
            if col in COLORS:
                c["color"] = col
            kind = str(ov.get("kind") or "").strip().lower()
            if kind in KINDS:
                base_tags = [t for t in c["tags"] if t not in KINDS]
                c["tags"] = list(dict.fromkeys([kind, *base_tags]))
        taken_mon_names.add(c["name"].lower())
        out_c.append(c)

    out_i: list[dict[str, Any]] = []
    for raw in items:
        it = copy.deepcopy(raw)
        ov = ai_items.get(str(it.get("slot_code", "")))
        # A description would also tell of the wrong thing.
        if ov and name_fits_slot(str(ov.get("name") or ""), it["slot"]):
            nm = _name(ov.get("name"), MAX_NAME)
            if nm and nm.lower() not in taken_item_names:
                it["name"] = nm
            if desc := _text(ov.get("desc"), MAX_DESC):
                it["desc"] = desc
            col = str(ov.get("color") or "").strip().lower()
            if col in COLORS:
                it["color"] = col
        taken_item_names.add(it["name"].lower())
        out_i.append(it)

    return _strip_internal(out_i, out_c)


def generate_level_growth(
    provider: AIProvider | None,
    budget: BudgetManager | None,
    state: GameState,
    rules_def: Mapping[str, Any],
    new_level: int,
    *,
    model: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Generate themed creatures and boosted items for ``new_level`` (with offline fallback)."""
    items, creatures = plan_level_growth(state, rules_def, new_level)
    can_ai = (
        not state.offline_mode
        and provider is not None
        and not role_is_off(provider, "content")
        and (budget is None or budget.can_spend("content"))
    )
    if not can_ai:
        return _strip_internal(items, creatures)

    wc = state.world_concept if isinstance(state.world_concept, Mapping) else {}
    tech_era = str(rules_def.get("tech_era") or infer_tech_era(dict(wc), state.world_name))
    avoid = [
        *(str(t.get("name", "")) for t in rules_def.get("monster_templates", ())),
        *(str(t.get("name", "")) for t in rules_def.get("item_templates", ())),
    ]
    c_lines = [
        f"- {c['slot']}: danger {c['danger']}, ai={c['ai']}, "
        f"hp={c['stats']['hp']}, atk={c['stats']['atk']}, tags={','.join(c['tags'])}"
        for c in creatures
    ]
    i_lines = [
        f"- {it['slot_code']}: category={it['category']}, slot={it['slot']}, "
        f"stats={format_item_stats(it, rules_def=rules_def)}"
        for it in items
    ]
    req = AIRequest(
        role="content",
        kind=KEY,
        schema_id=KEY,
        prompt=render_prompt(
            KEY,
            new_level=int(new_level),
            world_name=str(wc.get("name") or state.world_name),
            premise=str(wc.get("premise") or "A perilous frontier."),
            tech_era=tech_era,
            tone=str(wc.get("tone") or "gritty"),
            avoid_names=", ".join(avoid[:40]),
            creature_blueprints="\n".join(c_lines),
            item_blueprints="\n".join(i_lines),
        ),
        model=model,
        max_latency_s=45.0,
    )
    try:
        resp = asyncio.run(provider.generate(req))  # type: ignore[union-attr]
        if budget is not None:
            budget.record("content", resp.usage)
        if resp.error is None and isinstance(resp.data, dict):
            return _apply_ai_theming(items, creatures, resp.data, rules_def)
    except Exception:
        pass
    return _strip_internal(items, creatures)


def _seed_one_creature(state: GameState, tpl: dict[str, Any]) -> None:
    from udom.gen.fallback._common import spawn_entity_from_template

    level = state.current_level()
    if level.id.startswith("town:"):
        return
    player = state.entities.get(state.player_id)
    if player is None or player.pos is None:
        return
    px, py = player.pos[1], player.pos[2]
    floor_ids = {"floor", "cave_floor", "grass", "hills", "sand", "road", "swamp"}
    candidates = [
        (x, y)
        for y in range(1, level.height - 1)
        for x in range(1, level.width - 1)
        if max(abs(x - px), abs(y - py)) >= 6
        and level.tile_at(x, y) in floor_ids
        and state.entities.actor_at(level.id, x, y) is None
    ]
    if not candidates:
        return
    rng = Rng(derive_seed(state.seed, f"spawn_growth:{level.id}:{tpl['id']}"))
    sx, sy = rng.choice(candidates)
    spawn_entity_from_template(state.entities, "actor", tpl, level.id, sx, sy)


class UniverseGrowth:
    """Background level-up content generator that grows both the run and saved universe."""

    def __init__(
        self,
        provider: AIProvider | None = None,
        budget: BudgetManager | None = None,
    ) -> None:
        self.provider = provider
        self.budget = budget
        self._in_flight: set[tuple[str, int]] = set()
        self._ready: list[tuple[str, int, list[dict[str, Any]], list[dict[str, Any]]]] = []
        self._lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def request_for_level(
        self,
        state: GameState,
        rules: RulesInterface,
        new_level: int,
        *,
        model: str | None = None,
    ) -> bool:
        """Queue background generation for ``new_level`` if not already grown/in-flight."""
        lvl = int(new_level)
        if lvl < 2:
            return False
        wc = state.world_concept if isinstance(state.world_concept, dict) else {}
        grown = {int(x) for x in wc.get("grown_levels", ()) if isinstance(x, int)}
        key = (state.run_id, lvl)
        with self._lock:
            if lvl in grown or key in self._in_flight:
                return False
            self._in_flight.add(key)

        rdef = copy.deepcopy(rules.define())

        def _worker() -> None:
            try:
                items, creatures = generate_level_growth(
                    self.provider, self.budget, state, rdef, lvl, model=model
                )
            except Exception:
                items, creatures = plan_level_growth(state, rdef, lvl)
                items, creatures = _strip_internal(items, creatures)
            with self._lock:
                self._ready.append((state.run_id, lvl, items, creatures))

        self.thread = threading.Thread(
            target=_worker, name=f"udom-growth-lv{lvl}", daemon=True
        )
        self.thread.start()
        return True

    def collect(
        self,
        state: GameState,
        rules: RulesInterface,
        *,
        universe_sync: Any = None,
        universes_dir: Any = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Integrate any finished level-growth packs into rules, state, and saved universe."""
        with self._lock:
            mine = [r for r in self._ready if r[0] == state.run_id]
            self._ready = [r for r in self._ready if r[0] != state.run_id]
        if not mine:
            return [], []

        all_items: list[dict[str, Any]] = []
        all_creatures: list[dict[str, Any]] = []
        add_fn = getattr(rules, "add_extra_templates", None)
        if not isinstance(state.world_concept, dict):
            state.world_concept = {}
        grown_list = [
            int(x) for x in state.world_concept.get("grown_levels", ()) if isinstance(x, int)
        ]

        for _, lvl, items, creatures in mine:
            with self._lock:
                self._in_flight.discard((state.run_id, lvl))
            if lvl in grown_list:
                continue
            added_i, added_c = (
                add_fn(items, creatures) if callable(add_fn) else (items, creatures)
            )
            if not added_i and not added_c:
                continue
            grown_list.append(lvl)
            if added_i:
                cur_i = list(state.world_concept.get("extra_items", ()))
                cur_i.extend(added_i)
                state.world_concept["extra_items"] = cur_i
            if added_c:
                cur_c = list(state.world_concept.get("extra_monsters", ()))
                cur_c.extend(added_c)
                state.world_concept["extra_monsters"] = cur_c
                _seed_one_creature(state, added_c[0])
            all_items.extend(added_i)
            all_creatures.extend(added_c)

            rdef = rules.define()
            c_names = ", ".join(c["name"] for c in added_c)
            i_bits = ", ".join(
                f"{it['name']} ({format_item_stats(it, rules_def=rdef)})" for it in added_i
            )
            parts: list[str] = []
            if c_names:
                parts.append(f"new foes: {c_names}")
            if i_bits:
                parts.append(f"new relics: {i_bits}")
            msg = f"World grows (Lv {lvl}): {'; '.join(parts)}."
            state.add_message(msg, importance="important")
            append_event(
                state,
                "world_growth",
                msg,
                weight=0.55,
                tags=["growth", "universe", f"lv{lvl}"],
            )

        state.world_concept["grown_levels"] = sorted(set(grown_list))
        if self.budget is not None:
            state.budget = self.budget.to_dict()
        if all_items or all_creatures:
            grown_path = grow_saved_universe(
                state,
                all_items,
                all_creatures,
                rules.define(),
                universes_dir=universes_dir,
            )
            if grown_path is not None and universe_sync is not None:
                start_fn = getattr(universe_sync, "start", None)
                if callable(start_fn):
                    start_fn()
        return all_items, all_creatures
