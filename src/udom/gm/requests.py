"""What the hero's words in a conversation ask for: a trade, the way somewhere, the gods, the laws.

Every answer rests on facts of the game. The usual English phrases are understood here, also
without AI. For other wording the AI names the wish in its answer, and gets the main facts anyway.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from udom.engine.priests import god_of, shunned_gods
from udom.engine.trade import is_merchant
from udom.gm import directions, quests, roles
from udom.gods.piety import deed_label, is_engine_deed
from udom.gods.religion import (
    DOMAIN_DESCRIPTIONS,
    compute_divine_effects,
    piety_tier,
    short_god_name,
)
from udom.gods.religion import resolve_domain_profile as domain_profile
from udom.rules.gifts import describe_gifts

if TYPE_CHECKING:
    from collections.abc import Mapping

    from udom.engine.entities import Entity
    from udom.engine.game import GameState
    from udom.rules.client import RulesInterface

TRADE_TOPIC = "What do you sell?"
FAITH_TOPIC = "Which god do you serve?"
_NOT = r"\b(?:not|don't|dont|never|won't|can't|cannot|nothing|did|didn't|no)\b"
_TRADE_RE = re.compile(
    r"\bwhat\b.*\b(?:sell|selling|buy|buying|for sale|in stock|to offer|wares|goods)\b|"
    r"\b(?:do|are|can|could|would|will) you\b.*\b(?:sell|selling|buy|buying|trade)\b|"
    r"\b(?:show|see|browse|look at|view)\b.*\b(?:goods|wares|stock|merchandise|shop|offers?)\b|"
    r"\b(?:i|we|let me|let us|let's|like to|want to|here to|need to)\b.*"
    r"\b(?:buy|sell|trade|barter|shop|purchase)\b|"
    r"^(?:trade|barter|buy|sell|shop|wares|goods)\b",
    re.IGNORECASE,
)
_SELL_RE = re.compile(
    r"^sell\b|\b(?:i|we|let me|let us|let's|to)\b.*\bsell\b|\byou\b.*\bbuy\b", re.IGNORECASE
)
_GOD_RE = re.compile(
    r"\b(?:gods?|goddess(?:es)?|deit(?:y|ies)|patrons?|divine|bless(?:ed|ing|ings)?|piety|"
    r"pray(?:ers?|ing)?|watch(?:es|ing)? (?:over )?(?:me|us)|favou?r (?:of|with|from)|"
    r"in favou?r)\b",
    re.IGNORECASE,
)
_YOUR_GOD_RE = re.compile(
    r"\byour (?:god|goddess|deity|patron|faith)\b|\b(?:you|thou) (?:serve|worship|follow|pray)\b",
    re.IGNORECASE,
)
_LAW_RE = re.compile(r"\blaws?\b", re.IGNORECASE)
_DANGER_RE = re.compile(
    r"\b(?:dangers?|dangerous|threats?|monsters?|unsafe|safe)\b", re.IGNORECASE
)
_OWN_QUEST_RE = re.compile(
    r"\b(?:my|current|this) (?:quests?|tasks?|errands?|missions?)\b|"
    r"\b(?:where|what) (?:do|should|must|shall) i (?:go|do)\b(?: next| now)?\s*\??$",
    re.IGNORECASE,
)
_PERKS = {
    "dmg": "+{:g} damage",
    "crit_shift": "critical hits come {:g} sooner on the die",
    "spell_power": "+{:g} ability power",
    "pp_discount": "abilities cost {:g} less",
    "heal_pct": "healing works {:g}% better",
    "ailment_ward_pct": "{:g}% chance to shrug off ailments",
    "defense": "+{:g} defense",
    "speed": "+{:g} speed",
    "adv_pct": "{:g}% chance of a second, better roll",
}
_MAX_LAWS = 4
_MAX_DANGERS = 3


@dataclass
class Answer:
    """What the game knows about a wish: facts for the AI, and the words without AI."""

    facts: str
    line: str
    action: str = ""  # "trade" opens the trade screen, and needs no AI.


def asks_to_trade(text: str) -> bool:
    return _TRADE_RE.search(text) is not None and re.search(_NOT, text, re.IGNORECASE) is None


def asks_to_sell(text: str) -> bool:
    """Tell whether the hero has something to sell, unlike in "What do you sell?"."""
    return _SELL_RE.search(text) is not None


def asks_about_own_quest(text: str) -> bool:
    return _OWN_QUEST_RE.search(text) is not None


# --- Trade and directions -----------------------------------------------------------------


def _trade(
    state: GameState, npc: Entity | None, text: str, rules_def: dict[str, Any]
) -> Answer | None:
    if not asks_to_trade(text):
        return None
    if npc is not None and is_merchant(npc):
        return Answer("", "'Of course. Take a look, and take your time.'", "trade")
    if directions.asked_for(state, text, rules_def):
        return None  # "Where can I buy a sword?" wants the way.
    trader, _ = directions.find(state, "trader", rules_def)
    if trader is None:
        return Answer("You sell nothing and know no trader.", "'I have nothing to sell.'")
    where = f"{trader.name} is {directions.way(state, trader.goal)}"
    return Answer(
        f"You sell nothing. The nearest trader: {where}. Say both.",
        f"'I have nothing to sell. Try a trader. {where}.'",
    )


def show_the_way(
    state: GameState, place: directions.Place | None, kind: str, teller: str, teller_id: int
) -> Answer:
    """Make the place a quest and return how to tell the way."""
    if place is None:
        what = {"up": "way out", "down": "way down"}.get(kind, kind)
        return Answer(
            f"The hero asks for the nearest {what}, but you know of none. Say so plainly.",
            f"'I know of no {what} around here.'",
        )
    name = f"{place.name[:1].upper()}{place.name[1:]}"
    if directions.mark(state, place, teller, teller_id) is None:
        return Answer(f"{name} is right here, beside you both. Say so.", f"'{name} is right here.'")
    where = directions.way(state, place.goal)
    return Answer(
        f"The hero asks for the way. The right answer: {name} is {where}. Tell the name and the "
        "direction exactly so, and that it is marked on their map. Offer no reward.",
        f"'{name} is {where}. I have marked it on your map.'",
    )


# --- Gods, laws and dangers ---------------------------------------------------------------


def _perks(eff: Mapping[str, Any]) -> str:
    hit, armor, luck = (eff.get(f"favor_{k}", 0) for k in ("to_hit", "armor", "loot_luck"))
    found = [f"{hit:+g} to hit"] if hit else []
    found += [f"{armor:+g} armor"] if armor else []
    found += [words.format(eff[key]) for key, words in _PERKS.items() if eff.get(key)]
    found += [f"+{luck} loot luck"] if luck else []
    found += ["a rolled 1 is no disaster"] if eff.get("fumble_ward") else []
    return ", ".join(found)


def gods_of_hero(state: GameState, npc: Entity | None = None) -> list[str]:
    """Say which gods favor the hero and what that gives, the strongest first, then angry ones.

    A priest doesn't name the enemies of their god.
    """
    shunned = {g["id"] for g in shunned_gods(state, npc)}
    nameless = "A god I will not name"
    eff = compute_divine_effects(state.piety, state.pantheon, state.patron_god_id)
    best, angry = eff.get("favor_god_id"), eff.get("wrath_god_id")
    out = []
    by_favor = sorted(state.pantheon, key=lambda g: (-int(state.piety.get(g["id"], 0)), g["id"]))
    if best:
        god = next(g for g in by_favor if g["id"] == best)
        patron = best if eff.get("is_patron") else None
        alone = compute_divine_effects({best: state.piety.get(best, 0)}, [god], patron)
        role = "your patron" if eff.get("is_patron") else "your strongest ally among the gods"
        who = nameless if best in shunned else god["name"]
        text = f"{who} watches over you, {role} (favor {eff['favor_score']:+d}, "
        text += f"{eff['favor_tier']})"
        gives = _perks(alone)
        out.append(f"{text}. Their favor gives you: {gives}." if gives else f"{text}.")
    others = [
        f"{g['name']} ({state.piety[g['id']]:+d})"
        for g in by_favor
        if g["id"] not in {best, *shunned}
        and piety_tier(int(state.piety.get(g["id"], 0))).rank > 0
    ]
    if others:
        out.append(f"Also well disposed: {', '.join(others)}. Only the strongest favor works.")
    if not best:
        likes = [
            g for g in by_favor if int(state.piety.get(g["id"], 0)) > 0 and g["id"] not in shunned
        ][:1]
        text = "No god watches over you yet"
        if likes:
            text += f", though {likes[0]['name']} has noticed you "
            text += f"(your favor there is {state.piety[likes[0]['id']]:+d} now, "
            text += "and a blessing needs +20)"
        out.append(f"{text}. Offerings and prayers at an altar win their favor.")
    gifts = describe_gifts(state.player().state.get("gifts") or {})
    if gifts:
        out.append(f"World laws give you: {', '.join(gifts)}.")
    if angry:
        who = nameless[0].lower() + nameless[1:] if angry in shunned else eff["wrath_god"]
        out.append(
            f"Beware, {who} is angry with you ({eff['wrath_score']:+d}, "
            f"{eff['wrath_tier']}), and that brings bad luck in a fight."
        )
    return out


def _named_gods(state: GameState, text: str) -> list[dict[str, Any]]:
    return [
        g
        for g in state.pantheon
        if re.search(rf"\b{re.escape(str(g['name']).split(',')[0])}\b", text, re.IGNORECASE)
    ]


def _refusal(state: GameState, npc: Entity | None, text: str) -> Answer | None:
    """Return what a priest says about an enemy of their god: nothing."""
    shunned = {g["id"] for g in shunned_gods(state, npc)}
    # They do talk about an altar that they want destroyed.
    shunned -= {
        q["rival_id"]
        for q in quests.open_quests(state)
        if quests.quest_kind(q) == "desecrate" and npc is not None and q["from_id"] == npc.id
    }
    god = next((g for g in _named_gods(state, text) if g["id"] in shunned), None)
    own = god_of(state, npc)
    if god is None or own is None:
        return None
    return Answer(
        f"The hero asks about {god['name']}, an enemy of your god {own['name']}. Refuse with "
        "contempt and tell nothing about them.",
        f"'{god['name']}? I serve {own['name']}. I will not speak of that one.'",
    )


def _creed(state: GameState, god: dict[str, Any]) -> str:
    """Say what a god wants, in the words of a priest."""
    text = ""
    for words, key in (("favors", "likes"), ("hates", "dislikes")):
        deeds = [deed_label(d) for d in god.get(key) or () if not is_engine_deed(d)]
        if deeds:
            text += f" {short_god_name(god)} {words}: {', '.join(deeds[:3])}."
    return text


def _gods(state: GameState, npc: Entity | None, text: str) -> Answer | None:
    named = _named_gods(state, text)
    own = god_of(state, npc)
    asks_own = own is not None and _YOUR_GOD_RE.search(text) is not None
    if not named and not asks_own and not _GOD_RE.search(text):
        return None
    if own is not None and asks_own and own not in named:
        named.insert(0, own)
    # Asked about their own god, a priest talks about nobody else.
    mine = [] if asks_own else gods_of_hero(state, npc)
    about = []
    for god in named:
        favor = int(state.piety.get(god["id"], 0))
        profile = DOMAIN_DESCRIPTIONS[domain_profile(god)]
        about.append(
            f"{god['name']} is the god of {god.get('domain', 'fate')} ({profile}). "
            f"Your favor there: {favor:+d}, {piety_tier(favor).label}."
        )
        if own is not None and god["id"] == own["id"]:
            about[-1] = f"I serve {about[-1]}{_creed(state, god)}".replace(" is the", ", the", 1)
    facts = " ".join([*about, *mine])
    return Answer(
        f"The hero asks about the gods. The truth, where 'you' is the hero: {facts} "
        "Name the god and say what the favor gives, in your own words.",
        f"'{' '.join([*about, *mine])}'",
    )


def _laws(state: GameState, text: str, rules: RulesInterface) -> Answer | None:
    if not _LAW_RE.search(text):
        return None
    laws = rules.laws_metadata()
    if not laws:
        return Answer(
            "No god has changed the laws of this world yet. A prayer at an altar can. Say so.",
            "'No god has bent the laws of this world yet. A prayer at an altar could.'",
        )
    told = " ".join(f"{law['title']}: {law['text'].rstrip('.')}." for law in laws[-_MAX_LAWS:])
    return Answer(
        f"These world laws are in force, and no others: {told} Tell the ones that matter most.",
        f"'These laws bind us all. {told}'",
    )


def _dangers(state: GameState, text: str) -> Answer | None:
    here = quests._hero_spot(state)
    if not _DANGER_RE.search(text) or here is None:
        return None
    rows = sorted(
        (
            (max(abs(spot[0] - here[0]), abs(spot[1] - here[1])), quests._place_name(ex), ex, spot)
            for _, ex, spot in quests._entrances(state, "dungeon")
        ),
        key=lambda r: r[:2],
    )[:_MAX_DANGERS]
    if not rows:
        return Answer(
            "You know of no dungeon nearby, only of beasts in the wild. Say so.",
            "'I know of no lair nearby. But stay on the road after dark.'",
        )
    level = int(state.player().stats.get("level", 1))
    told = []
    for _, name, ex, spot in rows:
        danger = int(ex.get("danger", 1))
        risk = "deadly for you" if danger > level + 1 else "hard" if danger >= level else "easy"
        told.append(f"{name} ({quests._way(here, spot)}) has danger {danger}, {risk}.")
    return Answer(
        f"The dangers nearby, true and complete: {' '.join(told)} Warn the hero of the worst.",
        f"'{' '.join(told)}'",
    )


def _own_quest(state: GameState, text: str) -> Answer | None:
    quest = quests.current_quest(state) if asks_about_own_quest(text) else None
    if quest is None:
        return None
    told = f"{quests.goal(quest)}. {quests.next_step(state, quest)}"
    return Answer(
        f"The hero asks what to do. Their current quest: {told} Remind them, with these names.",
        f"'You wanted to {told}'",
    )


# --- All together -------------------------------------------------------------------------


def answer(
    state: GameState,
    npc: Entity | None,
    teller: str,
    teller_id: int,
    text: str,
    rules: RulesInterface,
) -> Answer | None:
    """Return the answer to a wish the game understands by itself, or ``None``."""
    rules_def = rules.define()
    deal = _trade(state, npc, text, rules_def)
    if deal is not None:
        return deal
    refused = _refusal(state, npc, text)
    if refused is not None:
        return refused
    asked = directions.asked_for(state, text, rules_def, but=teller_id)
    if asked is not None:
        return show_the_way(state, *asked, teller, teller_id)
    return (
        _own_quest(state, text)
        or _gods(state, npc, text)
        or _laws(state, text, rules)
        or _dangers(state, text)
    )


def background(state: GameState, npc: Entity | None, rules: RulesInterface) -> str:
    """Return what everybody knows, so that the AI is right about a wish only it understands."""
    but = npc.id if npc is not None else None
    places = [
        f"{place.name} ({kind if kind not in ('up', 'down') else 'stairs'}): "
        f"{directions.way(state, place.goal)}"
        for kind, place in directions.nearby(state, rules.define(), but=but)
    ]
    return "\n".join(
        [
            roles.describe(state, npc, rules.define()),
            f"Places nearby: {'; '.join(places) or 'none that you know'}.",
            f"The hero's gods ('you' is the hero): {' '.join(gods_of_hero(state, npc))}",
        ]
    )
