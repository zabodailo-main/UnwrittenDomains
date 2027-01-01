"""Books: dear and rare, read once, and what they teach stays."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from udom.ai.language import latin
from udom.engine.entities import Entity
from udom.engine.rng import Rng, derive_seed
from udom.engine.skills import BOOK_RANK, RARE_BOOK_RANK, taught_abilities
from udom.story.chronicle import append_event

if TYPE_CHECKING:
    from udom.engine.game import GameState

# Below this danger there are no books, and no unique ones below the second.
BOOK_DANGER, RARE_BOOK_DANGER = 5, 6
# A merchant near the start brings books to a hero of these levels too.
BOOK_LEVEL, RARE_BOOK_LEVEL = 8, 12
_CHEST_ODDS, _MAIN_CHEST_ODDS = 4, 35  # Percent of the containers with an ordinary book.
_SHOP_ODDS, _RARE_SHOP_ODDS = 60, 25  # Percent of the deliveries, and of the merchants.
RARE_PRICE = (3000, 5000)
_ATTRS = ("str", "dex", "con", "int", "wil", "cha", "luck")
# For rulesets without a "books" section. A world's content.json can change each of these.
_DEFAULTS: dict[str, dict[str, Any]] = {
    "ability": {"name": "Manual of {}", "value": 650, "reading": BOOK_RANK},
    "scripture": {
        "name": "Scripture of {}",
        "value": 400,
        "reading": BOOK_RANK,
        "favor": 20,
        "rival": -10,
    },
    "rare": {
        "name": "{author}'s Secrets of {}",
        "value": 2500,
        "reading": RARE_BOOK_RANK,
        "raise": 2,
    },
}


def book_kind(rules_def: dict[str, Any] | None, kind: str) -> dict[str, Any]:
    return {**_DEFAULTS[kind], **(rules_def or {}).get("books", {}).get(kind, {})}


def _title(kind: dict[str, Any], topic: str, author: str = "") -> str:
    return str(kind["name"]).replace("{author}", author).replace("{}", topic)


def _book(
    state: GameState, tid: str, kind: dict[str, Any], name: str, desc: str, **more: Any
) -> Entity:
    rare = bool(more.get("unique"))
    return state.entities.create(
        "item",
        name,
        "?",
        "magenta" if rare else "yellow",
        template_id=tid,
        tags={"consumable", "book", *(("unique",) if rare else ())},
        stats={"value": float(kind["value"])},
        state={"desc": desc, "reading": int(kind["reading"]), **more},
    )


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", latin(text)).strip("_")


def forge_book(state: GameState, rng: Rng, rules_def: dict[str, Any]) -> Entity | None:
    """Create an ordinary book, lying nowhere: it teaches an ability or serves a god."""
    known = set(state.player().state.get("abilities", ())) | taught_abilities()
    abilities = [a for a in rules_def.get("abilities", ()) if a["id"] not in known]
    gods = [g for g in state.pantheon if g.get("id")]
    if abilities and (not gods or rng.randint(1, 100) <= 60):
        ability = rng.choice(abilities)
        name = str(ability.get("name", ability["id"]))
        kind = book_kind(rules_def, "ability")
        return _book(
            state,
            f"book_ability_{ability['id']}",
            kind,
            _title(kind, name),
            f"Read it to learn the ability {name}.",
            ability=str(ability["id"]),
        )
    if not gods:
        return None
    return scripture(state, rng.choice(gods), rules_def)


def scripture(state: GameState, god: dict[str, Any], rules_def: dict[str, Any]) -> Entity:
    """Create the book of a god, lying nowhere."""
    from udom.gods.religion import short_god_name

    name = short_god_name(god)
    kind = book_kind(rules_def, "scripture")
    return _book(
        state,
        f"book_god_{_slug(str(god['id']))}",
        kind,
        _title(kind, name),
        f"Read it to win the favor of {god.get('name', name)}. A rival god will mind.",
        god=str(god["id"]),
        favor=int(kind["favor"]),
        rival=int(kind["rival"]),
    )


def forge_rare_book(state: GameState, rng: Rng, rules_def: dict[str, Any]) -> Entity:
    """Create a one-of-a-kind book, lying nowhere, that raises an attribute for good."""
    from udom.gen.fallback.names import npc_name

    attr = rng.choice(_ATTRS)
    label = _attr_name(attr, rules_def)
    kind = book_kind(rules_def, "rare")
    names = rules_def.get("places", {}).get("first_names")
    author = npc_name(rng, "Author", names).split(" the ", 1)[0]
    return _book(
        state,
        f"book_{attr}_{_slug(author)}",
        kind,
        _title(kind, label, author),
        f"Read it to raise your {label} for good. There is no other like it.",
        attr=attr,
        gain=int(kind["raise"]),
        unique=True,
    )


def _attr_name(attr: str, rules_def: dict[str, Any]) -> str:
    return next(
        (str(s.get("name", attr)) for s in rules_def.get("stats", ()) if s.get("id") == attr),
        attr.upper(),
    )


def _most(attr: str, rules_def: dict[str, Any]) -> float:
    stats = rules_def.get("stats", ())
    return float(next((s.get("max", 99) for s in stats if s["id"] == attr), 99))


def describe_book(book: Entity, rules_def: dict[str, Any] | None = None) -> str:
    """Return what reading the book does, in a few words."""
    if ability := book.state.get("ability"):
        names = {a["id"]: str(a["name"]) for a in (rules_def or {}).get("abilities", ())}
        effect = f"Teaches {names.get(ability, str(ability).replace('_', ' ').title())}"
    elif book.state.get("god"):
        effect = f"{int(book.state['favor']):+d} favor of its god"
    else:
        attr = str(book.state.get("attr", "")).upper()
        effect = f"{int(book.state.get('gain', 2)):+d} {attr} for good"
    return f"{effect}, Reading {book.state.get('reading', BOOK_RANK)}"


def book_in_container(
    state: GameState, box: Entity, rng: Rng, rules_def: dict[str, Any]
) -> Entity | None:
    """Return the book that a container holds, if it holds one."""
    if box.state.get("rare_book"):
        return forge_rare_book(state, rng, rules_def)
    if int(box.state.get("danger", 1)) < BOOK_DANGER:
        return None
    odds = _MAIN_CHEST_ODDS if box.state.get("main") else _CHEST_ODDS
    return forge_book(state, rng, rules_def) if rng.randint(1, 100) <= odds else None


def hide_rare_book(state: GameState, level_id: str, danger: int) -> None:
    """Put a unique book in the treasure chest on the last floor of a dangerous dungeon."""
    if danger < RARE_BOOK_DANGER:
        return
    for item in state.entities.items_on(level_id):
        if "container" in item.tags and item.state.get("main"):
            item.state["rare_book"] = True


def books_for_sale(
    state: GameState, merchant: Entity, danger: int, rules_def: dict[str, Any]
) -> list[Entity]:
    """Return the books of a new delivery. A merchant has at most one unique book ever."""
    hero = state.entities.get(state.player_id)
    if hero is None:
        return []
    level = int(hero.stats.get("level", 1))
    rng = Rng(derive_seed(state.seed, f"books:{merchant.id}:{state.turn}"))
    out: list[Entity] = []
    if danger >= BOOK_DANGER or level >= BOOK_LEVEL:
        if rng.randint(1, 100) <= _SHOP_ODDS and (book := forge_book(state, rng, rules_def)):
            out.append(book)
    ready = danger >= RARE_BOOK_DANGER or level >= RARE_BOOK_LEVEL
    if ready and not merchant.state.get("had_rare_book"):
        merchant.state["had_rare_book"] = True
        if rng.randint(1, 100) <= _RARE_SHOP_ODDS:
            rare = forge_rare_book(state, rng, rules_def)
            rare.state["asking"] = rng.randint(*RARE_PRICE)
            out.append(rare)
    return out


def book_problem(state: GameState, book: Entity, rules_def: dict[str, Any]) -> str:
    """Return why reading the book would be a waste, or an empty string."""
    hero = state.player()
    if (ability := book.state.get("ability")) and ability in hero.state.get("abilities", ()):
        return f"You know all that the {book.name} teaches. A merchant will buy it."
    if attr := book.state.get("attr"):
        if float(hero.stats.get(attr, 0)) >= _most(attr, rules_def):
            return f"Your {_attr_name(attr, rules_def)} can't rise any higher."
    return ""


def read_book(state: GameState, book: Entity, rules_def: dict[str, Any]) -> None:
    """Give the hero what the book teaches."""
    hero = state.player()
    if ability := book.state.get("ability"):
        hero.state["abilities"] = [*hero.state.get("abilities", ()), ability]
        names = {a["id"]: str(a["name"]) for a in rules_def.get("abilities", ())}
        text = f"You learn the ability {names.get(ability, ability)} (press z)."
    elif book.state.get("god"):
        text = _serve(state, book, rules_def)
    else:
        attr = str(book.state["attr"])
        raised = float(hero.stats.get(attr, 10)) + int(book.state["gain"])
        hero.stats[attr] = min(_most(attr, rules_def), raised)
        text = f"Your {_attr_name(attr, rules_def)} rises to {int(hero.stats[attr])} for good!"
    state.add_message(f"You read the {book.name}. {text}", "important")
    append_event(
        state,
        "discover",
        f"{hero.name} read the {book.name}.",
        actors=[f"e:{hero.id}"],
        weight=0.8 if book.state.get("unique") else 0.5,
        tags=["book"],
    )


def _serve(state: GameState, book: Entity, rules_def: dict[str, Any]) -> str:
    from udom.gods.pantheon import get_god, rival_gods
    from udom.gods.piety import PietyTracker

    tracker = PietyTracker(rules_def)
    god_id, rival = str(book.state["god"]), int(book.state["rival"])
    changes = [(god_id, int(book.state["favor"]))]
    changes += [(r, rival) for r in rival_gods(state.pantheon, god_id)]
    parts = []
    for gid, delta in changes[:2]:
        now = tracker.adjust(state, gid, delta)
        name = (get_god(state.pantheon, gid) or {}).get("name", gid)
        parts.append(f"{name}: favor {delta:+d}, now {now:+d}")
    return f"{'. '.join(parts)}."
