"""The turning picture of the hero on the character screen: what to draw, and which one to show."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.prompts import render_prompt
from udom.engine.items import is_launcher, item_hands, item_slot
from udom.gm.picture_library import read_json, write_json
from udom.ui.turning import dress

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

# One row of the sheet each. The item's name and look are put in for {}.
STANCES: dict[str, str] = {
    "unarmed": "empty hands, arms relaxed at the sides",
    "light": "a one-handed melee weapon in the right hand: {}",
    "shield": "a one-handed melee weapon in the right hand: {}; and a shield on the left arm: {}",
    "heavy": "a big two-handed melee weapon held across the body: {}",
    "pole": "a long staff or spear, upright in the right hand with its end on the ground: {}",
    "aim": "a light ranged weapon held ready in both hands, close to the body: {}",
    "big_gun": "a heavy ranged weapon held at the hip in both hands: {}",
    "throw": "a small sling, pistol, or throwing weapon in the raised right hand: {}",
}
# What to show instead of a row that came out unusable.
_NEXT_BEST = {
    "shield": ("light",),
    "light": ("shield",),
    "heavy": ("pole", "light"),
    "pole": ("heavy", "light"),
    "aim": ("big_gun",),
    "big_gun": ("aim",),
    "throw": ("light",),
}
_DEFAULTS = {
    "light": "a sword",
    "heavy": "a great axe",
    "pole": "a wooden staff",
    "aim": "a bow",
    "big_gun": "a heavy crossbow",
    "throw": "a sling",
}
# What is seen where nothing is worn: hair, a linen shirt and foot wraps.
_BARE = {"head": ("brown", "leather"), "body": ("white", "cloth"), "feet": ("brown", "cloth")}
_MATERIALS = {
    "mail": ("chain", "mail", "scale"),
    "metal": ("plate", "iron", "steel"),
    "cloth": ("robe", "cloth", "silk", "linen", "wool", "suit"),
    "leather": ("leather", "wooden", "hide", "oak", "travel"),
}
MAX_HERO_CHARS = 700
MIN_STANCES = 4


def _tags(item: Any, rules_def: dict[str, Any]) -> set[str]:
    own = item.get("tags", ()) if isinstance(item, dict) else item.tags
    template = _template(item, rules_def)
    return {str(t) for t in (*own, *template.get("tags", ()))}


def _template(item: Any, rules_def: dict[str, Any]) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    found = (t for t in rules_def.get("item_templates", ()) if t["id"] == item.template_id)
    return next(found, {})


def _weapon_stance(item: Any, rules_def: dict[str, Any]) -> str:
    """Return how a weapon is held, or an empty string if it is none."""
    hands = item_hands(item, rules_def)
    if is_launcher(item, rules_def):
        if hands == 1:
            return "throw"
        return "big_gun" if "heavy" in _tags(item, rules_def) else "aim"
    if item_slot(item, rules_def) == "missile":
        return "throw"
    if not hands:
        return ""
    if hands == 1:
        return "light"
    kind = str(_template(item, rules_def).get("id", ""))
    return "pole" if any(w in kind for w in ("staff", "spear", "pole", "lance")) else "heavy"


def _worn(state: GameState) -> dict[str, Entity]:
    found = ((s, state.entities.get(i)) for s, i in state.player().equipment.items())
    return {slot: item for slot, item in found if item is not None}


def _held(worn: dict[str, Entity]) -> Entity | None:
    return next((worn[s] for s in ("main_hand", "ranged", "missile") if s in worn), None)


def hero_stance(state: GameState, rules_def: dict[str, Any]) -> str:
    """Return the row of the sheet that shows what the hero holds now."""
    worn = _worn(state)
    weapon = _held(worn)
    stance = _weapon_stance(weapon, rules_def) if weapon is not None else ""
    return "shield" if stance == "light" and "off_hand" in worn else stance or "unarmed"


def _material(item: Entity, rules_def: dict[str, Any]) -> str:
    # A world may rename its plate armor to a "suit", so the template counts first.
    for kind in (item.template_id, item.name.lower()):
        for material, words in _MATERIALS.items():
            if any(w in kind for w in words):
                return material
    heavy = item.stats.get("armor", 0.0) >= 2 or "heavy" in _tags(item, rules_def)
    return "metal" if heavy or "weapon" in item.tags else "leather"


def hero_outfit(state: GameState, rules_def: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Return the color and material of each part of the hero's outfit."""
    worn = _worn(state)
    items = {"weapon": _held(worn)} | {s: worn.get(s) for s in ("head", "body", "feet", "off_hand")}
    return _BARE | {
        part: (item.color, _material(item, rules_def))
        for part, item in items.items()
        if item is not None
    }


def _look(item: Any, rules_def: dict[str, Any]) -> str:
    template = _template(item, rules_def)
    name = str(item["name"] if isinstance(item, dict) else item.name)
    desc = str(template.get("desc") or "")
    return " ".join(f"{name} ({desc})".split())[:140] if desc else name


def _hero_text(state: GameState, rules_def: dict[str, Any]) -> str:
    """Describe the hero with what the world says about their people, their calling and gear."""
    own = state.player().state
    parts = [f"{state.player_race} {state.player_class}".strip() or "a wandering adventurer"]
    for table, key in (("races", "race"), ("classes", "class")):
        entry = next((e for e in rules_def.get(table, ()) if e["id"] == own.get(key)), {})
        parts.append(str(entry.get("desc") or ""))
    worn = _worn(state)
    clothes = [_look(worn[s], rules_def) for s in ("head", "body", "feet") if s in worn]
    if clothes:
        parts.append(f"Wears {', '.join(clothes)}")
    parts.append(state.backstory)
    text = ". ".join(p.strip().rstrip(".") for p in parts if p.strip())
    return " ".join(text.split())[:MAX_HERO_CHARS]


def hero_prompt(prompt_id: str, state: GameState, rules_def: dict[str, Any]) -> str:
    """Ask for one sheet with the hero in every stance, holding weapons of this world."""
    examples: dict[str, Any] = {}
    shield: Any = None
    for template in rules_def.get("item_templates", ()):
        examples.setdefault(_weapon_stance(template, rules_def), template)
        if shield is None and item_slot(template, rules_def) == "off_hand":
            shield = template
    worn = _worn(state)
    weapon = _held(worn)
    if weapon is not None:
        examples[_weapon_stance(weapon, rules_def)] = weapon
    shield = worn.get("off_hand", shield)
    looks = _DEFAULTS | {s: _look(i, rules_def) for s, i in examples.items() if s}
    rows = []
    for n, (stance, text) in enumerate(STANCES.items(), 1):
        look = looks["light" if stance == "shield" else stance] if stance != "unarmed" else ""
        rows.append(
            f"{n}. " + text.format(look, _look(shield, rules_def) if shield else "a round shield")
        )
    concept = state.world_concept
    aesthetic = concept.get("aesthetic")
    motif = str(aesthetic.get("motif") or "") if isinstance(aesthetic, dict) else ""
    setting = f"{state.world_name}. {concept.get('premise') or concept.get('tone') or ''} {motif}"
    sheet = render_prompt(
        "illustration_hero",
        stances="\n".join(rows),
        setting=" ".join(setting.split())[:400],
        hero=_hero_text(state, rules_def),
    )
    return render_prompt(prompt_id, sheet=sheet.strip())


class HeroPictures:
    """The turning pictures of one run's hero, by stance."""

    def __init__(self, gallery: Path, run: str, seed: int) -> None:
        self._path = gallery / "heroes" / f"{run}.json"
        self._seed = seed
        raw = read_json(self._path)
        same = raw.get("seed") == seed
        stances = raw.get("stances") if same else None
        self._stances: dict[str, Any] = stances if isinstance(stances, dict) else {}
        self.announced = same and bool(raw.get("announced"))

    def __bool__(self) -> bool:
        return bool(self._stances)

    def _save(self) -> bool:
        data = {"seed": self._seed, "announced": self.announced, "stances": self._stances}
        return write_json(self._path, data)

    def mark_announced(self) -> None:
        self.announced = True
        self._save()

    def replace(self, stances: dict[str, Any]) -> bool:
        """Take new pictures. Returns whether they could be saved."""
        self._stances = stances
        return self._save()

    def show(self, state: GameState, rules_def: dict[str, Any]) -> dict[str, Any] | None:
        """Return the picture of the hero as they are armed and dressed now."""
        stance = hero_stance(state, rules_def)
        for name in (stance, *_NEXT_BEST.get(stance, ()), "unarmed", *self._stances):
            thumb = self._stances.get(name)
            if isinstance(thumb, dict):
                return dress(thumb, hero_outfit(state, rules_def))
        return None
