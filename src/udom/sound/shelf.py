"""The shared library of sounds: what the AI made in all games, on all machines.

Every game adds to a file of its own, ``<data_dir>/sounds/packs/<run_id>.json``, so that hundreds
of sounds stay a handful of files. A pack holds ``sounds`` by kind of place, ``materials`` in
the format of ``materials.json`` and ``music`` by the names of the pieces. ``gone`` marks the
pieces that the player has thrown out, so that no other pack or machine brings them back.
Packs come from other machines, so everything is cleaned.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from udom.config import data_dir
from udom.sound.music import clean_piece
from udom.sound.struck import clean_struck
from udom.sound.synth import clean_sound

PACKS = "packs"
STRIKES = "deleted_tunes.json"  # Stays on this machine.
MOST_STRIKES = 3  # So many deletions throw a piece out for good.
LOCK = threading.RLock()  # Held while packs are written.
_MOST_BYTES = 1_000_000
_MOST_PER_PLACE = 500
_NAME = 40
_MOST_PIECES = 300

Pack = dict[str, dict[str, Any]]

_loaded: tuple[Path, Pack] | None = None
_version = 0


def folder() -> Path:
    """Return the folder that is shared through git."""
    return data_dir() / "sounds"


def clean_name(raw: Any) -> str:
    """Return a name as plain short text."""
    return " ".join(re.sub(r"[^\w' -]", " ", str(raw or "")).split())[:_NAME].strip()


def clean_pack(raw: Any) -> Pack:
    """Return what is usable of a pack."""
    out: Pack = {"sounds": {}, "materials": {}, "music": {}, "gone": {}}
    if not isinstance(raw, Mapping):
        return out
    places, materials = raw.get("sounds"), raw.get("materials")
    for place, found in places.items() if isinstance(places, Mapping) else ():
        good = {}
        for name, entry in found.items() if isinstance(found, Mapping) else ():
            recipe, label = clean_sound(entry), clean_name(name)
            if recipe and label:
                good[label] = recipe
        if good:
            out["sounds"][clean_name(place)] = good
    for name, entry in materials.items() if isinstance(materials, Mapping) else ():
        recipe = clean_struck(entry.get("recipe")) if isinstance(entry, Mapping) else None
        if recipe and (label := clean_name(name).lower()):
            words = {
                key: [str(w).lower()[:_NAME] for w in entry[key][:80]]
                for key in ("words", "kinds")
                if isinstance(entry.get(key), list)
            }
            out["materials"][label] = {**words, "recipe": recipe}
    gone = raw.get("gone")
    for mark, name in gone.items() if isinstance(gone, Mapping) else ():
        if re.fullmatch(r"[0-9a-f]{16}", str(mark)):
            out["gone"][mark] = clean_name(name)
    music = raw.get("music")
    for entry in list(music.values())[:_MOST_PIECES] if isinstance(music, Mapping) else ():
        if (piece := clean_piece(entry)) and mark_of(piece) not in out["gone"]:
            out["music"][f"{piece['mood']}: {piece['name']}"] = piece
    return out


def read_pack(path: Path) -> Pack:
    """Return a cleaned pack, empty if the file can't be used."""
    try:
        if path.stat().st_size > _MOST_BYTES:
            return clean_pack(None)
        return clean_pack(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError):
        return clean_pack(None)


def write_pack(path: Path, pack: Mapping[str, Any]) -> None:
    """Write a pack in one step, so that nobody reads half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    text = json.dumps(pack, sort_keys=True, ensure_ascii=False, indent=1)
    temp.write_text(text + "\n", encoding="utf-8")
    os.replace(temp, path)


def joined(first: Pack, second: Pack) -> Pack:
    """Return everything of two packs. Of the same name, the first one stays."""
    places = {**second["sounds"]}
    for place, found in first["sounds"].items():
        places[place] = {**places.get(place, {}), **found}
    rest = {key: {**second[key], **first[key]} for key in ("materials", "music", "gone")}
    rest["music"] = _without(rest["music"], rest["gone"])
    return {"sounds": places, **rest}


def mark_of(piece: Mapping[str, Any]) -> str:
    """Return what tells a cleaned piece from all others, whatever its name."""
    content = {k: v for k, v in piece.items() if k != "name"}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:16]


def _without(music: dict[str, Any], gone: Mapping[str, Any]) -> dict[str, Any]:
    return {k: p for k, p in music.items() if mark_of(p) not in gone} if gone else music


def _content() -> Pack:
    global _loaded
    root = folder()
    if _loaded is None or _loaded[0] != root:
        reload()
    assert _loaded is not None
    return _loaded[1]


def reload() -> None:
    """Read all packs again."""
    global _loaded, _version
    root = folder()
    whole = clean_pack(None)
    for path in sorted((root / PACKS).glob("*.json")):
        pack = read_pack(path)
        for key in ("materials", "music", "gone"):
            whole[key] = {**pack[key], **whole[key]}
        for place, found in pack["sounds"].items():
            shelf = whole["sounds"].setdefault(place, {})
            for name, recipe in found.items():
                if len(shelf) < _MOST_PER_PLACE:
                    shelf.setdefault(name, recipe)
    whole["music"] = _without(whole["music"], whole["gone"])
    _loaded = (root, whole)
    _version += 1


def version() -> int:
    """Return a number that changes with the content."""
    _content()
    return _version


def sounds(place: str) -> dict[str, dict[str, Any]]:
    """Return the shared sounds of a kind of place."""
    return _content()["sounds"].get(place, {})


def materials() -> dict[str, dict[str, Any]]:
    """Return the shared materials."""
    return _content()["materials"]


def pieces(style: str, mood: str) -> list[dict[str, Any]]:
    """Return the shared pieces of music in a style for a mood."""
    found = _content()["music"].values()
    return [p for p in found if p["style"] == style and p["mood"] == mood]


def is_gone(piece: Mapping[str, Any]) -> bool:
    """Whether the player has thrown out this cleaned piece for good."""
    gone = _content()["gone"]
    return bool(gone) and mark_of(piece) in gone


def strike(run_id: str, piece: Mapping[str, Any]) -> int:
    """Count that a cleaned piece was deleted, and throw it out the third time.

    Returns how often it was deleted.
    """
    path, mark = folder() / STRIKES, mark_of(piece)
    with LOCK:
        try:
            counts = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            counts = {}
        if not isinstance(counts, dict):
            counts = {}
        before = counts.get(mark)
        times = (before if isinstance(before, int) and before > 0 else 0) + 1
        counts[mark] = times
        if times >= MOST_STRIKES:
            _throw_out(run_id, piece)
            del counts[mark]
        try:
            write_pack(path, counts)
        except OSError:
            pass  # Then it counts as the first time again.
    return times


def _throw_out(run_id: str, piece: Mapping[str, Any]) -> None:
    """Mark a piece as gone in every pack that has it, or else in the pack of this game."""
    mark = mark_of(piece)
    gone = clean_pack({"gone": {mark: piece["name"]}})
    packs = {path: read_pack(path) for path in (folder() / PACKS).glob("*.json")}
    having = {
        path: pack for path, pack in packs.items() if mark in map(mark_of, pack["music"].values())
    }
    for path, pack in having.items():
        try:
            write_pack(path, joined(pack, gone))
        except OSError:
            continue
    if having:
        reload()
    else:
        add(run_id, gone)


def add(run_id: str, fresh: Mapping[str, Any]) -> None:
    """Put new ``sounds`` or ``music`` into the pack of a game."""
    path = folder() / PACKS / (re.sub(r"[^\w-]", "_", run_id) + ".json")
    new = clean_pack(fresh)
    try:
        with LOCK:
            write_pack(path, joined(read_pack(path), new))
    except OSError:
        return  # The world of this game keeps them anyway.
    reload()
