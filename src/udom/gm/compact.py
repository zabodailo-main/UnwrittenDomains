"""Make the facts for the Game Master small enough for the window of a local model.

All models get the same limit. A long game otherwise fills a prompt with the pack alone.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

from udom.ai.language import longer_answer
from udom.engine.items import SLOT_LABELS, item_qty

if TYPE_CHECKING:
    from udom.engine.game import GameState

WINDOW_TOKENS = 8192  # The prompt and the answer together.
ANSWER_TOKENS = 1536
_BYTES_PER_TOKEN = 3.5  # A careful guess for JSON; plain English has more.
_MAX_NEAR = 12
_KEPT_TEMPLATES = 20
PACK_FORMAT = "item_id: name xcount, where it is worn (stats)"

# What goes first if there is no room, and the words in a question that make it go last.
_SPARE: tuple[tuple[str, str], ...] = (
    ("level_feeling", ""),
    ("recent_chronicle", r"happen|story|remember|did i|earlier"),
    ("active_threads", r"story|plot|thread"),
    ("nearby_terrain", r"wall|door|floor|water|tree|tile|terrain|lava"),
    ("known_places", r"where|way|place|town|city|find|go|travel|map"),
    ("derived_stats", r"stat|armor|hit|dodge|damage|strong|attack|chance"),
    ("divine_effects", r"god|deity|altar|favor|piety|pray|patron|bless"),
    ("gm_lore", r"lore|legend|history|story|who|why|tell"),
    ("gods", r"god|deity|altar|favor|piety|pray|patron|priest"),
    ("active_laws", r"laws?|rule"),
    ("controls_guide", r"key|press|control|how|command"),
    ("pantheon_status", r"god|deity|altar|favor|piety|pray|patron|priest"),
    ("all_level_entities", ""),
)
# Words that make the gear in the pack matter more than anything else there.
_GEAR_TOPIC = re.compile(
    r"\b(?:equip|wear|gear|armou?r|cloth|apparel|outfit|dress|put (?:it |them |this |that )?on|"
    r"helm|hat|boots|shoes|ring|amulet|necklace|shield|weapon|sword|bow|blade|upgrade|stronger|"
    r"better|best|inventory|pack|stats?|снаряж|экипир|наде|оде[вжн]|брон|доспех|оруж|шлем|"
    r"сапог|кольц|щит|меч|лук|лучш|инвентар|рюкзак|сумк)",
    re.IGNORECASE,
)
_WEARABLE = re.compile(
    rf" \((?:{'|'.join(sorted({v for k, v in SLOT_LABELS.items() if k != 'missile'}))})\b"
)
_NEVER_DROPPED = frozenset({"player", "quests", "open_item", "left_out_for_space"})
_FILLER = frozenset({"the", "and", "for", "with", "what", "which", "you", "can", "has", "have"})
_LISTS = ("known_item_templates", "known_monster_templates")


def prompt_limit() -> int:
    """Return the most bytes that a prompt may have next to the longest answer."""
    return int((WINDOW_TOKENS - longer_answer(ANSWER_TOKENS)) * _BYTES_PER_TOKEN)


def dump(facts: Any) -> str:
    """Return ``facts`` as short JSON. Escaped Cyrillic letters would take six characters each."""
    return json.dumps(facts, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def pack_lines(state: GameState, inventory: list[dict[str, Any]]) -> list[str]:
    """Return one line per kind of thing in the pack, with the id of the first one."""
    found: dict[tuple[str, str, str], list[int]] = {}
    for row in inventory:
        item = state.entities.get(int(row["id"]))
        key = (str(row["name"]), str(row.get("equipped_slot") or ""), str(row["stats_text"]))
        entry = found.setdefault(key, [int(row["id"]), 0])
        entry[1] += item_qty(item) if item is not None else 1
    return [
        f"{iid}: {name}"
        + (f" x{count}" if count > 1 else "")
        + (f", worn: {worn}" if worn else "")
        + (f" ({stats})" if stats else "")
        for (name, worn, stats), (iid, count) in found.items()
    ]


def slim(state: GameState, ctx: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a packed context whose long lists are short."""
    out = {k: v for k, v in ctx.items() if v not in (None, "", [], {})}
    if "inventory" in out:
        out["inventory"] = pack_lines(state, out["inventory"])
        out["inventory_format"] = PACK_FORMAT
    near = []
    for e in out.get("adjacent_entities", ())[:_MAX_NEAR]:
        row = {k: e[k] for k in ("id", "kind", "name", "x", "y", "distance")}
        row |= {k: e[k] for k in ("stats_text", "hp") if e.get(k) is not None}
        near.append(row)
    if near:
        out["adjacent_entities"] = near
    # Every tile on its own would say the same hundreds of times.
    ground: dict[str, dict[str, Any]] = {}
    for t in sorted(out.pop("visible_tiles", ()), key=lambda t: abs(t["dx"]) + abs(t["dy"])):
        ground.setdefault(t["terrain"], {"name": t["name"], "nearest": [t["x"], t["y"]]})
    if ground:
        out["nearby_terrain"] = ground
    # `pantheon_status` says more about the same gods.
    for double in ("pantheon", "piety") if "pantheon_status" in out else ():
        out.pop(double, None)
    return out


def is_gear_talk(question: str, history: list[str]) -> bool:
    """Whether the player speaks of gear, or just did, as before "yes, do it"."""
    asked = [line for line in history if line.startswith("USER:")]
    return any(_GEAR_TOPIC.search(line) for line in (question, *asked[-3:]))


def _shorter(
    ctx: dict[str, Any], history: list[str], question: str
) -> Iterator[None]:
    """Shorten ``ctx`` and ``history`` in place, the least needed first."""
    low = question.lower()
    asked = {w[:5] for w in re.findall(r"\w{3,}", low) if w not in _FILLER}

    def leave_out(key: str) -> None:
        del ctx[key]
        ctx["left_out_for_space"] = [*ctx.get("left_out_for_space", ()), key]

    def is_asked(text: str) -> bool:
        return any(w[:5] in asked for w in re.findall(r"\w{3,}", text.lower()))

    wanted = []
    for key, topic in _SPARE:
        if key not in ctx:
            continue
        if topic and re.search(rf"\b(?:{topic})", low):
            wanted.append(key)
            continue
        leave_out(key)
        yield
    for key in _LISTS:
        rows = ctx.get(key)
        if isinstance(rows, dict) and len(rows) > _KEPT_TEMPLATES:
            first = sorted(rows, key=lambda k: not is_asked(f"{k.replace('_', ' ')} {rows[k]}"))
            ctx[key] = {k: rows[k] for k in first[:_KEPT_TEMPLATES]}
            yield
    # The stats of what is worn or asked about matter most.
    pack = ctx.get("inventory", ())
    plain = [i for i, line in enumerate(pack) if ", worn: " not in line and not is_asked(line)]
    # What could be worn can't be compared without its stats, so other things go before them.
    gear = [i for i in plain if _WEARABLE.search(pack[i])]
    asks_gear = bool(gear) and is_gear_talk(question, history)
    if plain:
        bare = set(plain) - set(gear) if asks_gear else set(plain)
        ctx["inventory"] = [
            line.split(" (", 1)[0] if i in bare else line for i, line in enumerate(pack)
        ]
        yield
    while len(history) > 3:
        del history[0]
        yield
    for i, line in enumerate(history[:-1]):
        if len(line) > 300:
            history[i] = line[:300] + "..."
            yield
    while len(ctx.get("handbook", ())) > 1:
        ctx["handbook"] = ctx["handbook"][:-1]
        yield
    for key in wanted:
        leave_out(key)
        yield
    if asks_gear:
        if "recent_messages" in ctx:
            leave_out("recent_messages")
            yield
        others = [
            line
            for line in ctx["inventory"]
            if ", worn: " not in line and not _WEARABLE.search(line) and not is_asked(line)
        ]
        if others:
            ctx["inventory"] = [line for line in ctx["inventory"] if line not in others]
            ctx["inventory_left_out"] = f"{len(others)} kinds of ammo, food, potions and the like"
            yield
        # The price says nothing about what a thing does.
        ctx["inventory"] = [re.sub(r", \d+ [^,()]+\)$", ")", line) for line in ctx["inventory"]]
        yield
        ctx["inventory"] = [
            line if ", worn: " in line or is_asked(line) else line.split(" (", 1)[0]
            for line in ctx["inventory"]
        ]
        yield
    while len(ctx.get("inventory", ())) > 10:
        rows = ctx["inventory"]
        gone = next(
            (i for i in reversed(range(len(rows)))
             if ", worn: " not in rows[i] and not is_asked(rows[i])),
            len(rows) - 1,
        )
        ctx["inventory"] = rows[:gone] + rows[gone + 1 :]
        if "inventory" not in ctx.get("left_out_for_space", ()):
            ctx["left_out_for_space"] = [*ctx.get("left_out_for_space", ()), "inventory"]
        yield
    while spare := [k for k in ctx if k not in _NEVER_DROPPED]:
        leave_out(max(spare, key=lambda k: len(dump(ctx[k]))))
        yield


def fit(
    ctx: dict[str, Any],
    question: str,
    render: Callable[[str, str], str],
    history: list[str] | None = None,
) -> str:
    """Return the prompt that ``render`` makes of the context and the talk, within the limit."""
    ctx, talk = dict(ctx), list(history or ())
    limit = prompt_limit()
    steps = _shorter(ctx, talk, question)
    while True:
        prompt = render(dump(ctx), "\n".join(talk))
        if len(prompt.encode()) <= limit or next(steps, steps) is steps:
            return prompt
