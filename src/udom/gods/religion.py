"""Deity tiers, domain profiles, active divine odds, offerings, and state sync."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.rules.gifts import with_gifts

if TYPE_CHECKING:
    from udom.engine.game import GameState

SHATTERED_ALTAR = "__shattered__"
PATRON_MIN_PIETY = 20
# The favor for an offering, and the most for one that suits the god.
OFFER_MIN, OFFER_MAX, OFFER_BEST = 3, 25, 35
_WORD_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class PietyTier:
    """Named favor or wrath standing band for a deity."""

    id: str
    label: str
    rank: int
    min_score: int
    color: str


_TIERS: tuple[PietyTier, ...] = (
    PietyTier("champion", "Champion", 3, 80, "yellow"),
    PietyTier("devoted", "Devoted", 2, 50, "green"),
    PietyTier("favored", "Favored", 1, 20, "cyan"),
    PietyTier("neutral", "Neutral", 0, -19, "grey"),
    PietyTier("disfavored", "Disfavored", -1, -59, "red"),
    PietyTier("anathema", "Anathema", -2, -100, "red"),
)

_DOMAIN_KEYWORDS: tuple[tuple[str, frozenset[str]], ...] = (
    (
        "war",
        frozenset(
            {
                "war",
                "hunt",
                "battle",
                "blood",
                "steel",
                "iron",
                "wrath",
                "beast",
                "kill",
                "conquest",
                "strength",
                "hound",
                "fang",
                "blade",
                "spear",
                "martial",
                "fury",
            }
        ),
    ),
    (
        "arcana",
        frozenset(
            {
                "arcana",
                "magic",
                "knowledge",
                "lore",
                "star",
                "eye",
                "mind",
                "wisdom",
                "truth",
                "scroll",
                "law",
                "spark",
                "time",
                "flame",
                "fire",
                "rune",
                "spell",
                "cipher",
            }
        ),
    ),
    (
        "sanctuary",
        frozenset(
            {
                "life",
                "sun",
                "light",
                "mercy",
                "heal",
                "hearth",
                "dawn",
                "lantern",
                "ward",
                "shield",
                "stone",
                "earth",
                "forge",
                "oath",
                "peace",
                "root",
                "verdant",
                "protect",
                "preserve",
            }
        ),
    ),
    (
        "shadow",
        frozenset(
            {
                "shadow",
                "night",
                "veil",
                "stealth",
                "trick",
                "thief",
                "theft",
                "coin",
                "ledger",
                "trade",
                "fortune",
                "luck",
                "mist",
                "wind",
                "road",
                "wander",
                "debt",
                "silver",
            }
        ),
    ),
    (
        "death",
        frozenset(
            {
                "death",
                "ash",
                "bone",
                "grave",
                "undead",
                "frost",
                "winter",
                "rot",
                "void",
                "doom",
                "ruin",
                "decay",
                "silent",
                "crypt",
                "ossuary",
                "tomb",
                "pale",
            }
        ),
    ),
)

DOMAIN_DESCRIPTIONS: dict[str, str] = {
    "war": "you hit harder, with more critical hits",
    "arcana": "stronger abilities that cost less",
    "sanctuary": "more armor, better healing, fewer ailments",
    "shadow": "harder to hit, better loot and prices",
    "death": "you hit harder, with deadly critical hits",
    "wild": "faster, surer strikes and better loot",
}

_FAVOR_BASE: dict[int, tuple[float, int, int, bool]] = {
    # rank: (to_hit, skill_mod, adv_pct, fumble_ward)
    1: (1.0, 1, 0, False),
    2: (2.0, 2, 35, False),
    3: (3.0, 3, 65, True),
}

_WRATH_BASE: dict[int, tuple[float, int, float, int, bool, int, int]] = {
    # abs(rank): (to_hit, skill_mod, armor, disadv_pct, wrath_on_fumble, loot_luck, price_pct)
    1: (-1.0, -1, 0.0, 20, False, -10, 8),
    2: (-2.0, -2, -1.5, 45, True, -25, 15),
}

_DOMAIN_PERKS: dict[str, dict[str, tuple[float | int, float | int, float | int]]] = {
    "war": {"dmg": (1, 2, 3), "crit_shift": (1, 2, 3)},
    "arcana": {"spell_power": (2.0, 4.0, 6.0), "pp_discount": (0, 1, 2)},
    "sanctuary": {
        "armor": (1.5, 3.0, 4.5),
        "heal_pct": (15, 25, 35),
        "ailment_ward_pct": (0, 30, 50),
    },
    "shadow": {
        "defense": (1.5, 3.0, 4.5),
        "loot_luck": (12, 25, 40),
        "price_pct": (-8, -14, -20),
    },
    "death": {"dmg": (2, 3, 4), "crit_shift": (0, 1, 2)},
    "wild": {
        "to_hit": (0.5, 1.0, 1.5),
        "dmg": (0, 1, 2),
        "speed": (5, 10, 15),
        "loot_luck": (6, 12, 20),
    },
}

_OFFERING_PROFILES: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    # profile: (matching tags, matching name/stat keywords)
    "war": (
        frozenset({"weapon", "missile", "melee", "ranged", "blade", "spear", "axe"}),
        frozenset({"blade", "sword", "spear", "axe", "bow", "dagger", "bolt", "arrow", "mace"}),
    ),
    "arcana": (
        frozenset({"scroll", "wand", "staff", "arcane", "magic", "potion"}),
        frozenset({"scroll", "tome", "rune", "mana", "arcane", "elixir", "crystal", "sight"}),
    ),
    "sanctuary": (
        frozenset({"food", "drink", "potion", "armor", "shield", "heal", "holy"}),
        frozenset({"bread", "ration", "water", "heal", "shield", "helm", "mail", "tonic", "ward"}),
    ),
    "shadow": (
        frozenset({"ring", "amulet", "jewelry", "treasure", "scroll", "gem", "gold"}),
        frozenset({"ring", "amulet", "coin", "silver", "cloak", "mask", "gem", "charm", "pouch"}),
    ),
    "death": (
        frozenset({"weapon", "missile", "scroll", "bone", "cursed", "ring", "amulet"}),
        frozenset({"bone", "ash", "frost", "skull", "pale", "grim", "wight", "dagger", "scythe"}),
    ),
    "wild": (
        frozenset({"food", "drink", "missile", "beast", "plant", "herb"}),
        frozenset({"herb", "berry", "pelt", "fang", "horn", "meat", "bow", "dart", "leaf"}),
    ),
}


def piety_tier(score: int) -> PietyTier:
    """Return the ``PietyTier`` corresponding to ``score`` (clamped logically to bounds)."""
    val = int(score)
    for tier in _TIERS:
        if val >= tier.min_score:
            return tier
    return _TIERS[-1]


def altar_key(level_id: str, x: int, y: int) -> str:
    """Return the canonical persistence key for an altar tile coordinate."""
    return f"{level_id}:{x}:{y}"


_MAX_SHORT_NAME = 14


def short_god_name(god_or_name: Mapping[str, Any] | str) -> str:
    """Return a label of at most 14 characters for roll math, like "Solen" or "Wise Mothman".

    An article and everything from "of" or "the" on are left out. If the rest is too long, a name
    with an article keeps its last word, the noun, and any other its first.
    """
    raw = (
        str(god_or_name.get("name", god_or_name.get("id", "?")))
        if isinstance(god_or_name, Mapping)
        else str(god_or_name)
    )
    words = [w for w in (part.strip(",:;.") for part in raw.split()) if w]
    if not words:
        return "God"
    article = len(words) > 1 and words[0].lower() in ("the", "a", "an")
    words = words[article:]
    end = next((i for i, w in enumerate(words) if i and w.lower() in ("of", "the")), len(words))
    label = " ".join(words[:end])
    if len(label) > _MAX_SHORT_NAME:
        label = words[end - 1] if article else words[0]
    return label[:_MAX_SHORT_NAME]


def _tokenize_god(god: Mapping[str, Any]) -> list[str]:
    parts: list[str] = [
        str(god.get("domain", "")),
        str(god.get("temperament", "")),
        str(god.get("alignment", "")),
        str(god.get("name", "")),
    ]
    likes = god.get("likes", ())
    if isinstance(likes, (list, tuple, set)):
        parts.extend(str(x) for x in likes)
    tokens: list[str] = []
    for text in parts:
        tokens.extend(_WORD_RE.findall(text.lower()))
    return tokens


def resolve_domain_profile(god: Mapping[str, Any]) -> str:
    """Deterministically map a god dict to one of the 6 canonical domain profiles."""
    domain_tokens = set(_WORD_RE.findall(str(god.get("domain", "")).lower()))
    all_tokens = set(_tokenize_god(god))
    best_profile = "wild"
    best_score = 0
    for profile, keywords in _DOMAIN_KEYWORDS:
        score = len(domain_tokens & keywords) * 3 + len(all_tokens & keywords)
        if score > best_score:
            best_score = score
            best_profile = profile
    return best_profile


def _tier_label_for_rank(rank: int) -> str:
    for tier in _TIERS:
        if tier.rank == rank:
            return tier.label
    return "Neutral"


def _fmt_summary(eff: Mapping[str, Any]) -> str:
    chunks: list[str] = []
    if eff.get("favor_god_id"):
        tag = f"{eff['favor_short']}:{eff['favor_tier']}"
        if eff.get("is_patron"):
            tag += "*"
        perks: list[str] = []
        f_hit = float(eff.get("favor_to_hit", 0.0))
        if f_hit:
            perks.append(f"hit{f_hit:+g}")
        if eff.get("dmg"):
            perks.append(f"dmg{int(eff['dmg']):+d}")
        if eff.get("crit_shift"):
            perks.append(f"crit-{int(eff['crit_shift'])}")
        if eff.get("spell_power"):
            perks.append(f"spl{float(eff['spell_power']):+g}")
        if eff.get("pp_discount"):
            perks.append(f"pp-{int(eff['pp_discount'])}")
        if eff.get("favor_armor"):
            perks.append(f"arm{float(eff['favor_armor']):+g}")
        if eff.get("heal_pct"):
            perks.append(f"heal+{int(eff['heal_pct'])}%")
        if eff.get("ailment_ward_pct"):
            perks.append(f"ward{int(eff['ailment_ward_pct'])}%")
        if eff.get("defense"):
            perks.append(f"def{float(eff['defense']):+g}")
        if eff.get("speed"):
            perks.append(f"spd{int(eff['speed']):+d}")
        if eff.get("favor_loot_luck"):
            perks.append(f"luck+{int(eff['favor_loot_luck'])}")
        if eff.get("adv_pct"):
            perks.append(f"adv{int(eff['adv_pct'])}%")
        if eff.get("fumble_ward"):
            perks.append("no1")
        chunks.append(f"{tag} ({', '.join(perks)})" if perks else tag)
    if eff.get("wrath_god_id"):
        tag = f"{eff['wrath_short']}:{eff['wrath_tier']}"
        pens: list[str] = []
        w_hit = float(eff.get("wrath_to_hit", 0.0))
        if w_hit:
            pens.append(f"hit{w_hit:+g}")
        if eff.get("wrath_armor"):
            pens.append(f"arm{float(eff['wrath_armor']):+g}")
        if eff.get("disadv_pct"):
            pens.append(f"dis{int(eff['disadv_pct'])}%")
        if eff.get("wrath_on_fumble"):
            pens.append("smite1")
        chunks.append(f"{tag} ({', '.join(pens)})" if pens else tag)
    return " | ".join(chunks)


def compute_divine_effects(
    piety: Mapping[str, int],
    pantheon: Sequence[Mapping[str, Any]],
    patron_god_id: str | None = None,
) -> dict[str, Any]:
    """Compute active favor/wrath modifiers from piety, pantheon, and optional patron."""
    if not pantheon or not piety:
        return {}
    by_id = {str(g["id"]): g for g in pantheon if g.get("id")}
    if not by_id:
        return {}

    patron_valid = (
        patron_god_id is not None
        and patron_god_id in by_id
        and int(piety.get(patron_god_id, 0)) >= PATRON_MIN_PIETY
    )

    favor_id: str | None = None
    if patron_valid and patron_god_id is not None:
        favor_id = patron_god_id
    else:
        best_pos = PATRON_MIN_PIETY - 1
        for gid in sorted(by_id):
            score = int(piety.get(gid, 0))
            if score > best_pos:
                best_pos = score
                favor_id = gid

    wrath_id: str | None = None
    worst_neg = -19
    for gid in sorted(by_id):
        score = int(piety.get(gid, 0))
        if score < worst_neg:
            worst_neg = score
            wrath_id = gid

    if favor_id is None and wrath_id is None:
        return {}

    to_hit = 0.0
    skill_mod = 0
    armor = 0.0
    defense = 0.0
    dmg = 0
    crit_shift = 0
    spell_power = 0.0
    pp_discount = 0
    heal_pct = 0
    ailment_ward_pct = 0
    speed = 0
    loot_luck = 0
    price_pct = 0
    adv_pct = 0
    disadv_pct = 0
    fumble_ward = False
    wrath_on_fumble = False

    eff: dict[str, Any] = {}

    if favor_id is not None:
        fgod = by_id[favor_id]
        fscore = int(piety.get(favor_id, 0))
        ftier = piety_tier(fscore)
        is_patron = bool(patron_valid and favor_id == patron_god_id)
        eff_rank = min(3, ftier.rank + (1 if is_patron else 0))
        fprofile = resolve_domain_profile(fgod)
        f_hit, f_skill, adv_pct, fumble_ward = _FAVOR_BASE[eff_rank]
        to_hit += f_hit
        skill_mod += f_skill
        f_hit_total = f_hit
        f_armor = 0.0
        f_luck = 0
        idx = eff_rank - 1
        for key, vals in _DOMAIN_PERKS.get(fprofile, {}).items():
            val = vals[idx]
            if key == "to_hit":
                to_hit += float(val)
                f_hit_total += float(val)
            elif key == "dmg":
                dmg += int(val)
            elif key == "crit_shift":
                crit_shift += int(val)
            elif key == "spell_power":
                spell_power += float(val)
            elif key == "pp_discount":
                pp_discount += int(val)
            elif key == "armor":
                armor += float(val)
                f_armor += float(val)
            elif key == "heal_pct":
                heal_pct += int(val)
            elif key == "ailment_ward_pct":
                ailment_ward_pct += int(val)
            elif key == "defense":
                defense += float(val)
            elif key == "speed":
                speed += int(val)
            elif key == "loot_luck":
                loot_luck += int(val)
                f_luck += int(val)
            elif key == "price_pct":
                price_pct += int(val)

        eff.update(
            {
                "favor_god_id": favor_id,
                "favor_god": str(fgod.get("name", favor_id)),
                "favor_short": short_god_name(fgod),
                "favor_tier": _tier_label_for_rank(eff_rank),
                "favor_rank": eff_rank,
                "favor_domain": fprofile,
                "favor_score": fscore,
                "is_patron": is_patron,
                "favor_to_hit": round(f_hit_total, 2),
                "favor_armor": round(f_armor, 2),
                "favor_loot_luck": f_luck,
            }
        )

    if wrath_id is not None:
        wgod = by_id[wrath_id]
        wscore = int(piety.get(wrath_id, 0))
        wtier = piety_tier(wscore)
        w_abs = min(2, max(1, abs(wtier.rank)))
        w_hit, w_skill, w_armor, disadv_pct, wrath_on_fumble, w_luck, w_price = _WRATH_BASE[w_abs]
        to_hit += w_hit
        skill_mod += w_skill
        armor += w_armor
        loot_luck += w_luck
        price_pct += w_price
        eff.update(
            {
                "wrath_god_id": wrath_id,
                "wrath_god": str(wgod.get("name", wrath_id)),
                "wrath_short": short_god_name(wgod),
                "wrath_tier": wtier.label,
                "wrath_rank": -w_abs,
                "wrath_score": wscore,
                "wrath_to_hit": round(w_hit, 2),
                "wrath_armor": round(w_armor, 2),
                "wrath_loot_luck": w_luck,
            }
        )

    eff.update(
        {
            "to_hit": round(to_hit, 2),
            "skill_mod": skill_mod,
            "armor": round(armor, 2),
            "defense": round(defense, 2),
            "dmg": dmg,
            "crit_shift": crit_shift,
            "spell_power": round(spell_power, 2),
            "pp_discount": pp_discount,
            "heal_pct": heal_pct,
            "ailment_ward_pct": ailment_ward_pct,
            "speed": speed,
            "loot_luck": loot_luck,
            "price_pct": price_pct,
            "adv_pct": adv_pct,
            "disadv_pct": disadv_pct,
            "fumble_ward": fumble_ward,
            "wrath_on_fumble": wrath_on_fumble,
        }
    )
    eff["summary"] = _fmt_summary(eff)
    return eff


def offering_affinity(item: Any, god: Mapping[str, Any] | None) -> tuple[int, str]:
    """Compute piety gain and affinity note for sacrificing ``item`` to ``god``."""
    stats = getattr(item, "stats", {}) or {}
    base_val = max(1, int(stats.get("value", 10) or 10))
    base = max(OFFER_MIN, min(OFFER_MAX, base_val // 4))
    if god is None:
        return base, "standard offering"
    profile = resolve_domain_profile(god)
    tags = {str(t).lower() for t in (getattr(item, "tags", ()) or ())}
    name_tokens = set(_WORD_RE.findall(str(getattr(item, "name", "")).lower()))
    match_tags, match_words = _OFFERING_PROFILES.get(profile, (frozenset(), frozenset()))
    aligned = bool((tags & match_tags) or (name_tokens & match_words))
    if profile == "arcana" and ("heal_pp" in stats or "reveal_radius" in stats):
        aligned = True
    if profile == "sanctuary" and (
        "heal_hp" in stats or "cure" in stats or "grant_status_blessed" in stats
    ):
        aligned = True
    if profile == "war" and ("dmg_max" in stats or "to_hit" in stats):
        aligned = True
    if profile == "shadow" and ("gold_amount" in stats or "cha_bonus" in stats):
        aligned = True
    if aligned:
        gain = min(OFFER_BEST, max(base + 2, int(round(base * 1.5))))
        return gain, "favored offering (+50%)"
    return base, "standard offering"


def sync_player_divine_state(state: GameState) -> dict[str, Any]:
    """Mirror computed divine modifiers onto ``player.state['divine']`` for rules calls."""
    player = state.entities.get(state.player_id)
    if player is None:
        return {}
    eff = compute_divine_effects(
        state.piety,
        state.pantheon,
        getattr(state, "patron_god_id", None),
    )
    eff = with_gifts(eff, player.state.get("gifts"))
    if eff:
        player.state["divine"] = eff
    else:
        player.state.pop("divine", None)
    return eff
