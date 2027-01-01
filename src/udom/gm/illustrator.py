"""Background illustrations: one AI sprite sheet is sliced into many ASCII pictures."""

from __future__ import annotations

import base64
import hashlib
import json
import random
import re
import threading
import time
import zlib
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from itertools import cycle, pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.budget import BudgetManager
from udom.ai.prompts import render_prompt
from udom.ai.provider import role_is_off
from udom.config import ROLE_DEFAULTS, data_dir
from udom.engine.items import item_stats_by_name
from udom.engine.recognition import is_unknown
from udom.gm.chat import _append_chat
from udom.gm.chat_subjects import (
    ART_MARKER,
    GRAVE_MARKER,
    caption_name,
    expire_graves,
    has_picture,
    is_picture,
    just_taken,
    npc_named,
)
from udom.gm.hero_art import MIN_STANCES, STANCES, HeroPictures, hero_prompt
from udom.gm.narrator import latest_slain
from udom.gm.picture_checks import PictureChecks
from udom.gm.picture_files import MAX_PER_NAME
from udom.gm.picture_library import (
    BOOK_LOOK,
    PictureLibrary,
    catalog,
    describe_item,
    describe_person,
    describe_world,
    read_json,
    subject_key,
    write_json,
)
from udom.gm.picture_settings import setting_of_world, text_of
from udom.gm.picture_sync import PictureSync
from udom.gm.picture_web import (
    WebSheets,
    copy_text,
    downloads_dir,
    new_downloads,
    remove_download,
    typed_path,
)
from udom.rules.content import stat_name
from udom.ui.art import pillow_available, slice_sheet
from udom.ui.art_bend import bend_art
from udom.ui.turning import slice_turns

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

# agy drew 100 of 100 sprites correctly at 10x10 for the price of one (docs/spikes/agy.md).
SHEET_GRID = 10
GRAVE_GRID = 4
# A picture costs a whole sheet, so its sheet also holds other designs of it, all of them moving.
LOOKS = 4
FRAMES = 4
_MOTIONS = {
    "creature": ("breathing in, body slightly raised", "limbs moved a little", "eyes half closed"),
    "item": ("a glint of light on its top", "the glint at its middle", "the glint at its bottom"),
    "other": ("its lights and loose parts moved a little", "moved a little more", "moving back"),
}
MAX_SUBJECT_CHARS = 300
_MIN_PAUSE_S = 60.0
_MAX_PAUSE_S = 8 * 86400.0
_BUSY_PAUSE_S = 1800.0
# How long the downloads folder is watched for the picture of a web prompt.
_WATCH_S = 3600.0
_MISSING_CHECK_S = 5.0
# A new world with this share of creatures and items in the library needs no sheet of its own.
_ENOUGH_IN_LIBRARY = 0.75

_COLOR_NAME_RGB: dict[str, tuple[int, int, int]] = {
    "white": (210, 210, 215),
    "grey": (145, 150, 160),
    "brown": (150, 105, 65),
    "yellow": (215, 190, 105),
    "green": (80, 160, 85),
    "cyan": (90, 190, 200),
    "blue": (75, 115, 205),
    "red": (185, 75, 65),
    "magenta": (175, 95, 180),
}

_GRAVE_TEMPLATES: tuple[str, ...] = (
    "Weathered stone headstone on a shallow mound",
    "Stacked cairn of rough stones",
    "Notched weapon driven into a fresh grave mound",
    "Cracked stone sarcophagus lid resting half-sunk",
    "Moss-flecked narrow obelisk marker",
    "Flat stone slab with a small flickering lantern",
    "Bone-ringed cairn memorial",
    "Carved runic stele leaning slightly",
    "Forged iron cross planted in packed earth",
    "Sunken arched niche grave marker",
    "Fresh mound topped with a shattered shield",
    "Tall funerary urn on a low plinth",
    "Simple headstone with pale resting blossoms",
    "Chained metal plaque bolted to a marker stone",
    "Ancient monolith slab scratched with epitaphs",
    "Small candlelit memorial plinth",
)

# Fills the cells left over in worlds whose content pack brings no ``sights`` of its own.
_COMMON_SUBJECTS = (
    "Town: walled frontier town with a gate",
    "Dungeon: dark stone dungeon entrance",
    "Cave: rocky cave mouth",
    "Altar: carved stone altar with candles",
    "Stairs: stone stairs leading down",
    "Forest: dense dark trees",
    "Mountain: snowy peak",
    "Swamp: murky swamp with reeds",
    "Lava: glowing lava pool",
    "Merchant: traveling merchant with a pack",
    "Priest: robed priest with a holy symbol",
    "Innkeeper: cheerful innkeeper with a mug",
    "Guard: town guard with a spear",
    "Blacksmith: blacksmith at an anvil",
    "Tavern: cozy timber tavern",
    "Shrine: small roadside shrine",
    "Treasure Chest: open chest of gold",
    "Campfire: campfire at night",
    "Ruins: broken stone columns",
    "Graveyard: old crooked tombstones",
    "Bridge: stone bridge over a river",
    "Tower: lonely watchtower",
    "Vault: sealed iron vault door",
)


def _clock(timestamp: float) -> str:
    """Format a local time as ``13:05``, with the date if it is not today."""
    when = time.localtime(timestamp)
    today = when[:3] == time.localtime()[:3]
    return time.strftime("%H:%M" if today else "%H:%M on %d %b", when)


def scene_subject(state: GameState) -> str:
    """Describe what the player can currently see, for ``/draw`` without a subject."""
    level = state.current_level()
    seen = [
        e.name
        for e in state.entities.on_level(level.id)
        if e.id != state.player_id
        and e.pos is not None
        and (e.pos[1], e.pos[2]) in level.visible
    ]
    hero = f"{state.player_race} {state.player_class}".strip() or "adventurer"
    where = f"{level.name}, turn {state.turn}: a {hero} hero standing in {level.name}"
    return f"{where}, facing {', '.join(seen[:3])}" if seen else where


def hero_subject(state: GameState) -> str:
    """Describe the hero's portrait. It has no name, so heroes of the same kind can share it."""
    kind = " ".join(f"{state.player_race} {state.player_class}".split()) or "Wandering"
    return f"{kind} hero: head and shoulders portrait of the adventurer, looking at the viewer"


def _named_subject(state: GameState, subject: str) -> str:
    """Return the hero's portrait for "me" or the hero's name, and else ``subject``.

    "Book <title>" is the book of that title.
    """
    own = {"me", "myself", "my hero", "my character", state.player().name.lower()}
    if subject.lower() in own:
        return hero_subject(state)
    key = subject_key(subject).removeprefix("the ").removeprefix("book ")
    title = next((b.name for b in _known_books(state) if subject_key(b.name) == key), "")
    return f"{title}: {BOOK_LOOK}" if title else subject


def _known_books(state: GameState) -> list[Entity]:
    """Return the recognized books. They are made during the game, so no catalog lists them."""
    books = {
        subject_key(e.name): e
        for e in state.entities.all()
        if "book" in e.tags and not is_unknown(e)
    }
    return list(books.values())


def grave_env_info(
    state: GameState,
    rules_def: dict[str, Any],
) -> tuple[str, str, tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    """Return ``(env_key, env_desc, wall_rgb, floor_rgb, accent_rgb)`` for the current level."""
    lvl = state.current_level()
    kind = str(getattr(lvl, "kind", "dungeon") or "dungeon")
    tdefs = {str(t["id"]): t for t in rules_def.get("terrain", ())}
    if kind == "overworld_chunk":
        wall_tid, floor_tid = "mountain", "grass"
        lighting = "open twilight sky"
    elif kind == "town":
        wall_tid, floor_tid = "wall", "road"
        lighting = "warm lantern light"
    else:
        wall_tid = "cave_wall" if "cave_wall" in lvl.terrain else "wall"
        floor_tid = "cave_floor" if "cave_floor" in lvl.terrain else "floor"
        lighting = "dim torchlight and cold shadow"
    wall_col = str(tdefs.get(wall_tid, {}).get("color", "white")).lower()
    floor_col = str(tdefs.get(floor_tid, {}).get("color", "grey")).lower()
    wc = state.world_concept if isinstance(state.world_concept, dict) else {}
    aesthetic = wc.get("aesthetic", {}) if isinstance(wc.get("aesthetic"), dict) else {}
    palette = aesthetic.get("palette") or ()
    accent_col = str(palette[0]).lower() if palette else ("cyan" if kind != "town" else "yellow")
    wall_rgb = _COLOR_NAME_RGB.get(wall_col, (175, 175, 185))
    floor_rgb = _COLOR_NAME_RGB.get(floor_col, (110, 110, 120))
    accent_rgb = _COLOR_NAME_RGB.get(accent_col, (120, 185, 200))
    env_key = re.sub(r"[^a-z0-9_]+", "_", f"{kind}_{wall_col}_{floor_col}".lower())
    env_desc = f"{lvl.name} ({wall_col} walls, {floor_col} ground, {lighting})"
    return env_key, env_desc, wall_rgb, floor_rgb, accent_rgb


def pick_grave_subjects(state: GameState, rules_def: dict[str, Any]) -> list[str]:
    """Return 16 varied environment-matched grave descriptions for one 4x4 canvas."""
    _, env_desc, _, _, _ = grave_env_info(state, rules_def)
    return [f"Grave {i}: {tpl} in {env_desc}" for i, tpl in enumerate(_GRAVE_TEMPLATES, 1)]


def _grave_name(index: int) -> str:
    return " ".join(_GRAVE_TEMPLATES[index].split()[:5])


def _procedural_grave_thumb(
    wall_rgb: tuple[int, int, int],
    floor_rgb: tuple[int, int, int],
    accent_rgb: tuple[int, int, int],
    variant: int = 0,
) -> dict[str, Any]:
    """Create an instant 32x32 environment-tinted grave pixel-art thumbnail."""
    w, h = 32, 32
    raw = bytearray(w * h * 3)

    def _scale(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
        return (
            max(0, min(255, int(rgb[0] * factor))),
            max(0, min(255, int(rgb[1] * factor))),
            max(0, min(255, int(rgb[2] * factor))),
        )

    def _set(x: int, y: int, rgb: tuple[int, int, int]) -> None:
        if 0 <= x < w and 0 <= y < h:
            idx = (y * w + x) * 3
            raw[idx], raw[idx + 1], raw[idx + 2] = rgb

    stone = _scale(wall_rgb, 0.92)
    stone_hi = _scale(wall_rgb, 1.15)
    stone_dk = _scale(wall_rgb, 0.55)
    ground = _scale(floor_rgb, 0.72)
    ground_dk = _scale(floor_rgb, 0.45)
    glow = _scale(accent_rgb, 0.95)
    shape = variant % 4

    # Ground base + rounded grave mound.
    for y in range(22, 30):
        for x in range(4, 28):
            dist = abs(x - 16)
            if y >= 25 or dist < (y - 20) * 3:
                _set(x, y, ground if (x + y) % 3 else ground_dk)

    if shape == 0:  # Classic arched headstone
        for y in range(9, 23):
            for x in range(10, 22):
                if y == 9 and (x < 12 or x > 19):
                    continue
                if y == 10 and (x < 11 or x > 20):
                    continue
                col = stone_hi if x == 10 or y == 9 else (stone_dk if x == 21 else stone)
                _set(x, y, col)
        for y in range(13, 18):
            _set(15, y, glow)
            _set(16, y, glow)
        for x in range(13, 19):
            _set(x, 14, glow)
    elif shape == 1:  # Stacked stone cairn
        for row_y, half_w in ((21, 7), (19, 6), (17, 5), (15, 4), (13, 3), (11, 2)):
            for y in range(row_y - 1, row_y + 1):
                for x in range(16 - half_w, 16 + half_w):
                    col = stone_hi if y == row_y - 1 and x < 16 else (
                        stone_dk if x >= 16 + half_w - 2 else stone
                    )
                    _set(x, y, col)
        _set(15, 10, glow)
        _set(16, 10, glow)
    elif shape == 2:  # Iron cross / sword planted in mound
        for y in range(7, 23):
            _set(15, y, stone_hi)
            _set(16, y, stone_dk)
        for x in range(11, 21):
            _set(x, 12, stone_hi)
            _set(x, 13, stone)
        _set(15, 7, glow)
        _set(16, 7, glow)
    else:  # Tall tapered obelisk
        for y in range(7, 23):
            half = 2 if y < 10 else (3 if y < 16 else 4)
            for x in range(16 - half, 16 + half):
                col = stone_hi if x == 16 - half else (stone_dk if x == 16 + half - 1 else stone)
                _set(x, y, col)
        for y in range(10, 20, 3):
            _set(15, y, glow)

    # Soft ambient accent motes near the grave.
    for mx, my in ((7, 13), (24, 15), (9, 8), (22, 10)):
        _set(mx, my, glow)
    return {
        "w": w,
        "h": h,
        "pixel_aspect": 1,
        "rgb": base64.b64encode(bytes(raw)).decode("ascii"),
    }


def _caption(name: str, source: str, stats: str = "") -> str:
    caption = f"Illustration: {name} ({stats})" if stats else f"Illustration: {name}"
    if source:
        same = subject_key(source) == subject_key(name)
        caption += " (library)" if same else f" (library: {source})"
    return caption


def _note_source(note: str) -> str:
    """Return the library page that a note of ``picture_for`` names."""
    if note.startswith("Picture: ") and note.endswith(" (library)"):
        return note.removeprefix("Picture: ").removesuffix(" (library)").strip()
    return ""


def _template_subject(template: dict[str, Any]) -> str:
    if template.get("desc"):
        return f"{template['name']}: {template['desc']}"
    kind = str(template.get("category") or "creature")
    words = [str(template.get("color", "")), *map(str, template.get("tags", ())[:2]), kind]
    return f"{template['name']}: {' '.join(dict.fromkeys(w for w in words if w))}"


def find_mentioned_subjects(
    text: str,
    state: GameState,
    rules_def: dict[str, Any],
) -> list[tuple[str, str]]:
    """Return deduplicated ``(gallery_key, subject)`` pairs mentioned in ``text``.

    Matches monster/item templates and non-player world entities case-insensitively,
    preferring longer multi-word names over shorter prefixes and ordered by first mention.
    """
    if not text:
        return []
    candidates: dict[str, tuple[str, str]] = {}
    for tpl in (*rules_def.get("monster_templates", ()), *rules_def.get("item_templates", ())):
        name = str(tpl.get("name", "")).strip()
        if len(name) < 3:
            continue
        key = subject_key(name)
        if key and key not in candidates:
            candidates[key] = (name, _template_subject(tpl))
    for ent in state.entities.all():
        if ent.kind not in ("actor", "item") or ent.id == state.player_id:
            continue
        name = str(ent.name or "").strip()
        if len(name) < 3:
            continue
        key = subject_key(name)
        if key and key not in candidates:
            candidates[key] = (name, f"{name}: {ent.kind}")

    ranked = sorted(candidates.items(), key=lambda item: len(item[1][0]), reverse=True)
    matched: list[tuple[int, str, str]] = []
    covered: list[tuple[int, int]] = []
    for key, (name, subject) in ranked:
        pat = re.compile(rf"\b{re.escape(name)}(?:es|s)?\b", re.IGNORECASE)
        for m in pat.finditer(text):
            s0, s1 = m.span()
            if any(s0 < e1 and s1 > e0 for e0, e1 in covered):
                continue
            covered.append((s0, s1))
            matched.append((s0, key, subject))
            break
    matched.sort(key=lambda item: item[0])
    return [(key, subject) for _, key, subject in matched]


def library_subjects(
    rules_def: dict[str, Any], pantheon: Sequence[dict[str, Any]] = ()
) -> list[str]:
    """List what a world needs pictures of: its own content, then common sights.

    This may be more than fits on one sheet.
    """
    out = [
        _template_subject(t)
        for t in (*rules_def.get("monster_templates", ()), *rules_def.get("item_templates", ()))
        if t.get("name")
    ]
    out += [
        f"{g['name']}: higher power of {g.get('domain', 'mystery')}"
        for g in pantheon
        if g.get("name")
    ]
    out += [
        f"{p['name']}: {p.get('desc', 'adventurer')}"
        for p in (*rules_def.get("races", ()), *rules_def.get("classes", ()))
        if p.get("name")
    ]
    out += rules_def.get("places", {}).get("sights") or _COMMON_SUBJECTS
    unique = {subject_key(s): " ".join(s.split())[:MAX_SUBJECT_CHARS] for s in reversed(out)}
    return list(reversed(unique.values()))


def pick_subjects(
    state: GameState,
    rules_def: dict[str, Any],
    subject: str,
    drawn: set[str],
    count: Callable[[str], int] = lambda _: 0,
) -> list[str]:
    """Return the requested subject, then undrawn world content.

    What has the fewest pictures by ``count`` comes first, and then what is nearest.
    """
    here = {subject_key(e.name) for e in state.entities.on_level(state.current_level_id)}
    skip = drawn | {subject_key(subject)}
    books = [f"{b.name}: {BOOK_LOOK}" for b in _known_books(state)]
    everything = [*books, *library_subjects(rules_def, state.pantheon)]
    rest = [s for s in everything if subject_key(s) not in skip]
    # The sort is stable, so monsters stay ahead of items within each group.
    rest.sort(key=lambda s: (count(s), subject_key(s) not in here))
    return [subject, *rest]


@dataclass(frozen=True)
class Cell:
    """One cell of a sheet. A ``look`` is another design of a subject that has its own cell."""

    key: str
    text: str
    look: bool = False
    first: int | None = None  # For an animation frame, the index of the cell it belongs to.


def plan_sheet(
    subjects: Sequence[str],
    rules_def: dict[str, Any],
    *,
    known: Sequence[str] = (),
    requested: bool = True,
    moving: bool = False,
    count: Callable[[str], int] = lambda _: 0,
) -> list[Cell]:
    """Use every cell of a sheet, because a full one costs the same as a single picture.

    A requested first subject gets ``LOOKS`` moving designs, and each other subject one still
    picture. Creatures move if there is room. Whatever is left becomes more moving designs of
    ``known``, which lists the world's content by importance. ``count`` tells how many pictures
    a subject has. No subject gets more than ``MAX_PER_NAME``, so cells may be left empty.

    ``moving`` lets every subject move if two sheets hold them all. The second sheet is for those
    that this one leaves out.
    """
    kinds = catalog(rules_def)
    # Each entry is [subject, is another design, number of cells].
    plan: list[list[Any]] = []
    if requested:
        looks = max(1, min(LOOKS, MAX_PER_NAME - count(subjects[0])))
        plan = [[subjects[0], n > 0, FRAMES] for n in range(looks)]
        subjects = subjects[1:]
    room = SHEET_GRID**2 - sum(p[2] for p in plan)
    size = FRAMES if moving and len(subjects) * FRAMES <= 2 * SHEET_GRID**2 else 1
    rest: list[list[Any]] = [[s, False, size] for s in subjects[: room // size]]
    room -= len(rest) * size
    for entry in rest:
        creature = kinds.get(subject_key(entry[0]), {}).get("group") == "creature"
        if creature and size == 1 and room >= FRAMES - 1:
            entry[2] = FRAMES
            room -= FRAMES - 1
    plan += rest
    again = [s for s in known if subject_key(s) in kinds] or [str(p[0]) for p in plan[:1]]
    planned = Counter(subject_key(str(p[0])) for p in plan)
    left = {s: MAX_PER_NAME - count(s) - planned[subject_key(s)] for s in again}
    for subject in cycle(again):
        if room <= 0 or not any(n > 0 for n in left.values()):
            break
        if left[subject] > 0:
            left[subject] -= 1
            plan.append([subject, True, min(FRAMES, room)])
            room -= FRAMES

    cells: list[Cell] = []
    for subject, look, size in plan:
        key, first = subject_key(subject), len(cells)
        name, _, about = (part.strip() for part in subject.partition(":"))
        text = f"{name}, a clearly different design: {about or name}" if look else subject
        cells.append(Cell(key, text, look))
        motions = _MOTIONS[kinds.get(key, {}).get("group", "other")]
        cells += [
            Cell(
                key,
                f"{name}, frame {n} of {size}: cell {first + 1} again, {motion}",
                look=True,
                first=first,
            )
            for n, motion in enumerate(motions[: size - 1], 2)
        ]
    return cells


def _looks(gallery: dict[str, Any], key: str) -> list[str]:
    """Return the gallery keys of all designs of ``key``, the main one first."""
    out = [key]
    while f"{key}~{len(out)}" in gallery:
        out.append(f"{key}~{len(out)}")
    return out


def money_subject(subject: str, rules_def: dict[str, Any]) -> str:
    """Return one subject for any amount of the world's money, or an empty string.

    Otherwise "2 gold" and "10 gold" would each cost a drawing.
    """
    money = stat_name(rules_def, "gold")
    name, _, about = (part.strip() for part in subject.partition(":"))
    if not re.fullmatch(rf"(?:\d+ )?{re.escape(subject_key(money))}", subject_key(name)):
        return ""
    if about in ("", "item"):
        about = "a small pile of coins or notes, the money of this world"
    return f"{money.title()}: {about}"


def _money_designs(gallery: dict[str, Any], key: str) -> list[str]:
    """Return the gallery keys of all pictures of this money, whatever amount they were made for."""
    amount = re.compile(rf"\d+ {re.escape(key)}(?:~\d+)?")
    keys = [*(k for k in _looks(gallery, key) if k in gallery), *filter(amount.fullmatch, gallery)]
    out: list[str] = []
    for k in keys:
        if all(gallery[k] != gallery[o] for o in out):
            out.append(k)
    return out


def _cut(data: bytes, grid: int, cells: Sequence[Cell], *, regroup: bool = False) -> list[Any]:
    """Slice a sheet. ``regroup`` finds the right place for frames that don't fit their sprite.

    They belong to the next sprite if its frames began too early, or else move together.
    """
    groups: dict[int, list[int]] = {}
    for i, cell in enumerate(cells):
        groups.setdefault(i if cell.first is None else cell.first, []).append(i)
    pictures = slice_sheet(data, grid, list(groups.values()))
    if not regroup:
        return pictures
    rest = {f: [i for i in g[1:] if pictures[i] is not None] for f, g in groups.items()}
    if not any(rest.values()):
        return pictures
    fitting = {f: [i for i in g if i not in rest[f]] for f, g in groups.items()}
    for first, following in pairwise(groups):
        # Only the last cells of a group can be early frames of the next one.
        if rest[first] and rest[first][-1] == groups[first][-1]:
            fitting[following] += rest[first]
    pictures = slice_sheet(data, grid, list(fitting.values()))
    for first, following in pairwise(groups):
        rest[first] = [i for i in rest[first] if pictures[i] is not None]
        fitting[following] = [i for i in fitting[following] if i not in rest[first]]
    if all(len(r) < 2 for r in rest.values()):
        return pictures
    return slice_sheet(data, grid, [*fitting.values(), *(r for r in rest.values() if r)])


def _main_and_looks(
    cells: Sequence[Cell], pictures: Sequence[Any]
) -> tuple[dict[str, Any], list[tuple[str, Any]]]:
    """Split a sheet's usable pictures into one per subject, and further designs."""
    thumbs: dict[str, Any] = {}
    looks: list[tuple[str, Any]] = []
    wanted = {c.key for c in cells if not c.look}
    for cell, thumb in zip(cells, pictures, strict=False):
        if thumb is None:
            continue
        # If a subject's own cell came out unusable, its next design takes the place.
        if cell.key in wanted and cell.key not in thumbs:
            thumbs[cell.key] = thumb
        else:
            looks.append((cell.key, thumb))
    return thumbs, looks


def _sheet_prompt(
    prompt_id: str, cells: Sequence[Cell], world_name: str, concept: dict[str, Any], grid: int
) -> str:
    lines = [f"{i}. {c.text}" for i, c in enumerate(cells, 1)]
    if len(cells) < grid * grid:
        lines.append(f"Leave all cells after {len(cells)} empty and black.")
    mood = str(concept.get("premise") or concept.get("tone") or "")
    sheet = render_prompt(
        "illustration_sheet",
        grid=grid,
        cells=grid * grid,
        setting=" ".join(f"{world_name}. {mood}".split())[:200],
        subjects="\n".join(lines),
    )
    return render_prompt(prompt_id, sheet=sheet.strip())


def _is_square(data: bytes) -> bool:
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        return 0.9 <= image.width / image.height <= 1.1


def _world_setting(concept: dict[str, Any], rules_def: dict[str, Any] | None) -> str:
    """Return the era of a world from its story, or from its content if the story is silent."""
    concept = concept or {}
    story = [str(concept.get(k) or "") for k in ("name", "premise", "cosmology")]
    return setting_of_world(story, str(concept.get("tech_era") or "")) or setting_of_world(
        text_of(about) for about in catalog(rules_def or {}).values()
    )


def _bent(
    thumb: dict[str, Any], subject: str, source: str, want: dict[str, Any] | None
) -> dict[str, Any]:
    """Change a borrowed picture a little, unless it shows exactly what was asked for."""
    key = subject_key(subject)
    if subject_key(source) == key:
        return thumb
    want = want or {}
    # A new color for the main part would paint people's faces.
    solid = want.get("group") in ("creature", "item") and want.get("type") != "person"
    return bend_art(thumb, key, str(want.get("color") or "") if solid else "")


def _creature_kind(state: GameState, rules_def: dict[str, Any], key: str) -> str:
    """Return the key of the kind that a creature with its own name, like "lucky alit", is."""
    ids = {e.template_id for e in state.entities.all() if subject_key(e.name) == key}
    templates = rules_def.get("monster_templates", ())
    return next((subject_key(str(t["name"])) for t in templates if t["id"] in ids), "")


def _is_person(state: GameState, key: str) -> bool:
    """Return whether ``key`` names somebody like "caleb the town warden"."""
    if key == subject_key(hero_subject(state)):
        return True
    return bool(re.fullmatch(r"[\w'’-]+ the [\w'’ -]+", key)) or any(
        "npc" in e.tags and subject_key(e.name) == key for e in state.entities.all()
    )


# The subject of a web prompt for the hero's turning picture, and what the player types for it.
HERO_SHEET = "your turning picture"
_HERO_WORDS = {"hero", "@", "my turning picture", HERO_SHEET}

_OFFLINE_REASON = "Illustrations need live AI, and this game is running offline."


class Illustrator:
    """Draws one sheet at a time in the background and keeps the sliced pictures per run.

    Pictures from earlier worlds come first: a sheet is drawn only when none of them fits. A
    borrowed picture is remembered but not copied, so a later sheet can still replace it.

    Only the worker thread calls ``agy``. Game state and the gallery change only in
    ``request`` and ``collect``, which the UI thread calls. ``start_library`` may run
    before the game state exists; the first ``collect`` then stores its pictures.
    """

    def __init__(
        self,
        provider: Any = None,
        budget: BudgetManager | None = None,
        *,
        gallery_dir: Path | None = None,
    ) -> None:
        self.stopped: Callable[[], str] = lambda: ""  # Why the world gets nothing new, if so.
        self._provider = provider
        self._generate = getattr(provider, "generate_image", None)
        self._budget = budget
        if budget is not None:
            # Saves made before this role existed would otherwise treat it as unlimited.
            budget.caps.setdefault("illustration", int(ROLE_DEFAULTS["illustration"]["cap"]))
        self._gallery_dir = gallery_dir
        self._gallery: dict[str, Any] | None = None
        self._ids: dict[str, str] = {}
        self._texts: dict[str, str] = {}
        self._borrowed: dict[str, list[Any]] = {}
        self._setting_known = False
        self._file_in_use = False
        self._gallery_lock = threading.RLock()
        self._library = PictureLibrary(gallery_dir or data_dir() / "gallery")
        self.checks = PictureChecks(self._library, provider, budget)
        self.sync: PictureSync | None = None
        self._notice = ""
        self._told_missing: set[str] = set()
        self._next_missing_check = 0.0
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._result: dict[str, Any] = {}
        self._web_plan: dict[str, Any] | None = None  # Set while a web sheet is imported.
        self._web_auto = False
        self._hero: HeroPictures | None = None
        self._drawing_hero = False
        self._hero_attempted = False
        # The subject of a failed drawing, and whether the player had asked for it.
        self._web_offer: tuple[str, bool] | None = None
        self._waiting: dict[str, Any] | None = None
        self._waiting_read = False
        self._next_scan = 0.0
        self._sizes: dict[Path, tuple[int, int]] = {}
        self._tried: set[tuple[Path, tuple[int, int]]] = set()
        self._subject = ""
        self._library_keys: frozenset[str] = frozenset()
        self._started = 0.0
        self.unseen = False
        self._auto_attempted: set[str] = set()
        self._times_shown: dict[str, int] = {}
        self._silent_auto = False
        self._quiet = False
        self._grave_attempted: set[str] = set()
        self._pauses: dict[str, float] | None = None
        self._pending_grave_env = ""
        self._pending_grave_entry: dict[str, Any] | None = None
        self._last_grave_idx = -1
        self._kills: int | None = None  # The hero's, as far as they have graves.
        self._asked_turn = 0
        self.dead_keys: set[str] = set()  # Killed since the last frame of the map.
        self._shown_graves: list[str] = []
        self._rules_def: dict[str, Any] | None = None

    @property
    def pending(self) -> bool:
        """``True`` from the start of a drawing until ``collect`` has delivered it."""
        return self._thread is not None

    @property
    def watching(self) -> bool:
        """``True`` while downloads are added for the latest web prompt, the first or more."""
        plan = self._waiting
        return plan is not None and 0 <= time.time() - float(plan["created"]) < _WATCH_S

    @property
    def elapsed_s(self) -> int:
        return int(time.monotonic() - self._started) if self.pending else 0

    def unavailable_reason(self, state: GameState) -> str:
        """Explain why no new picture can be drawn, or return an empty string."""
        if state.offline_mode:
            return _OFFLINE_REASON
        return self._blocked_reason()

    def can_show(self, state: GameState) -> bool:
        """Return whether a picture request has any chance of being answered."""
        return not self.unavailable_reason(state) or bool(self._library.pictures())

    def library_summary(self) -> str:
        # A new instance also counts the pictures drawn since this game started.
        summary = PictureLibrary(self._gallery_dir or data_dir() / "gallery").summary()
        return f"{summary}\n{self.sync_summary()}"

    def status(self, state: GameState, rules_def: dict[str, Any]) -> str:
        """Tell how many creatures and items have a picture, and what waits to be drawn."""
        self._rules_def = rules_def
        drawn = self._load_gallery(state)
        counts: dict[str, Counter[str]] = {"creature": Counter(), "item": Counter()}
        missing = []
        books = {subject_key(b.name): describe_item(b) for b in _known_books(state)}
        for key, want in {**books, **catalog(rules_def)}.items():
            if key in drawn or self._library.count(key):
                kind = "own"
            else:
                kind = "similar" if self._library.find(key, want) is not None else "none"
            counts[want["group"]][kind] += 1
            if kind != "own" and want["group"] == "item":
                missing.append(want["name"])
        lines = [
            f"This world's {group}s: {n['own']} of {n.total()} have their own picture, "
            f"{n['similar']} borrow a similar one, {n['none']} have none."
            for group, n in counts.items()
        ]
        if sum(n["own"] for n in counts.values()) < sum(n.total() for n in counts.values()):
            if missing:  # Names of creatures could spoil a surprise.
                more = f" and {len(missing) - 5} more" if len(missing) > 5 else ""
                lines.append(f"Items without their own: {', '.join(missing[:5])}{more}.")
            lines.append("/web copies a prompt that draws the missing ones on the web.")
        plan = self._waiting_plan(state)
        if plan is not None:
            what = str(plan.get("subject", "")).split(":", 1)[0] or "this world"
            until = _clock(float(plan["created"]) + _WATCH_S)
            lines.append(
                f"A web prompt for {what} waits for its picture; the game watches "
                f"{downloads_dir()} until {until}."
            )
        else:
            lines.append("No web prompt waits for its picture.")
        if not self._heroes(state):
            lines.append(f"The hero has no turning picture yet. {self._hero_offer()}")
        return "\n".join(lines)

    def sync_summary(self) -> str:
        if self.sync is None:
            return "Sharing between machines is off: offline, or the game was not started from git."
        if self.sync.share:
            return f"Shared pictures: download and upload are on ({self.sync.status})."
        return (
            f"Shared pictures: download is on ({self.sync.status}), upload is off. "
            "/library share on also uploads yours."
        )

    def _can_draw(self, state: GameState, subject: str) -> bool:
        """Return whether a picture of ``subject`` may be drawn without being asked for."""
        return (
            not self.pending
            and subject_key(subject) not in self._auto_attempted
            and not self._auto_blocked(state)
            and not self._library.is_full(subject)
        )

    def _show_full(self, state: GameState, subject: str) -> None:
        """Show the next one of all pictures with this name, because no more are drawn."""
        key = subject_key(subject)
        named = self._library.named(key)
        turn = self._times_shown.get(key, 0) % len(named)
        self._times_shown[key] = turn + 1
        thumb = self._library.thumb(named[turn].id)
        if thumb is not None:
            note = f" (picture {turn + 1} of {len(named)}, no more are drawn)"
            self._show(state, subject, thumb, note=note)

    def _blocked_reason(self) -> str:
        if not callable(self._generate):
            return _OFFLINE_REASON
        if stopped := self.stopped():
            return f"{stopped} Pictures you already have still work."
        if role_is_off(self._provider, "illustration"):
            return (
                "Drawing is off with the current AI models. Settings (=) changes that. "
                "Pictures you already have still work."
            )
        if not pillow_available():
            return "Illustrations need the Pillow package. Quit and run 'make setup' to add it."
        if self._budget is not None and not self._budget.can_spend("illustration"):
            return "The illustration budget for this run is used up."
        until = self._paused_until()
        if until:
            return (
                "Google's picture quota is used up, and AI credits don't cover pictures. "
                f"Drawing is paused until {_clock(until)}. Pictures you already have still work."
            )
        return ""

    def _auto_blocked(self, state: GameState) -> bool:
        """Return whether no picture may be drawn without the player asking for it."""
        return bool(self.unavailable_reason(state) or self._paused_until("busy_until"))

    def _busy_text(self) -> str:
        return (
            "Google's picture server is busy, so nothing was drawn. Automatic pictures are off "
            f"until {_clock(self._paused_until('busy_until'))}. /draw still tries at once, but "
            "each try uses tokens."
        )

    def _pause_path(self) -> Path:
        # The quota belongs to the account, so every run shares one pause.
        return (self._gallery_dir or data_dir()) / "picture_pause.json"

    def _paused_until(self, kind: str = "until") -> float:
        """Return when drawing may resume, or 0 if it is not paused.

        ``until`` is the quota reset and stops all drawing. ``busy_until`` only stops drawing
        that the player did not ask for.
        """
        if self._pauses is None:
            self._pauses = {}
            try:
                raw = json.loads(self._pause_path().read_text(encoding="utf-8"))
                self._pauses = {str(k): float(v) for k, v in raw.items()}
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        until = self._pauses.get(kind, 0.0)
        return until if 0 < until - time.time() <= _MAX_PAUSE_S else 0.0

    def _pause(self, seconds: float, kind: str = "until") -> None:
        until = time.time() + min(max(seconds, _MIN_PAUSE_S), _MAX_PAUSE_S)
        self._pauses = {**(self._pauses or {}), kind: until}
        path = self._pause_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self._pauses), encoding="utf-8")
        except OSError:
            pass

    def request(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        subject: str,
        *,
        fresh: bool = False,
        explain: bool = True,
    ) -> None:
        """Show ``subject`` from the gallery or library, or start drawing it.

        Asking again shows the subject's next design. ``fresh`` always draws.
        Without ``explain``, the GM chose the picture. One that cannot be had, or that would
        need a drawing while the image server is busy, is then skipped silently.
        """
        self._rules_def = rules_def
        asked = _named_subject(state, " ".join(subject.split())[:MAX_SUBJECT_CHARS])
        money = money_subject(asked, rules_def)
        subject = money or asked
        key = subject_key(subject)
        if not key:
            return
        gallery = self._load_gallery(state)
        if fresh and self._library.is_full(key):
            self._show_full(state, subject)
            return
        looks = _money_designs(gallery, key) if money else _looks(gallery, key)
        if looks and looks[0] in gallery and not fresh:
            thumb, turn = self._next_design(gallery, key, looks)
            note = f" (design {turn + 1} of {len(looks)})" if turn else ""
            self._show(state, asked, thumb, note=note)
            return
        coming = self.pending and key in self._library_keys
        reason = self.unavailable_reason(state)
        if not reason and not explain and self._paused_until("busy_until"):
            reason = self._busy_text()
        loose = bool(reason)
        if not fresh and not coming and self._show_borrowed(state, asked, loose=loose):
            if explain and loose and reason != _OFFLINE_REASON and not self._borrowed[key][2]:
                hint = f"This is only the closest picture. /web {asked.split(':', 1)[0]} copies a "
                hint += "prompt to draw it on the web."
                _append_chat(state, "gm", f"{reason} {hint}", kind="system")
            return
        if self._library.is_full(key):
            self._show_full(state, subject)
            return
        if self.pending:
            if key in self._library_keys:
                self._subject = subject
                self._quiet = False
                text = "Your world's pictures are still being drawn. This one will appear soon."
            else:
                text = "One drawing at a time, please wait."
            _append_chat(state, "gm", text, kind="system")
            return
        if reason:
            if fresh or not self._show_borrowed(state, asked, loose=True):
                if explain:
                    _append_chat(state, "gm", reason, kind="system")
                    if reason != _OFFLINE_REASON:
                        self._offer_web_prompt(state, subject, asked=True)
            return

        self._start_for(state, rules_def, subject)
        name = subject.split(":", 1)[0]
        _append_chat(
            state, "gm", f"Drawing {name}... about 45 seconds. You can keep playing.", kind="system"
        )

    def _next_design(
        self, gallery: dict[str, Any], key: str, looks: Sequence[str]
    ) -> tuple[dict[str, Any], int]:
        """Return the next of a subject's designs and its position."""
        turn = self._times_shown.get(key, 0) % len(looks)
        self._times_shown[key] = turn + 1
        return gallery[looks[turn]], turn

    def _replace_or_show_grave(
        self,
        state: GameState,
        slain_name: str,
        thumb: dict[str, Any],
        slain_id: int | None = None,
    ) -> dict[str, Any]:
        """Update the slain monster's recent portrait in-place, or append a new grave entry."""
        slain_key = subject_key(slain_name)
        name = f"{GRAVE_MARKER}{slain_name}"
        for entry in reversed(state.gm_chat_history[-8:]):
            if not is_picture(entry) or subject_key(caption_name(entry)) != slain_key:
                continue
            if None not in (slain_id, entry.get("npc")) and entry["npc"] != slain_id:
                continue  # Another creature of the same name.
            entry["text"] = f"{ART_MARKER}{name}"
            entry["art"] = thumb
            entry["grave_turn"] = state.turn
            entry.pop("full", None)
            if slain_id is not None:
                entry["npc"] = slain_id
            return entry
        self._show(state, name, thumb, mark_unseen=False, npc=slain_id)
        return state.gm_chat_history[-1]

    def show_graves(
        self, state: GameState, rules_def: dict[str, Any], *, show: bool, always: bool
    ) -> None:
        """Turn the pictures of creatures killed since the last call into graves.

        With ``always``, the last one gets a grave without having had a picture. Older graves
        disappear.
        """
        expire_graves(state)
        kills = int(state.player().state.get("kills", 0) or 0)
        before, self._kills = self._kills, kills
        if before is None or kills <= before:
            return
        slain = latest_slain(state, kills - before) or [("your foe", None)]
        for i, (name, npc) in reversed(list(enumerate(slain))):
            recent = not i and any(
                is_picture(m) and subject_key(caption_name(m)) == subject_key(name)
                for m in state.gm_chat_history[-8:]
            )
            if show and ((always and not i) or recent or has_picture(state, npc)):
                self.illustrate_grave(state, rules_def, name, npc)
            self.dead_keys.add(subject_key(name))

    def illustrate_grave(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        slain_name: str,
        slain_id: int | None = None,
    ) -> bool:
        """Show a grave from the library. A sheet of 16 is drawn only while there are none."""
        self._rules_def = rules_def
        clean_name = slain_name.strip() or "Fallen Foe"
        env_key, env_desc, wall_rgb, floor_rgb, accent_rgb = grave_env_info(state, rules_def)
        rng = state.rng.stream("graves")
        thumb = self._next_grave(state, rng)
        if thumb is not None:
            self._replace_or_show_grave(state, clean_name, thumb, slain_id)
            return True

        proc_choices = [i for i in range(4) if i != self._last_grave_idx]
        variant = rng.choice(proc_choices)
        self._last_grave_idx = variant
        fallback = _procedural_grave_thumb(wall_rgb, floor_rgb, accent_rgb, variant)
        entry = self._replace_or_show_grave(state, clean_name, fallback, slain_id)
        if (
            not self.pending
            and not self._auto_blocked(state)
            and env_key not in self._grave_attempted
        ):
            self._grave_attempted.add(env_key)
            subjects = pick_grave_subjects(state, rules_def)
            cells = [Cell(f"grave:{env_key}:{i}", text) for i, text in enumerate(subjects)]
            self._subject = f"Grave of {clean_name}"
            self._library_keys = frozenset()
            self._silent_auto = True
            self._pending_grave_env = env_key
            self._pending_grave_entry = entry
            self._start(
                cells, state.world_name, {**state.world_concept, "premise": env_desc}, GRAVE_GRID
            )
        return True

    def illustrate_mentions(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        text: str,
        *,
        max_shown: int = 2,
        allow_draw: bool = True,
        exclude_keys: set[str] | None = None,
    ) -> list[str]:
        """Auto-show gallery pictures (or trigger one silent sheet draw) for mentions.

        Money is left out, because it turns up so often that it would flood the chat.
        """
        self._rules_def = rules_def
        matches = find_mentioned_subjects(text, state, rules_def)
        if not matches:
            return []
        excluded = set(exclude_keys or ())
        # An expired one comes back, and the old messages join it.
        recent_art_keys = {
            subject_key(caption_name(m)) for m in state.gm_chat_history if "art" in m
        }
        gallery = self._load_gallery(state)
        shown: list[str] = []
        started_draw = False
        for key, subject in matches:
            if key in excluded or key in recent_art_keys or just_taken(state, key):
                continue
            if has_picture(state, npc_named(state, key)):
                continue
            if money_subject(subject, rules_def):
                continue
            if key in gallery:
                if len(shown) < max_shown:
                    self._show(state, subject, gallery[key], mark_unseen=False)
                    shown.append(key)
                    recent_art_keys.add(key)
                continue
            if self.pending and key in self._library_keys:
                continue
            can_draw = self._can_draw(state, subject)
            waiting = self.pending and not state.offline_mode
            if len(shown) < max_shown and self._show_borrowed(
                state, subject, loose=not can_draw and not waiting, mark_unseen=False
            ):
                shown.append(key)
                recent_art_keys.add(key)
                continue
            if allow_draw and not started_draw and can_draw:
                self._auto_attempted.add(subject_key(subject))
                self._start_for(state, rules_def, subject, silent=True)
                started_draw = True
        return shown

    def illustrate_log(
        self, state: GameState, rules_def: dict[str, Any], comment: str = ""
    ) -> None:
        """Show a picture for the unread messages of the log and the GM's ``comment`` on them.

        What was just killed or picked up gets none.
        """
        fresh = list(state.unread_messages)
        text = "\n".join(p for p in (*fresh, comment) if p)
        if not text:
            return
        gone = {
            subject_key(m.about)
            for m in state.messages[-len(fresh) * 2 :]
            if m.npc is not None and state.entities.get(m.npc) is None
        }
        taken = "\n".join(m for m in fresh if m.startswith("You pick up "))
        gone |= {key for key, _ in find_mentioned_subjects(taken, state, rules_def)}
        self.illustrate_mentions(
            state, rules_def, text, max_shown=1, exclude_keys=self.dead_keys | gone
        )

    def start_library(
        self,
        rules_def: dict[str, Any],
        world_concept: dict[str, Any],
        pantheon: Sequence[dict[str, Any]] = (),
    ) -> bool:
        """Start drawing a new world's first pictures.

        Returns ``False`` if it cannot, or if the library already covers most of the world.
        """
        self._rules_def = rules_def
        self._library.enter("", _world_setting(world_concept, rules_def))
        if self.pending or self._blocked_reason() or self._paused_until("busy_until"):
            return False
        if self._library_covers(rules_def):
            self._notice = (
                "This world reuses pictures from earlier games. /draw new <subject> draws one."
            )
            return False
        subjects = [
            s for s in library_subjects(rules_def, pantheon) if not self._library.is_full(s)
        ]
        self._subject = ""
        cells = plan_sheet(
            subjects, rules_def, known=subjects, requested=False, count=self._library.count
        )
        self._library_keys = frozenset(c.key for c in cells)
        self._start(cells, str(world_concept.get("name", "")), world_concept)
        return True

    def _start_for(
        self, state: GameState, rules_def: dict[str, Any], subject: str, *, silent: bool = False
    ) -> list[str]:
        """Start a sheet with ``subject`` first. Returns the keys that get a main picture."""
        cells = self._plan(state, rules_def, subject)
        self._subject = subject
        self._library_keys = frozenset()
        self._silent_auto = silent
        self._asked_turn = state.turn
        self._pending_grave_env = ""
        self._pending_grave_entry = None
        self._start(cells, state.world_name, state.world_concept)
        return [c.key for c in cells if not c.look]

    def _plan(
        self, state: GameState, rules_def: dict[str, Any], subject: str, *, moving: bool = False
    ) -> list[Cell]:
        """Plan a sheet with ``subject`` first, or only with the world's content if it is empty."""
        drawn = set(self._load_gallery(state))
        count = self._library.count
        _, *others = pick_subjects(state, rules_def, subject, drawn, count)
        others = [s for s in others if not self._library.is_full(s)]
        known = pick_subjects(state, rules_def, subject, set(), count)[1:]
        return plan_sheet(
            [subject, *others] if subject else others,
            rules_def,
            known=known,
            requested=bool(subject),
            moving=moving,
            count=count,
        )

    def _web_sheets(self, state: GameState) -> WebSheets:
        path = self._gallery_path(state)
        return WebSheets(path.parent, path.stem)

    def _waiting_plan(self, state: GameState) -> dict[str, Any] | None:
        """Return the plan of the web prompt whose picture is still to come, if any."""
        if not self._waiting_read:
            self._waiting_read = True
            plan = self._web_sheets(state).plan(state.seed)
            # A second sheet of the hero would replace the first one unasked.
            done = plan is not None and plan["imported"] and plan.get("subject") == HERO_SHEET
            self._waiting = None if done else plan
        plan = self._waiting
        return plan if self.watching and plan is not None and not plan["imported"] else None

    def _offer_web_prompt(self, state: GameState, subject: str, *, asked: bool) -> None:
        """After a failed drawing, make a prompt for drawing the same thing on the web.

        One that the player did not ask for must not replace a prompt that may already be in
        use, because the picture made from that would then get the wrong names.
        """
        if self._rules_def is None or not pillow_available():
            return
        if asked or self._waiting_plan(state) is None:
            self.make_web_prompt(state, self._rules_def, subject, failed=True)

    def make_web_prompt(
        self, state: GameState, rules_def: dict[str, Any], subject: str, *, failed: bool = False
    ) -> None:
        """Copy a prompt for an image tool on the web, and wait for its picture.

        ``failed`` means that a drawing failed, and not that the player typed ``/web``.
        """
        self._rules_def = rules_def
        subject = _named_subject(state, " ".join(subject.split())[:MAX_SUBJECT_CHARS])
        hero = subject.lower() in _HERO_WORDS
        subject = HERO_SHEET if hero else money_subject(subject, rules_def) or subject
        name = subject.split(":", 1)[0]
        web = self._web_sheets(state)
        waiting = self._waiting_plan(state)
        # What the hero wears may have changed since, so their prompt is always made anew.
        if waiting is not None and waiting.get("subject") == subject and not hero:
            try:
                prompt = web.prompt_path.read_text(encoding="utf-8")
            except OSError:
                pass
            else:
                self._tell_web_prompt(state, name, prompt, failed=failed)
                return
        cells = []
        if hero:
            cells = [Cell(stance, stance) for stance in STANCES]
        elif not subject or not self._library.is_full(subject):
            cells = self._plan(state, rules_def, subject, moving=True)
        if not cells:
            if failed:
                return
            what = name or "Everything in this world"
            text = f"{what} already has {MAX_PER_NAME} pictures, and no more are kept."
            _append_chat(state, "gm", text, kind="system")
            return
        if hero:
            prompt = hero_prompt("illustration_web", state, rules_def)
        else:
            prompt = _sheet_prompt(
                "illustration_web", cells, state.world_name, state.world_concept, SHEET_GRID
            )
        plan = {"seed": state.seed, "subject": subject, "cells": [asdict(c) for c in cells]}
        if not web.save(prompt, plan):
            text = f"The prompt could not be saved in {web.prompt_path.parent}."
            _append_chat(state, "gm", text, kind="system")
            return
        self._waiting_read = False
        self._waiting_plan(state)
        old = ""
        if waiting is not None and waiting.get("subject") != subject:
            old = str(waiting.get("subject", "")).split(":", 1)[0] or "your world"
        self._tell_web_prompt(state, name, prompt, failed=failed, replaced=old)

    def _tell_web_prompt(
        self, state: GameState, name: str, prompt: str, *, failed: bool, replaced: str = ""
    ) -> None:
        what = name or "your world"
        copied = copy_text(prompt)
        where = "on your clipboard" if copied else f"in {self._web_sheets(state).prompt_path}"
        text = "You can draw this on the web instead. " if failed else ""
        text += (
            f"The prompt for {what} is {where}. Paste it into an image tool such as "
            "gemini.google.com and download the picture. The game watches "
            f"{downloads_dir()} for an hour and adds it by itself."
        )
        if replaced:
            text += f" This replaces the prompt for {replaced}, so don't download that one."
        _append_chat(state, "gm", text, kind="system")
        if failed:
            state.add_message(f"The picture was not drawn. A prompt for {what} is {where}.")

    def _check_downloads(self, state: GameState) -> None:
        """Start adding a new download, once its size has stopped changing."""
        now = time.monotonic()
        if now < self._next_scan:
            return
        self._next_scan = now + 1.0
        self._waiting_plan(state)
        plan = self._waiting
        if plan is None or not self.watching or not pillow_available():
            return
        try:
            found = {p: p.stat() for p in new_downloads(float(plan["created"]))}
        except OSError:
            return  # A file may vanish while it is being downloaded.
        sizes = {p: (s.st_size, s.st_mtime_ns) for p, s in found.items()}
        done = [
            p
            for p, size in sizes.items()
            if size[0] and self._sizes.get(p) == size and (p, size) not in self._tried
        ]
        self._sizes = sizes
        if done:
            # One at a time, as an import adds only one sheet. The others follow after it.
            self._tried.add((done[0], sizes[done[0]]))
            self._start_import(plan, done[:1], auto=True)

    def import_web_sheet(self, state: GameState, rules_def: dict[str, Any], file: str) -> None:
        """Start adding a picture made from the last web prompt. Without ``file``, find it."""
        self._rules_def = rules_def
        plan = self._web_sheets(state).plan(state.seed)
        files: list[Path] = []
        text = ""
        if not pillow_available():
            text = "Pictures need the Pillow package. Quit and run 'make setup' to add it."
        elif self.pending:
            text = "A drawing is still running. Try /import again when it is done."
        elif plan is None:
            text = "No prompt was made for this world yet. /web <subject> makes one."
        elif file:
            files = [typed_path(file)]
        else:
            try:
                files = new_downloads(float(plan["created"]))
            except OSError:
                text = f"{downloads_dir()} could not be read. Try /import <file>."
            else:
                if not files:
                    text = (
                        f"No picture was added to {downloads_dir()} since the last /web prompt. "
                        "Download it, or type /import <file>."
                    )
        if text or plan is None:
            _append_chat(state, "gm", text, kind="system")
            return
        self._start_import(plan, files)

    def _start_import(
        self, plan: dict[str, Any], files: list[Path], *, auto: bool = False
    ) -> None:
        cells = [Cell(**c) for c in plan["cells"]]
        self._web_plan = plan
        self._web_auto = auto
        self._texts = {c.key: c.text for c in cells if not c.look}
        self._library_keys = frozenset()
        self._started = time.monotonic()
        self._result = {}
        self._thread = threading.Thread(
            target=self._read_web_sheet,
            args=(files, cells, frozenset(plan["imported"]), plan.get("subject") == HERO_SHEET),
            name="udom-import",
            daemon=True,
        )
        self._thread.start()

    def _read_web_sheet(
        self, files: list[Path], cells: list[Cell], imported: frozenset[str], hero: bool
    ) -> None:
        """Cut up the first of ``files`` that is a new sheet."""
        error = ""
        subjects = sum(c.first is None for c in cells)
        for path in files:
            try:
                data = path.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                if digest in imported:
                    if not error:
                        error = f"{path.name} was already added."
                        self._result.update(copy=path, copy_digest=digest)
                    continue
                if not _is_square(data):
                    pictures = []
                elif hero:
                    pictures = slice_turns(data)
                else:
                    pictures = _cut(data, SHEET_GRID, cells, regroup=True)
            except OSError as exc:
                error = error or f"{path.name} could not be read ({exc.strerror or 'no image'})."
                continue
            except Exception:
                pictures = []
            usable = {
                i if c.first is None else c.first
                for i, (c, p) in enumerate(zip(cells, pictures, strict=False))
                if p is not None
            }
            # Another picture from the downloads must not end up under these names.
            if 2 * len(usable) < subjects:
                size = "8x8" if hero else f"{SHEET_GRID}x{SHEET_GRID}"
                error = error or f"{path.name} is not a clean {size} sheet, so nothing was added."
                continue
            thumbs, looks = _main_and_looks(cells, pictures)
            self._result.update(thumbs=thumbs, looks=looks, file=path, digest=digest)
            return
        self._result["error"] = error

    def _collect_web_sheet(
        self, state: GameState, plan: dict[str, Any], result: dict[str, Any]
    ) -> bool:
        if "digest" not in result:
            text = str(result.get("error") or "The picture could not be added.")
            if "copy" in result:
                known = result["copy_digest"] in plan.get("removed", ())
                if known and remove_download(result["copy"], result["copy_digest"]):
                    text += " This copy was deleted from your downloads."
                elif self._web_auto:
                    return False
            elif self._web_auto and not plan["imported"]:
                text += " Still waiting for the picture of your prompt."
            _append_chat(state, "gm", text, kind="system")
            return False
        if plan.get("subject") == HERO_SHEET:
            kept = self._keep_hero(state, result["thumbs"])
            removed = kept and remove_download(result["file"], result["digest"])
            self._mark_imported(state, plan, result, removed=removed)
            return False
        room: dict[str, int] = {}

        def _fits(key: str) -> bool:
            room[key] = room.get(key, MAX_PER_NAME - self._library.count(key)) - 1
            return room[key] >= 0

        thumbs = {k: t for k, t in result["thumbs"].items() if _fits(k)}
        looks = [(k, t) for k, t in result["looks"] if _fits(k)]
        gallery = self._load_gallery(state)
        self._add_pictures(state, gallery, thumbs, looks)
        saved = self._save_gallery(state, gallery)
        added = [*thumbs.values(), *(t for _, t in looks)]
        removed = bool(added and saved) and remove_download(result["file"], result["digest"])
        self._mark_imported(state, plan, result, removed=removed)
        self._told_missing.clear()
        if self.sync is not None and self.sync.share:
            self.sync.start()
        moving = sum(int(t.get("steps") or 1) > 1 for t in added)
        text = f"Added {len(added)} pictures from {result['file'].name}, {moving} of them moving."
        if removed:
            text += " The file was deleted from your downloads."
        _append_chat(state, "gm", text, kind="system")
        subject = str(plan.get("subject", ""))
        thumb = thumbs.get(subject_key(subject))
        if thumb is None:
            if self._web_auto:
                state.add_message(text)
            return False
        self._show(state, subject, thumb)
        self._times_shown[subject_key(subject)] = 1
        return True

    def _mark_imported(
        self, state: GameState, plan: dict[str, Any], result: dict[str, Any], *, removed: bool
    ) -> None:
        self._web_sheets(state).mark_imported(plan, result["digest"], removed=removed)
        self._waiting_read = False
        self._waiting_plan(state)

    def _heroes(self, state: GameState) -> HeroPictures:
        if self._hero is None:
            path = self._gallery_path(state)
            self._hero = HeroPictures(path.parent, path.stem, state.seed)
        return self._hero

    def hero_picture(
        self, state: GameState, rules_def: dict[str, Any], *, draw: bool = True
    ) -> tuple[dict[str, Any] | None, str]:
        """Return the turning hero as they are dressed now, and a note to show below.

        If there is none and ``draw`` is set, it is drawn in the background, once per session.
        Until then a portrait of the hero stands in, if there is one.
        """
        heroes = self._heroes(state)
        if not heroes and draw and not self._hero_attempted and not self._auto_blocked(state):
            self._draw_hero(state, rules_def)
        note = ""
        if self._drawing_hero:
            note = "Drawing you from all sides..."
        elif not heroes:
            waiting = self._waiting_plan(state)
            if waiting is not None and waiting.get("subject") == HERO_SHEET:
                note = "Waiting for your download..."
            elif pillow_available():
                note = "[p] get your turning picture"
        if heroes:
            return heroes.show(state, rules_def), note
        kinds = (state.player_race, state.player_class)
        portrait = self.portrait(
            state, rules_def, hero_subject(state), *kinds, own=True, draw=False
        )
        return portrait, note

    def renew_hero(self, state: GameState, rules_def: dict[str, Any]) -> str:
        """Draw the turning hero, or copy a prompt for the web. Returns what happened."""
        if self._drawing_hero:
            return "Your picture is being drawn, please wait."
        if self.pending:
            return "One drawing at a time, please wait."
        if not self.unavailable_reason(state):
            self._draw_hero(state, rules_def)
            return "Drawing you from all sides, about 45 seconds. You can keep playing."
        if not pillow_available():
            return self._blocked_reason()
        self.make_web_prompt(state, rules_def, HERO_SHEET)
        return "Copied a prompt to draw it on the web. The GM chat tells how it works."

    def _draw_hero(self, state: GameState, rules_def: dict[str, Any]) -> None:
        if self.pending:
            return
        self._rules_def = rules_def
        self._hero_attempted = self._drawing_hero = True
        self._library_keys = frozenset()
        self._started = time.monotonic()
        self._result = {}
        prompt = hero_prompt("illustration", state, rules_def)
        self._thread = threading.Thread(
            target=self._work, args=(prompt, [], 0), name="udom-illustrator", daemon=True
        )
        self._thread.start()

    def _collect_hero(self, state: GameState, result: dict[str, Any]) -> None:
        pause = self._settle(state, result)
        if result.get("thumbs"):
            self._keep_hero(state, result["thumbs"])
            return
        error = str(result.get("error") or "the picture came out unusable")[:160]
        text = pause or f"Your turning picture could not be drawn ({error})."
        _append_chat(state, "gm", f"{text} {self._hero_offer()}", kind="system")
        self._heroes(state).mark_announced()

    def _keep_hero(self, state: GameState, thumbs: dict[str, Any]) -> bool:
        """Take the turning pictures of the hero. Returns whether they could be saved."""
        saved = self._heroes(state).replace(thumbs)
        text = "Your turning picture is ready. Press @ to see it."
        _append_chat(state, "gm", text, kind="system")
        state.add_message(text)
        return saved

    @staticmethod
    def _hero_offer() -> str:
        return "/web hero copies a prompt to draw it on the web, for the character screen (@)."

    def _announce_hero(self, state: GameState) -> None:
        """Tell once per game that the web can draw the hero while the game itself cannot."""
        if self.stopped():
            return
        reason = self.unavailable_reason(state)
        if not reason or reason == _OFFLINE_REASON or not pillow_available():
            return
        heroes = self._heroes(state)
        if heroes or heroes.announced:
            return
        text = f"A new web prompt is available: your hero, turning around. {self._hero_offer()}"
        _append_chat(state, "gm", text, kind="system")
        heroes.mark_announced()

    def _missing(self, state: GameState) -> set[str]:
        """Return what has no picture of its own, whether or not it borrows a similar one."""
        books = {subject_key(b.name) for b in _known_books(state)}
        have = self._load_gallery(state).keys() | self._library.names()
        return (books | catalog(self._rules_def or {}).keys()) - have

    def _ask_for_missing(self, state: GameState) -> None:
        """Let the GM ask for pictures from the web while the game itself cannot draw them.

        It asks at the start, for things that are new, and after a sheet that left some out.
        """
        now = time.monotonic()
        if self._rules_def is None or self._gallery is None or now < self._next_missing_check:
            return
        self._next_missing_check = now + _MISSING_CHECK_S
        if self.stopped():
            return
        reason = self.unavailable_reason(state)
        if not reason or reason == _OFFLINE_REASON or not pillow_available():
            return
        missing = self._missing(state)
        if missing <= self._told_missing or self._waiting_plan(state) is not None:
            return
        self._told_missing |= missing
        until = self._paused_until()
        why = "drawing is off with the current AI models"
        if until:
            why = f"Google's picture quota is used up until {_clock(until)}"
        elif not role_is_off(self._provider, "illustration"):
            why = "the illustration budget for this run is used up"
        things = "1 thing" if len(missing) == 1 else f"{len(missing)} things"
        have = "has" if len(missing) == 1 else "have"
        text = (
            f"Hey, I need new pictures! {things} in this world {have} no picture of their own, "
            f"and I can't draw now: {why}. Let's make them on the web. Type /web, paste the "
            "prompt into gemini.google.com and download the picture. I'll add it by myself."
        )
        _append_chat(state, "gm", text, aloud=False)
        state.add_message(f"The GM needs pictures of {things}. Type /web in the GM chat.")

    def _start(
        self, cells: list[Cell], world_name: str, concept: dict[str, Any], grid: int = SHEET_GRID
    ) -> None:
        self._texts = {c.key: c.text for c in cells if not c.look}
        prompt = _sheet_prompt("illustration", cells, world_name, concept, grid)
        self._started = time.monotonic()
        self._quiet = False
        self._result = {}
        self._thread = threading.Thread(
            target=self._work,
            args=(prompt, cells, grid),
            name="udom-illustrator",
            daemon=True,
        )
        self._thread.start()

    def _work(self, prompt: str, cells: list[Cell], grid: int) -> None:
        try:
            image = self._generate(prompt, cancel_event=self._cancel)
            self._result["usage"] = image.usage
            self._result["quota_reset_s"] = image.quota_reset_s
            self._result["busy"] = image.busy
            if image.data is None:
                self._result["error"] = image.error or "no image"
                return
            if not cells:
                pictures = zip(STANCES, slice_turns(image.data), strict=True)
                usable = {stance: p for stance, p in pictures if p is not None}
                self._result["thumbs"] = usable if len(usable) >= MIN_STANCES else {}
                return
            thumbs, looks = _main_and_looks(cells, _cut(image.data, grid, cells))
            self._result.update(thumbs=thumbs, looks=looks)
        except Exception as exc:
            self._result["error"] = str(exc) or type(exc).__name__

    def collect(self, state: GameState, rules_def: dict[str, Any] | None = None) -> bool:
        """Store a finished sheet. Returns ``True`` if it put a requested picture in the chat."""
        self._rules_def = rules_def or self._rules_def
        if self.sync is not None and self.sync.take_changed() and self.sync.library is not None:
            self.sync.library.keep_newer(self._library)
            self._library = self.sync.library
        if self._notice:
            _append_chat(state, "gm", self._notice, kind="system")
            self._notice = ""
        if self._thread is None:
            self._announce_hero(state)
            self._ask_for_missing(state)
            self._check_downloads(state)
            return False
        if self._thread.is_alive():
            return False
        self._thread = None
        result, self._result = self._result, {}
        if self._web_plan is not None:
            plan, self._web_plan = self._web_plan, None
            return self._collect_web_sheet(state, plan, result)
        if self._drawing_hero:
            self._drawing_hero = False
            self._collect_hero(state, result)
            return False
        shown = self._collect_drawing(state, result)
        if self._web_offer is not None:
            (subject, asked), self._web_offer = self._web_offer, None
            self._offer_web_prompt(state, subject, asked=asked)
        return shown

    def _settle(self, state: GameState, result: dict[str, Any]) -> str:
        """Count a drawing's cost. If the image server refused it, pause and return why."""
        if self._budget is not None:
            self._budget.record("illustration", result.get("usage"))
            state.budget = self._budget.to_dict()
        if result.get("busy"):
            self._pause(_BUSY_PAUSE_S, "busy_until")
            return self._busy_text()
        if result.get("quota_reset_s") is not None:
            self._pause(float(result["quota_reset_s"]))
            return self._blocked_reason()
        return ""

    def _collect_drawing(self, state: GameState, result: dict[str, Any]) -> bool:
        quiet = self._quiet
        subject = "" if self._pending_grave_env else self._subject
        asked = bool(subject) and not quiet and not self._silent_auto
        if not (result.get("thumbs") or result.get("looks")):
            self._web_offer = subject, asked
        text = self._settle(state, result)
        if text:
            # These were never drawn, so they may be tried again after the pause.
            waiting = "" if self._pending_grave_env else self._subject
            silent = self._silent_auto
            self._auto_attempted.discard(subject_key(self._subject))
            self._grave_attempted.discard(self._pending_grave_env)
            self._library_keys = frozenset()
            self._pending_grave_env = ""
            self._pending_grave_entry = None
            self._silent_auto = False
            _append_chat(state, "gm", text, kind="system")
            if silent and just_taken(state, subject_key(waiting), self._asked_turn):
                return False
            return bool(waiting) and not quiet and self._show_borrowed(
                state, waiting, loose=True, mark_unseen=not silent
            )
        thumbs = result.get("thumbs", {})
        looks = result.get("looks", [])
        gallery = self._load_gallery(state)
        if thumbs or looks:
            self._add_pictures(state, gallery, thumbs, looks)
            self._save_gallery(state, gallery)
            if self.sync is not None and self.sync.share:
                self.sync.start()
        self._library_keys = frozenset()
        if quiet:
            return False
        if self._pending_grave_env:
            grave_entry = self._pending_grave_entry
            self._pending_grave_env = ""
            self._pending_grave_entry = None
            self._silent_auto = False
            if thumbs and grave_entry is not None:
                text = f"Drew {len(thumbs)} grave pictures for the library. Later graves use them."
                if "art" in grave_entry:
                    grave = self._next_grave(state, state.rng.stream("graves"))
                    grave_entry["art"] = grave or next(iter(thumbs.values()))
                    text = (
                        f"Drew {len(thumbs)} grave pictures for the library. "
                        f"{self._subject} above now shows one, and later graves use the others."
                    )
                _append_chat(state, "gm", text, kind="system")
            return False
        if not self._subject:
            if thumbs:
                count = len(thumbs) + len(looks)
                text = f"The GM's picture library is ready: {count} pictures of this world."
            else:
                text = "The picture library could not be drawn. The GM can still draw on request."
            _append_chat(state, "gm", text, kind="system")
            state.add_message(text)
            return False
        thumb = thumbs.get(subject_key(self._subject))
        silent_auto = self._silent_auto
        self._silent_auto = False
        taken = silent_auto and just_taken(state, subject_key(self._subject), self._asked_turn)
        if thumb is None:
            if taken:
                return False
            if not silent_auto:
                error = str(result.get("error") or "the picture came out unusable")[:160]
                _append_chat(
                    state, "gm", f"The drawing failed ({error}). Try /draw again.", kind="system"
                )
                self._web_offer = subject, asked
            return self._show_borrowed(
                state, self._subject, loose=True, mark_unseen=not silent_auto
            )
        if silent_auto:
            name, count = self._subject.split(":", 1)[0], len(thumbs) + len(looks)
            text = f"{name} had no picture yet, so a sheet was drawn: {count} new pictures."
            _append_chat(state, "gm", text, kind="system")
        if taken:
            return False
        self._show(state, self._subject, thumb, mark_unseen=not silent_auto)
        self._times_shown[subject_key(self._subject)] = 1
        return True

    def cancel(self) -> None:
        """Stop the running ``agy`` process, if any."""
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _show(
        self,
        state: GameState,
        subject: str,
        thumb: dict[str, Any],
        *,
        mark_unseen: bool = True,
        source: str = "",
        note: str = "",
        npc: int | None = None,
    ) -> None:
        name = subject.split(":", 1)[0].strip()
        stats = item_stats_by_name(state, self._rules_def).get(name.lower(), "")
        caption = _caption(name, source, stats)
        asked = mark_unseen
        history = state.gm_chat_history
        if asked and history and is_picture(history[-1]) and not history[-1].get("full"):
            if subject_key(caption_name(history[-1])) == subject_key(name):
                history.pop()  # The small one that came by itself, as in look mode.
        _append_chat(state, "gm", caption + note, kind="art", art=thumb, npc=npc)
        if asked:
            state.gm_chat_history[-1]["full"] = True
            self.unseen = True

    def _gallery_path(self, state: GameState) -> Path:
        folder = self._gallery_dir or data_dir() / "gallery"
        return folder / f"{re.sub(r'[^0-9A-Za-z_-]', '_', state.run_id)}.json"

    def show_look_picture(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        subject: str,
        *,
        item: Entity | None = None,
        allow_draw: bool = False,
    ) -> bool:
        """Show a picture for the object under the Look cursor in GM chat, deduping repeats."""
        clean = " ".join(subject.split())[:MAX_SUBJECT_CHARS]
        key = subject_key(clean)
        if not key:
            return False
        if state.gm_chat_history:
            last = state.gm_chat_history[-1]
            if is_picture(last) and subject_key(caption_name(last)) == key:
                return True
        if item is not None:
            thumb, note = self.picture_for(state, rules_def, item, draw=allow_draw)
            if thumb is None:
                return False
            self._show(state, item.name, thumb, mark_unseen=False, source=_note_source(note))
            return True
        self._rules_def = rules_def
        gallery = self._load_gallery(state)
        if key in gallery:
            self._show(state, clean, gallery[key], mark_unseen=False)
            return True
        found = self._find_borrowed(state, clean, loose=False)
        if found is not None:
            self._show(state, clean, found[0], mark_unseen=False, source=found[1])
            return True
        if allow_draw and self._can_draw(state, clean):
            self._auto_attempted.add(key)
            self._start_for(state, rules_def, clean, silent=True)
        loose = self._find_borrowed(state, clean, loose=True)
        if loose is not None:
            self._show(state, clean, loose[0], mark_unseen=False, source=loose[1])
            return True
        return False

    def glance(
        self, state: GameState, rules_def: dict[str, Any], subject: str, item: Entity | None
    ) -> dict[str, Any] | None:
        """Return the picture entry of ``subject`` without adding it to the chat or drawing."""
        source = ""
        if item is not None:
            thumb, note = self.picture_for(state, rules_def, item, draw=False)
            name, source = item.name, _note_source(note)
        else:
            self._rules_def = rules_def
            clean = " ".join(subject.split())[:MAX_SUBJECT_CHARS]
            name = clean.split(":", 1)[0].strip()
            thumb = self._load_gallery(state).get(subject_key(clean))
            if thumb is None:
                found = self._find_borrowed(state, clean, loose=False)
                found = found or self._find_borrowed(state, clean, loose=True)
                if found is not None:
                    thumb, source = found
        if thumb is None:
            return None
        return {
            "role": "gm",
            "kind": "art",
            "text": _caption(name, source),
            "art": thumb,
        }

    def peek_picture(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        subjects: Sequence[str],
    ) -> tuple[dict[str, Any], str] | None:
        """Return ``(thumb, label)`` from the gallery or shared library without drawing."""
        self._rules_def = rules_def
        gallery = self._load_gallery(state)
        for candidate in subjects:
            clean = str(candidate).strip()
            key = subject_key(clean)
            if not key:
                continue
            looks = _looks(gallery, key)
            if looks and looks[0] in gallery:
                return gallery[looks[0]], clean.split(":", 1)[0].strip()
            found = self._find_borrowed(state, clean, loose=False)
            if found is not None:
                return found
        return None

    def portrait(
        self,
        state: GameState,
        rules_def: dict[str, Any],
        subject: str,
        *stand_ins: str,
        own: bool = False,
        draw: bool = True,
    ) -> dict[str, Any] | None:
        """Return the picture of somebody in a conversation, without using the chat.

        If nothing fits and ``draw`` is set, it is drawn in the background, once per game. Until
        then it is the ``likeness``. With ``own``, a picture of somebody similar is no reason not
        to draw, and one of the ``stand_ins`` comes before the closest person.
        """
        key = subject_key(subject)
        if not own or key in self._load_gallery(state) or self._library.count(key):
            found = self.peek_picture(state, rules_def, [subject])
            if found is not None:
                return found[0]
        if draw and self._can_draw(state, subject):
            self._auto_attempted.add(key)
            self._library_keys = frozenset(self._start_for(state, rules_def, subject, silent=True))
            self._quiet = True
        found = self.peek_picture(state, rules_def, stand_ins) if own else None
        found = found or self.likeness(state, rules_def, subject, *stand_ins)
        return found[0] if found is not None else None

    def likeness(
        self, state: GameState, rules_def: dict[str, Any], subject: str, *stand_ins: str
    ) -> tuple[dict[str, Any], str] | None:
        """Return ``(thumb, label)`` of somebody: the same picture that the chat shows.

        One of the ``stand_ins`` is used only if there is no picture of a similar person.
        """
        return (
            self.peek_picture(state, rules_def, [subject])
            or self._find_borrowed(state, subject, loose=True)
            or self.peek_picture(state, rules_def, stand_ins)
        )

    def _show_borrowed(
        self,
        state: GameState,
        subject: str,
        *,
        loose: bool = False,
        mark_unseen: bool = True,
    ) -> bool:
        """Show a fitting picture from an earlier world. ``loose`` accepts another color."""
        found = self._find_borrowed(state, subject, loose=loose)
        if found is None:
            return False
        self._show(state, subject, found[0], mark_unseen=mark_unseen, source=found[1])
        return True

    def _describe(self, state: GameState) -> dict[str, dict[str, Any]]:
        """Describe everything that gets a picture, also the books made during the game."""
        known = describe_world(self._rules_def or {}, state.pantheon)
        return {**{subject_key(b.name): describe_item(b) for b in _known_books(state)}, **known}

    def _find_borrowed(
        self, state: GameState, subject: str, *, loose: bool = False
    ) -> tuple[dict[str, Any], str] | None:
        """Return a fitting picture from an earlier world and its name there."""
        key = subject_key(subject)
        gallery = self._load_gallery(state)
        known = self._borrowed.get(key)
        # A poor match is looked up again, because the library may have a better one by now.
        about = self._describe(state)
        want = about.get(key) or about.get(_creature_kind(state, self._rules_def or {}, key))
        if want is None and _is_person(state, key):
            want = describe_person(subject)
        if known is not None and known[2] and not loose:
            thumb = self._library.thumb(known[0])
            if thumb is not None and self._library.fits(known[0], subject, want):
                self.checks.add(known[0], subject, str((want or {}).get("desc", "")))
                return _bent(thumb, subject, str(known[1]), want), str(known[1])
        search: dict[str, Any] = {
            "used": {
                ref
                for k, b in self._borrowed.items()
                if k != key
                for ref in self._library.looks(b[0])
            },
            "salt": state.run_id,
        }
        found = self._library.find(subject, want, skip=set(self._ids.values()), **search)
        good = found is not None
        if loose:
            # The closest picture may be another one: a grey rat is nearer to a brown rat than
            # a brown goat is, but only the goat has the type and color that spare a drawing.
            best = self._library.find(subject, want, loose=True, **search)
            good = good and best == found
            found = best
        thumb = self._library.thumb(found.id) if found is not None else None
        if found is None or thumb is None:
            return None
        self.checks.add(found.id, subject, str((want or {}).get("desc", "")))
        source = found.name if found.name != found.key else found.name.title()
        entry = [found.id, source, good]
        if known != entry:
            self._borrowed[key] = entry
            self._save_gallery(state, gallery)
        return _bent(thumb, subject, source, want), source

    def picture_for(
        self, state: GameState, rules_def: dict[str, Any], item: Entity, *, draw: bool = True
    ) -> tuple[dict[str, Any] | None, str]:
        """Return an item's picture and a short note about it, without using the chat.

        Two items of one kind may show different designs, but each item keeps its own.
        If nothing fits and ``draw`` is set, a sheet is drawn in the background, once per item.
        Call ``collect`` to receive it.
        """
        self._rules_def = rules_def
        if is_unknown(item):
            return None, "Not recognized yet"
        gallery = self._load_gallery(state)
        templates = rules_def.get("item_templates", ())
        tpl = next((t for t in templates if t["id"] == item.template_id), None)
        plain = BOOK_LOOK if "book" in item.tags else "item"
        kind = _template_subject(tpl) if tpl is not None else f"{item.name}: {plain}"
        key, kind_key = subject_key(item.name), subject_key(kind)
        own = key != kind_key
        if key in gallery:
            return gallery[key] if own else self._item_look(gallery, key, item), ""
        subject = kind
        if own:
            what = str(tpl["name"]).lower() if tpl is not None else "item"
            subject = f"{item.name}: legendary glowing {what}"
        coming = self.pending and key in self._library_keys
        can_draw = draw and self._can_draw(state, key)
        if own and not coming and self._library.count(key):
            named = self._find_borrowed(state, subject)
            if named is not None:
                return named[0], f"Picture: {named[1]} (library)"
        # A one-of-a-kind item deserves its own picture before it borrows its kind's.
        found = None if own and (can_draw or coming) else self._find_borrowed(state, kind)
        if found is None and can_draw:
            self._auto_attempted.add(key)
            drawn = self._start_for(state, rules_def, subject, silent=True)
            self._library_keys = frozenset(drawn)
            self._quiet = coming = True
        note = "Drawing its picture..." if coming else ""
        if kind_key in gallery:
            return self._item_look(gallery, kind_key, item), note
        if found is None:
            found = self._find_borrowed(state, kind, loose=True)
            want = self._describe(state).get(kind_key) or describe_item(item)
            if found is not None and not self._library.alike(self._borrowed[kind_key][0], want):
                found = None  # A bow on the page of a sling is worse than no picture.
        if found is None:
            return None, note or "No fitting picture yet"
        return found[0], note or f"Picture: {found[1]} (library)"

    @staticmethod
    def _item_look(gallery: dict[str, Any], key: str, item: Entity) -> Any:
        looks = _looks(gallery, key)
        return gallery[max(looks, key=lambda k: zlib.crc32(f"{item.id}|{k}".encode()))]

    def _library_covers(self, rules_def: dict[str, Any]) -> bool:
        wanted = catalog(rules_def)
        used: set[str] = set()
        covered = 0
        for key, want in wanted.items():
            found = self._library.find(key, want, used=used)
            if found is not None:
                covered += 1
                used |= self._library.looks(found.id)
        return bool(wanted) and covered >= _ENOUGH_IN_LIBRARY * len(wanted)

    def _next_grave(self, state: GameState, rng: random.Random) -> dict[str, Any] | None:
        """Pick a grave of any place and game. None repeats until all of them were shown."""
        gallery = self._load_gallery(state)
        own = {self._ids.get(k, k): t for k, t in gallery.items() if k.startswith("grave:")}
        refs = sorted({*own, *self._library.graves()})
        fresh = [ref for ref in refs if ref not in self._shown_graves]
        if not fresh:
            # The latest one still waits, so that it isn't shown twice in a row.
            self._shown_graves = self._shown_graves[-1:]
            fresh = [ref for ref in refs if ref not in self._shown_graves] or refs
        rng.shuffle(fresh)
        for ref in fresh:
            thumb = own.get(ref) or self._library.thumb(ref)
            if thumb is not None:
                self._shown_graves.append(ref)
                return thumb
        return None

    def _add_pictures(
        self,
        state: GameState,
        gallery: dict[str, Any],
        thumbs: dict[str, Any],
        looks: list[tuple[str, Any]],
    ) -> None:
        """Add new pictures. Replaced ones and other designs are kept under a numbered key."""
        known = self._describe(state)

        def _add(key: str, thumb: Any) -> None:
            base = key.split("~", 1)[0]
            name, _, desc = self._texts.get(base, base).partition(":")
            about = known.get(base) or {"name": name.strip(), "desc": desc.strip()}
            if base.startswith("grave:"):
                about = {"name": _grave_name(int(base.rsplit(":", 1)[1])), "desc": desc.strip()}
            gallery[key] = thumb
            saved = self._library.add(thumb, {**about, "key": base, "world": state.run_id})
            if saved:
                self._ids[key] = saved

        for key, thumb in thumbs.items():
            if key in gallery:
                moved = f"{key}~{len(_looks(gallery, key))}"
                gallery[moved] = gallery[key]
                if key in self._ids:
                    self._ids[moved] = self._ids.pop(key)
            _add(key, thumb)
            self._borrowed.pop(key, None)
            self._times_shown.pop(key, None)
        for key, thumb in looks:
            if key in gallery:
                key = f"{key}~{len(_looks(gallery, key))}"
            _add(key, thumb)

    def preload(self, state: GameState) -> None:
        """Read this world's pictures in the background, before the first one is needed."""
        threading.Thread(
            target=self._load_gallery, args=(state,), name="udom-gallery", daemon=True
        ).start()

    def _load_gallery(self, state: GameState) -> dict[str, Any]:
        with self._gallery_lock:
            if not self._setting_known:
                setting = _world_setting(state.world_concept, self._rules_def)
                self._library.enter(state.run_id, setting)
                self._setting_known = bool(setting) or self._rules_def is not None
            if self._gallery is None:
                self._library.pictures()  # Also turns galleries of older versions into files.
                path = self._gallery_path(state)
                raw = read_json(path)
                pictures = raw.get("pictures") if raw.get("seed") == state.seed else None
                self._file_in_use = path.exists() and not isinstance(pictures, dict)
                self._gallery = {}
                for key, stored in (pictures if isinstance(pictures, dict) else {}).items():
                    # A picture that could not be saved as a file is in here itself.
                    thumb = self._library.thumb(stored) if isinstance(stored, str) else stored
                    if isinstance(stored, str):
                        self._ids[key] = stored
                    if thumb is not None:
                        self._gallery[key] = thumb
                borrowed = raw.get("borrowed")
                if not self._file_in_use and isinstance(borrowed, dict):
                    self._borrowed = {
                        k: v
                        for k, v in borrowed.items()
                        if isinstance(v, list) and len(v) == 3 and self._library.suits(v[0])
                    }
            return self._gallery

    def _save_gallery(self, state: GameState, gallery: dict[str, Any]) -> bool:
        path = self._gallery_path(state)
        if self._file_in_use:
            # Another world's pictures, or a file we could not read. Never overwrite those.
            n = next(n for n in range(1, 10_000) if not path.with_stem(f"{path.stem}_{n}").exists())
            try:
                path.rename(path.with_stem(f"{path.stem}_{n}"))
            except OSError:
                return False
            self._file_in_use = False
        return write_json(
            path,
            {
                "seed": state.seed,
                "pictures": {**gallery, **self._ids},
                "borrowed": self._borrowed,
            },
        )
