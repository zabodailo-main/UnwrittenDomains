"""Saved Universes: persist and reuse generated rules, creatures, maps, lore, and pictures."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.ai.language import latin
from udom.config import GENERATION_OFF, data_dir, generates
from udom.config import universes_dir as default_universes_dir
from udom.engine.entities import Entity
from udom.engine.level import Level, Overworld
from udom.engine.luck import TRICKS_KEY
from udom.gm.picture_library import PictureLibrary, read_json, subject_key, write_json
from udom.rules.client import RulesInterface, load_rules
from udom.rules.content import CONTENT_NAME, write_content
from udom.rules.manifest import MANIFEST_NAME, build_manifest, write_manifest
from udom.sound.library import MADE_KEY, VOICES_KEY, pieces_of
from udom.ui.world_theme import register_world_themes

if TYPE_CHECKING:
    from udom.engine.game import GameState


def slugify_universe_id(name: str) -> str:
    """Convert a universe display name into a filesystem-safe identifier."""
    slug = re.sub(r"[^a-z0-9]+", "_", latin(name)).strip("_")[:48].strip("_")
    return slug or "universe"


def _safe_run_id(run_id: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "_", run_id)


def _universe_base(universes_dir: Path | None) -> Path:
    return default_universes_dir() if universes_dir is None else Path(universes_dir)


def _gallery_base(gallery_dir: Path | None) -> Path:
    return (data_dir() / "gallery") if gallery_dir is None else Path(gallery_dir)


def _collect_universe_entities(state: GameState) -> list[dict[str, Any]]:
    """Collect all non-player entities on saved levels plus their inventories/equipment."""
    player = state.entities.get(state.player_id)
    player_items: set[int] = set()
    if player is not None:
        player_items.update(player.inventory)
        player_items.update(player.equipment.values())

    keep: dict[int, Entity] = {}
    queue: list[Entity] = []
    for ent in state.entities.all():
        if ent.id == state.player_id or ent.id in player_items:
            continue
        if ent.pos is not None and ent.pos[0] in state.levels:
            keep[ent.id] = ent
            queue.append(ent)

    while queue:
        cur = queue.pop()
        for ref_id in (*cur.inventory, *cur.equipment.values()):
            if ref_id == state.player_id or ref_id in player_items or ref_id in keep:
                continue
            item = state.entities.get(ref_id)
            if item is not None:
                keep[item.id] = item
                queue.append(item)

    out: list[dict[str, Any]] = []
    for eid in sorted(keep):
        data = keep[eid].to_dict()
        stats = data.get("stats")
        if isinstance(stats, dict) and "hp_max" in stats:
            stats["hp"] = float(stats["hp_max"])
        out.append(data)
    return out


def _snapshot_maps(state: GameState) -> dict[str, Any]:
    """Export the maps, without what the player remembers of them, and who and what is there."""
    levels: dict[str, Any] = {}
    for lid, lvl in sorted(state.levels.items()):
        levels[lid] = {**lvl.to_dict(), "memory": ""}
    return {
        "overworld": state.overworld.to_dict() if state.overworld is not None else None,
        "next_dungeon_id": state.next_dungeon_id,
        "next_town_id": state.next_town_id,
        "levels": levels,
        "entities": _collect_universe_entities(state),
    }


def _snapshot_gallery(
    state: GameState,
    gallery_dir: Path | None,
) -> dict[str, Any]:
    """Export the run's pictures with embedded thumbnails so the universe is self-contained."""
    gbase = _gallery_base(gallery_dir)
    run_gal_path = gbase / f"{_safe_run_id(state.run_id)}.json"
    raw = read_json(run_gal_path)
    pictures: dict[str, Any] = {}
    borrowed: dict[str, Any] = {}
    if isinstance(raw, dict) and raw.get("seed") == state.seed:
        if isinstance(raw.get("pictures"), dict):
            pictures = dict(raw["pictures"])
        if isinstance(raw.get("borrowed"), dict):
            borrowed = {
                k: list(v)
                for k, v in raw["borrowed"].items()
                if isinstance(v, list) and len(v) == 3
            }

    lib = PictureLibrary(gbase)
    thumbs: dict[str, Any] = {}
    for val in pictures.values():
        if isinstance(val, str) and val not in thumbs:
            thumb = lib.thumb(val)
            if thumb is not None:
                thumbs[val] = thumb
    for entry in borrowed.values():
        pic_id = entry[0]
        if isinstance(pic_id, str) and pic_id not in thumbs:
            thumb = lib.thumb(pic_id)
            if thumb is not None:
                thumbs[pic_id] = thumb

    # Also capture any art entries sitting in GM chat history not already in pictures.
    for msg in state.gm_chat_history:
        art = msg.get("art")
        if not isinstance(art, dict):
            continue
        label = (
            str(msg.get("text", ""))
            .removeprefix("Illustration: ")
            .split(" (", 1)[0]
            .strip()
        )
        key = subject_key(label)
        if key and key not in pictures:
            pictures[key] = art

    return {
        "seed": state.seed,
        "pictures": pictures,
        "borrowed": borrowed,
        "thumbs": thumbs,
    }


def _free_universe_id(base: Path, uid: str, state: GameState) -> str:
    """Return ``uid``, or a variant of it if another run's universe already has that name."""
    candidate, n = uid, 1
    while (base / candidate).exists():
        meta = read_json(base / candidate / "universe.json")
        if isinstance(meta, dict) and meta.get("source_run_id") == state.run_id:
            break
        candidate = f"{uid}_{state.seed}" + (f"_{n}" if n > 1 else "")
        n += 1
    return candidate


def refresh_world_themes(universes_dir: Path | None = None) -> None:
    """Offer the visual theme of every saved universe."""
    register_world_themes(list_universes(universes_dir))


def autosave_universe(
    state: GameState,
    rules_def: dict[str, Any],
    visual_theme: dict[str, Any] | None,
    *,
    universes_dir: Path | None = None,
    gallery_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Save a universe that was just generated. A full disk must not stop the game."""
    try:
        meta = save_universe(
            state,
            rules_def,
            universes_dir=universes_dir,
            gallery_dir=gallery_dir,
            autosave=True,
            visual_theme=visual_theme,
        )
    except OSError:
        return None
    refresh_world_themes(universes_dir)
    return meta


def count_objects(state: GameState, rules: RulesInterface) -> int:
    """Count what a world is made of: kinds of things, laws, tricks, sounds, voices and tunes."""
    rdef = rules.define()
    concept = state.world_concept if isinstance(state.world_concept, dict) else {}
    sounds = concept.get(MADE_KEY)
    places = sounds.values() if isinstance(sounds, dict) else ()
    parts = (
        rdef.get("monster_templates"),
        rdef.get("item_templates"),
        getattr(rules, "laws", None),
        concept.get(TRICKS_KEY),
        concept.get(VOICES_KEY),
        pieces_of(state),
        *places,
    )
    return sum(len(part) for part in parts if isinstance(part, (dict, list, tuple)))


def why_nothing_new(state: GameState, rules: RulesInterface, settings: dict[str, Any]) -> str:
    """Return why the running game makes nothing new for its world, or "" if it may."""
    if not generates(settings):
        return GENERATION_OFF
    limit = int(settings.get("content_limit", 0))
    if limit and not state.past_limit and (count := count_objects(state, rules)) >= limit:
        return f"This world is full ({count} things). Settings (=) lets this game go on with e."
    return ""


def save_universe(
    state: GameState,
    rules_def: dict[str, Any],
    *,
    name: str | None = None,
    universes_dir: Path | None = None,
    gallery_dir: Path | None = None,
    autosave: bool = False,
    visual_theme: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Save the active world setup as a reusable self-contained universe.

    An ``autosave`` never replaces a universe of another run, and stays on this machine until
    the player saves the universe.
    """
    from udom.engine.save import _atomic_write

    base = _universe_base(universes_dir)
    base.mkdir(parents=True, exist_ok=True)
    u_name = (name or state.world_name or "Unwritten Universe").strip()
    uid = slugify_universe_id(u_name)
    source_uid = str(state.world_concept.get("source_universe_id") or "")
    source = find_universe(source_uid, universes_dir=base) if source_uid else None
    if autosave:
        uid = _free_universe_id(base, uid, state)
    elif source is not None and str(source.get("name", "")).strip().lower() == u_name.lower():
        uid = str(source["universe_id"])
    visual_theme = visual_theme or (source or {}).get("visual_theme")

    # The difficulty belongs to a game. The universe keeps the tone it was made with.
    concept = {k: v for k, v in state.world_concept.items() if k != "difficulty"}
    existing_meta_path = base / uid / "universe.json"
    if existing_meta_path.is_file():
        try:
            prev = json.loads(existing_meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prev = {}
        if isinstance(prev, dict):
            visual_theme = visual_theme or prev.get("visual_theme")
        if (
            isinstance(prev, dict)
            and prev.get("source_run_id") != state.run_id
            and str(prev.get("name", "")).strip().lower() != u_name.lower()
        ):
            uid = f"{uid}_{state.seed}"
        elif isinstance(prev, dict) and isinstance(prev.get("world_concept"), dict):
            concept["tone"] = prev["world_concept"].get("tone", concept.get("tone", "grim"))

    u_dir = base / uid
    u_dir.mkdir(parents=True, exist_ok=True)

    # 1. Copy rules directory (declarative laws, content, manifest).
    dest_rules = u_dir / "rules"
    if state.rules_dir and Path(state.rules_dir).is_dir():
        if dest_rules.exists():
            shutil.rmtree(dest_rules)
        shutil.copytree(Path(state.rules_dir), dest_rules)
    has_rules = (dest_rules / "manifest.json").is_file()

    # 2. Save generated maps and non-player entities.
    maps_payload = _snapshot_maps(state)
    _atomic_write(
        u_dir / "maps.json",
        json.dumps(maps_payload, sort_keys=True, ensure_ascii=False) + "\n",
    )

    # 3. Save pictures & borrowed references with embedded thumbs for portability.
    gallery_payload = _snapshot_gallery(state, gallery_dir)
    _atomic_write(
        u_dir / "gallery.json",
        json.dumps(gallery_payload, sort_keys=True, ensure_ascii=False) + "\n",
    )

    # 4. Write universe metadata last (acts as commit marker).
    laws_dir = dest_rules / "laws"
    law_count = len(list(laws_dir.glob("*.json"))) if laws_dir.is_dir() else 0
    counts = {
        "creatures": len(rules_def.get("monster_templates", ())),
        "items": len(rules_def.get("item_templates", ())),
        "laws": law_count,
        "maps": len(maps_payload["levels"]),
        "pictures": len(gallery_payload["pictures"]),
    }
    meta: dict[str, Any] = {
        "universe_id": uid,
        "name": u_name,
        "world_name": state.world_name,
        "seed": state.seed,
        "source_run_id": state.run_id,
        "saved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "has_rules": has_rules,
        "world_concept": concept,
        "pantheon": list(state.pantheon),
        "gm_lore": list(state.gm_lore),
        "codex_history": list(state.codex_history),
        "counts": counts,
    }
    if visual_theme:
        meta["visual_theme"] = visual_theme
    if autosave:
        meta["local_only"] = True
    _atomic_write(
        u_dir / "universe.json",
        json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
    )
    return {**meta, "path": str(u_dir)}


def list_universes(universes_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return metadata dicts for all saved universes, most recently saved first."""
    base = _universe_base(universes_dir)
    if not base.is_dir():
        return []
    found: list[tuple[str, int, dict[str, Any]]] = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir():
            continue
        meta_file = entry / "universe.json"
        if not meta_file.is_file():
            continue
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            mtime_ns = meta_file.stat().st_mtime_ns
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        meta["path"] = str(entry)
        found.append((str(meta.get("saved_at", "")), mtime_ns, meta))
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [meta for _, _, meta in found]


def find_universe(query: str, universes_dir: Path | None = None) -> dict[str, Any] | None:
    """Find a saved universe by exact id, case-insensitive name, or unique prefix."""
    clean = query.strip()
    if not clean:
        return None
    low = clean.lower()
    all_u = list_universes(universes_dir)
    for u in all_u:
        if str(u.get("universe_id", "")).lower() == low:
            return u
    for u in all_u:
        if str(u.get("name", "")).strip().lower() == low:
            return u
    prefix_hits = [
        u
        for u in all_u
        if str(u.get("universe_id", "")).lower().startswith(low)
        or str(u.get("name", "")).strip().lower().startswith(low)
    ]
    return prefix_hits[0] if len(prefix_hits) == 1 else None


def delete_universe(universe_id: str, universes_dir: Path | None = None) -> bool:
    """Safely delete a saved universe inside ``universes_dir``."""
    base = _universe_base(universes_dir).resolve()
    target = (base / slugify_universe_id(universe_id)).resolve()
    if target == base or base not in target.parents or not target.is_dir():
        return False
    shutil.rmtree(target)
    return True


def remake_universe_maps(
    universe_id: str,
    seed: int,
    *,
    land: dict[str, str] | None = None,
    universes_dir: Path | None = None,
) -> dict[str, Any]:
    """Give a saved universe new maps from ``seed``; the rest of the universe stays as it is.

    Only the first map is made here. The others are generated when somebody goes there.
    """
    from udom.engine.game import new_game
    from udom.engine.save import _atomic_write

    found = find_universe(universe_id, universes_dir)
    if found is None:
        raise ValueError(f"There is no saved universe '{universe_id}'.")
    u_dir = Path(found["path"])
    meta = {k: v for k, v in found.items() if k != "path"}
    if meta.get("has_rules"):
        rules, warning = load_rules(u_dir / "rules", is_stock=False, require_manifest=True)
        if warning:
            raise ValueError(f"The rules of '{universe_id}' can't be loaded: {warning}")
    else:
        rules, _ = load_rules(is_stock=True)
    rdef = rules.define()
    concept = dict(meta.get("world_concept") or {})
    if land:
        concept["land"] = dict(land)
    state = new_game(
        rules,
        seed=seed,
        race_id=str(rdef["races"][0]["id"]),
        class_id=str(rdef["classes"][0]["id"]),
        world_concept=concept,
        pantheon=meta.get("pantheon"),
    )
    maps = _snapshot_maps(state)
    # Pictures belong to a seed, so the universe's own must follow it.
    gallery = read_json(u_dir / "gallery.json")
    if isinstance(gallery, dict):
        _atomic_write(
            u_dir / "gallery.json",
            json.dumps({**gallery, "seed": seed}, sort_keys=True, ensure_ascii=False) + "\n",
        )
    _atomic_write(
        u_dir / "maps.json", json.dumps(maps, sort_keys=True, ensure_ascii=False) + "\n"
    )
    meta["seed"] = seed
    meta["world_concept"] = concept
    meta["counts"] = {**(meta.get("counts") or {}), "maps": len(maps["levels"])}
    # The newer copy wins when universes are synced.
    meta["saved_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    _atomic_write(
        u_dir / "universe.json",
        json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
    )
    return {**meta, "path": str(u_dir)}


def prepare_universe_run(
    universe_dir: Path | str,
    run_dir: Path | str,
    *,
    run_id: str,
    gallery_dir: Path | None = None,
) -> tuple[dict[str, Any], RulesInterface, str | None, str | None]:
    """Copy a saved universe's rules and pictures for a new run."""
    u_dir = Path(universe_dir)
    r_dir = Path(run_dir)
    meta = json.loads((u_dir / "universe.json").read_text(encoding="utf-8"))

    rules_dir_str: str | None = None
    warning: str | None = None
    src_rules = u_dir / "rules"
    if meta.get("has_rules") and (src_rules / "manifest.json").is_file():
        dest_rules = r_dir / "rules" / "v1"
        if dest_rules.exists():
            shutil.rmtree(dest_rules)
        dest_rules.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_rules, dest_rules)
        rules, warning = load_rules(dest_rules, is_stock=False, require_manifest=True)
        rules_dir_str = str(dest_rules)
    else:
        rules, warning = load_rules(is_stock=True)

    # Restore saved gallery pictures, embedding thumbs whenever the library file is absent.
    gal_src = u_dir / "gallery.json"
    if gal_src.is_file():
        gal = read_json(gal_src)
        if isinstance(gal, dict):
            gbase = _gallery_base(gallery_dir)
            lib = PictureLibrary(gbase)
            thumbs = gal.get("thumbs") if isinstance(gal.get("thumbs"), dict) else {}
            restored_pics: dict[str, Any] = {}
            raw_pics = gal.get("pictures") if isinstance(gal.get("pictures"), dict) else {}
            for k, v in raw_pics.items():
                if isinstance(v, str):
                    if lib.thumb(v) is not None:
                        restored_pics[k] = v
                    elif v in thumbs:
                        restored_pics[k] = thumbs[v]
                elif isinstance(v, dict):
                    restored_pics[k] = v
            raw_borrowed = gal.get("borrowed") if isinstance(gal.get("borrowed"), dict) else {}
            restored_borrowed: dict[str, Any] = {}
            for k, entry in raw_borrowed.items():
                if not (isinstance(entry, list) and len(entry) == 3):
                    continue
                pic_id = entry[0]
                if isinstance(pic_id, str) and lib.thumb(pic_id) is not None:
                    restored_borrowed[k] = list(entry)
                elif isinstance(pic_id, str) and pic_id in thumbs and k not in restored_pics:
                    restored_pics[k] = thumbs[pic_id]
            dest_gal = gbase / f"{_safe_run_id(run_id)}.json"
            write_json(
                dest_gal,
                {
                    "seed": int(meta.get("seed", 0)),
                    "pictures": restored_pics,
                    "borrowed": restored_borrowed,
                },
            )

    return meta, rules, rules_dir_str, warning


def apply_universe_maps(
    state: GameState,
    universe_dir: Path | str,
    rules_def: dict[str, Any],
) -> None:
    """Apply saved universe maps, non-player entities, and lore to a freshly created run."""
    from udom.engine.game import update_fov

    u_dir = Path(universe_dir)
    meta_path = u_dir / "universe.json"
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if isinstance(meta.get("gm_lore"), list):
            state.gm_lore = [dict(x) for x in meta["gm_lore"] if isinstance(x, dict)]
        if isinstance(meta.get("codex_history"), list):
            state.codex_history = list(meta["codex_history"])

    maps_path = u_dir / "maps.json"
    if not maps_path.is_file():
        return
    maps_data = json.loads(maps_path.read_text(encoding="utf-8"))
    raw_levels = maps_data.get("levels") if isinstance(maps_data, dict) else None
    if not isinstance(raw_levels, dict) or not raw_levels:
        return

    restored_levels = {lid: Level.from_dict(ld) for lid, ld in raw_levels.items()}
    for lvl in restored_levels.values():
        lvl.memory.clear()
        lvl.visible.clear()
    state.levels = restored_levels
    ow_raw = maps_data.get("overworld")
    if isinstance(ow_raw, dict):
        state.overworld = Overworld.from_dict(ow_raw)
    if "next_dungeon_id" in maps_data:
        state.next_dungeon_id = int(maps_data["next_dungeon_id"])
    if "next_town_id" in maps_data:
        state.next_town_id = int(maps_data["next_town_id"])

    # Keep only the newly created player and their starting inventory/equipment.
    player = state.player()
    keep_ids: set[int] = {player.id, *player.inventory, *player.equipment.values()}
    for ent in list(state.entities.all()):
        if ent.id not in keep_ids:
            state.entities.remove(ent.id)

    # Restore saved non-player entities with fresh non-colliding IDs.
    raw_entities = maps_data.get("entities") if isinstance(maps_data.get("entities"), list) else []
    id_map: dict[int, int] = {}
    restored: list[Entity] = []
    for raw_ent in raw_entities:
        if not isinstance(raw_ent, dict):
            continue
        old_id = int(raw_ent["id"])
        ent = Entity.from_dict(raw_ent)
        new_id = state.entities.alloc_id()
        id_map[old_id] = new_id
        ent.id = new_id
        restored.append(ent)

    for ent in restored:
        ent.inventory = [id_map[i] for i in ent.inventory if i in id_map]
        ent.equipment = {s: id_map[i] for s, i in ent.equipment.items() if i in id_map}
        if (holder := id_map.get(int(ent.state.get("holder", -1)))) is not None:
            ent.state["holder"] = holder
        state.entities.add(ent)
    for level in state.levels.values():
        for ex in level.exits:
            if ex.get("merchant") is not None:  # One who is dead keeps an id that nobody has.
                ex["merchant"] = id_map.get(int(ex["merchant"]), -1)
            if isinstance(ex.get("ruler"), dict):
                item = id_map.get(int(ex["ruler"]["item"]))
                if item is None:
                    del ex["ruler"]
                else:
                    ex["ruler"]["item"] = item

    start_lid = "ow:0,0" if "ow:0,0" in state.levels else sorted(state.levels)[0]
    start_lvl = state.levels[start_lid]
    sx, sy = start_lvl.crossroads
    state.current_level_id = start_lid
    player.pos = (start_lid, sx, sy)
    # Ensure no restored actor stands on the player's starting tile.
    for other in state.entities.actors_on(start_lid):
        if other.id != player.id and other.pos == (start_lid, sx, sy):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = sx + dx, sy + dy
                if (
                    start_lvl.in_bounds(nx, ny)
                    and state.entities.actor_at(start_lid, nx, ny) is None
                ):
                    other.pos = (start_lid, nx, ny)
                    break
    update_fov(state, rules_def)


def grow_saved_universe(
    state: GameState,
    new_items: Sequence[dict[str, Any]],
    new_monsters: Sequence[dict[str, Any]],
    rules_def: dict[str, Any],
    *,
    universes_dir: Path | None = None,
) -> Path | None:
    """Append newly generated items/creatures into the matching saved universe, if present."""
    from udom.engine.save import _atomic_write

    if not new_items and not new_monsters:
        return None
    wc = state.world_concept if isinstance(state.world_concept, dict) else {}
    target_uid = str(wc.get("source_universe_id") or "").strip()
    base = _universe_base(universes_dir)
    match: dict[str, Any] | None = None
    if target_uid:
        cand = find_universe(target_uid, universes_dir=base)
        if cand is not None:
            match = cand
    if match is None:
        wname = str(state.world_name or "").strip().lower()
        for entry in list_universes(base):
            # New maps change the seed of a universe, but not the run it came from.
            if entry.get("source_run_id") == state.run_id or (
                int(entry.get("seed", -1)) == int(state.seed)
                and str(entry.get("world_name", "")).strip().lower() == wname
            ):
                match = entry
                break
    if match is None:
        return None

    u_dir = Path(match["path"])
    rules_dir = u_dir / "rules"
    manifest_path = rules_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        return None

    content_path = rules_dir / CONTENT_NAME
    content: dict[str, Any] = {}
    if content_path.is_file():
        try:
            raw = json.loads(content_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                content = raw
        except (OSError, ValueError):
            content = {}

    changed = False
    for key, incoming in (("extra_items", new_items), ("extra_monsters", new_monsters)):
        if not incoming:
            continue
        existing = list(content.get(key, ())) if isinstance(content.get(key), list) else []
        seen_ids = {str(e.get("id", "")) for e in existing if isinstance(e, dict)}
        for tpl in incoming:
            tid = str(tpl.get("id", ""))
            if tid and tid not in seen_ids:
                existing.append(dict(tpl))
                seen_ids.add(tid)
                changed = True
        if existing:
            content[key] = existing

    if not changed:
        return None

    prev_ver, prev_parent, prev_by = 1, None, "stock"
    try:
        old_m = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(old_m, dict):
            prev_ver = int(old_m.get("version", 1) or 1)
            prev_parent = old_m.get("parent")
            prev_by = str(old_m.get("created_by") or "stock")
    except (OSError, ValueError):
        pass
    write_content(rules_dir, content)
    write_manifest(
        rules_dir,
        build_manifest(rules_dir, version=prev_ver, parent=prev_parent, created_by=prev_by),
    )

    meta_path = u_dir / "universe.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        if isinstance(meta, dict):
            counts = meta.setdefault("counts", {})
            if isinstance(counts, dict):
                counts["creatures"] = len(rules_def.get("monster_templates", ()))
                counts["items"] = len(rules_def.get("item_templates", ()))
            meta["saved_at"] = datetime.now(UTC).isoformat(timespec="seconds")
            _atomic_write(
                meta_path,
                json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            )
    return u_dir


def format_universes_text(universes: list[dict[str, Any]]) -> str:
    """Format saved universes for ``udom --universes`` CLI output."""
    if not universes:
        return "No saved universes yet. Press [U] in-game or run /save-universe in GM chat."
    lines = ["Saved Universes:"]
    for u in universes:
        counts = u.get("counts") if isinstance(u.get("counts"), dict) else {}
        lines.append(
            f"  {u.get('universe_id')} — {u.get('name')} "
            f"({counts.get('creatures', 0)} foes, {counts.get('items', 0)} items, "
            f"{counts.get('maps', 0)} maps, {counts.get('pictures', 0)} pics)"
        )
    return "\n".join(lines)
