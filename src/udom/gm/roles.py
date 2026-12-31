"""What people do for a living, and so what they talk about and which work they give."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from udom.engine.priests import god_of, is_priest, shunned_gods
from udom.engine.trade import is_merchant

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

PRIEST, TRADER, NOBLE, COMMON = "priest", "trader", "noble", "common"
# The quests each of them gives.
WORK: dict[str, tuple[str, ...]] = {
    PRIEST: ("sacrifice", "consecrate", "desecrate"),
    TRADER: ("supply",),
    NOBLE: ("boss_bounty", "hunt"),
    COMMON: ("deliver", "rescue"),
}
_NOBLE_RE = re.compile(
    r"\b(?:lord|lady|king|queen|prince|princess|duke|duchess|count|countess|baron|baroness|"
    r"noble|knight|marshal|mayor|elder|chief|chieftain|captain|commander|general|governor|"
    r"ruler|regent|councilor|councillor|overseer|warden|sheriff|steward|jarl|thane)\b",
    re.IGNORECASE,
)


def role_of(npc: Entity | None, rules_def: dict[str, Any]) -> str:
    """Return the role of a person. The first job of every town is its leader's."""
    if npc is None:
        return COMMON
    if is_priest(npc):
        return PRIEST
    if is_merchant(npc):
        return TRADER
    job = npc.name.partition(" the ")[2]
    leader = next(iter(rules_def.get("places", {}).get("town_roles") or ()), "")
    if job and (job == leader or _NOBLE_RE.search(job)):
        return NOBLE
    return COMMON


def describe(state: GameState, npc: Entity | None, rules_def: dict[str, Any]) -> str:
    """Tell the AI who it plays."""
    role = role_of(npc, rules_def)
    if role == PRIEST:
        god = god_of(state, npc)
        if god is None:
            return "You are a priest and tend the altar here. You sell scrolls, potions and books."
        text = (
            f"You are a priest of {god['name']}, god of {god.get('domain', 'fate')}, and devoted "
            "to them. You sell scrolls, potions and books."
        )
        shunned = ", ".join(str(g["name"]) for g in shunned_gods(state, npc))
        if shunned:
            text += (
                f" You despise the opposed gods: {shunned}. If asked about them, refuse and tell "
                "nothing."
            )
        return text
    return {
        TRADER: "You are a merchant and no priest. You buy and sell goods, and know the trade.",
        NOBLE: "You lead the people here and care for their safety. You serve no altar "
        "and sell nothing.",
        COMMON: "You are one of the common people. You serve no altar and sell nothing.",
    }[role]
