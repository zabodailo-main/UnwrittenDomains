"""Pictures of all past worlds, looked up by name, setting, folder, type and color.

The picture files stay the only storage. ``.index.json`` just remembers what each file contains,
so finding a match does not have to open every picture. It can be deleted at any time.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import zlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from udom.config import saves_dir
from udom.engine.entities import Entity
from udom.gm.picture_files import (
    MAX_PER_NAME,
    MOMENTS,
    SCENES,
    folder_for,
    folder_of_word,
    item_kind,
    main_words,
    read_picture,
    sort_of,
    subject_key,
    words_of,
    write_picture,
)
from udom.gm.picture_settings import (
    closeness,
    setting_of_picture,
    setting_of_world,
    text_of,
)
from udom.rules.client import InProcessRules
from udom.rules.content import apply_content, load_content
from udom.ui.art import art_id, compact_art, pillow_available

LIBRARY = "library"
_INDEX = ".index.json"
_INDEX_VERSION = 4
_CHECKS = ".checks.json"
# Stock tags on the left, creature kinds of themed worlds on the right. The first hit wins.
_CREATURE_TYPES = (
    ("undead", "undead"),
    ("construct", "machine"),
    ("machine", "machine"),
    ("demon", "spirit"),
    ("spirit", "spirit"),
    ("dragon", "beast"),
    ("plant", "plant"),
    ("insect", "insect"),
    ("giant", "giant"),
    ("mutant", "mutant"),
    ("person", "person"),
    ("humanoid", "person"),
    ("beast", "beast"),
)
_ARMOR_TYPES = {"head": "headgear", "feet": "footwear"}
_EXACT, _NAME, _FOLDER, _TYPE, _SORT, _COLOR, _WORD, _TAG = 1000, 40, 30, 20, 15, 10, 5, 1
BOOK_LOOK = "worn old book"
_PEACEFUL = 15  # For townspeople: monsters are only the last choice.
_SETTING = 12  # Below the sort: a bow never beats a sword just because its world fits.


def _creature_type(template: dict[str, Any]) -> str:
    tags = template.get("tags", ())
    return next((kind for tag, kind in _CREATURE_TYPES if tag in tags), "other")


def _item_type(template: dict[str, Any]) -> str:
    category, slot = str(template.get("category", "other")), str(template.get("slot"))
    if category == "weapon" and slot in ("ranged", "missile"):
        return "ranged weapon"
    if category == "armor":
        return _ARMOR_TYPES.get(slot, "body armor")
    return {"missile": "ammunition"}.get(category, category)


def catalog(rules_def: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Describe a world's creatures and items by gallery key: group, type, tags and color."""
    out: dict[str, dict[str, Any]] = {}
    for group, section, type_of in (
        ("creature", "monster_templates", _creature_type),
        ("item", "item_templates", _item_type),
    ):
        for tpl in rules_def.get(section, ()):
            if tpl.get("name"):
                out.setdefault(
                    subject_key(str(tpl["name"])),
                    {
                        "name": str(tpl["name"]),
                        "group": group,
                        "type": type_of(tpl),
                        "tags": [str(t) for t in tpl.get("tags", ())],
                        "color": str(tpl.get("color", "")),
                        "desc": str(tpl.get("desc", "")),
                    },
                )
    return out


def describe_world(
    rules_def: dict[str, Any], pantheon: Sequence[dict[str, Any]] = ()
) -> dict[str, dict[str, Any]]:
    """Describe everything in a world that gets a picture. ``catalog`` has only part of it."""
    out = catalog(rules_def)

    def _add(name: Any, kind: str, desc: Any) -> None:
        if name:
            about = {"name": str(name), "group": "other", "type": kind, "tags": [], "color": ""}
            out.setdefault(subject_key(str(name)), {**about, "desc": str(desc or "")})

    for god in pantheon:
        _add(god.get("name"), "god", god.get("domain"))
    for person in (*rules_def.get("races", ()), *rules_def.get("classes", ())):
        _add(person.get("name"), "person", person.get("desc"))
    for tile in rules_def.get("terrain", ()):
        desc = str(tile["id"]).replace("_", " ")
        name = str(tile.get("name") or desc.title())
        about = {"name": name, "group": "place", "type": "place", "tags": [], "color": ""}
        out.setdefault(subject_key(name), {**about, "desc": desc})
    for sight in rules_def.get("places", {}).get("sights") or ():
        name, _, desc = str(sight).partition(":")
        _add(name.strip(), "place", desc.strip())
    return out


@dataclass(frozen=True)
class Picture:
    id: str
    path: str
    key: str
    name: str
    world: str
    group: str
    type: str
    tags: frozenset[str]
    colors: frozenset[str]
    words: frozenset[str] = field(repr=False)
    main: frozenset[str] = field(repr=False)
    fitting: str = ""
    kind: str = ""
    setting: str = ""

    @classmethod
    def from_about(cls, path: str, about: dict[str, Any], setting: str = "") -> Picture:
        if "group" not in about and str(about.get("name", "")).lower().startswith("book "):
            # Drawn for "/web book <title>", before that was known to mean the item.
            title, key = (str(about.get(k, ""))[5:] for k in ("name", "key"))
            about = {**about, "name": title, "key": key, "group": "item", "type": "book"}
        name, tags = str(about.get("name", "")), [str(t) for t in about.get("tags") or ()]
        colors = [str(c) for c in about.get("colors") or ()]
        kind = str(about.get("type", ""))
        text = " ".join([path, name, kind, str(about.get("desc", "")), *tags, *colors])
        return cls(
            id=str(about["id"]),
            path=path,
            key=str(about.get("key", "")),
            name=name,
            world=str(about.get("world", "")),
            group=str(about.get("group", "other")),
            type=kind,
            tags=frozenset(tags),
            colors=frozenset(colors),
            words=frozenset(words_of(text)),
            # Details are left out: a ship "carrying sealed chests" is no chest.
            main=frozenset(
                words_of(" ".join([name, kind, *tags, *colors]))
                + main_words(str(about.get("desc", "")))
            ),
            # Files that somebody added by hand have no description, only their folder.
            fitting=folder_for(about) if about.get("desc") else "",
            kind=item_kind(about) if about.get("group") == "item" else "",
            setting=setting,
        )

    @property
    def folder(self) -> str:
        """The folder that fits the picture. Its file may be in another one from older rules."""
        return self.fitting or self.path.split("/", 1)[0]

    @property
    def is_grave(self) -> bool:
        return self.key.startswith("grave:")


class PictureLibrary:
    """Every picture file below ``<gallery>/library``, listed on first use."""

    def __init__(self, gallery: Path) -> None:
        self._gallery = gallery
        self.root = gallery / LIBRARY
        self._pictures: dict[str, Picture] | None = None
        self._verdicts: dict[str, bool] | None = None
        # The world being played. Without it, pictures of every setting are offered.
        self.world = ""
        self.setting = ""
        self._lock = threading.RLock()  # Importing old files adds pictures while listing them.

    def pictures(self) -> list[Picture]:
        return list(self._by_id().values())

    def enter(self, world: str, setting: str) -> None:
        """Offer only pictures that suit this world from now on."""
        self.world, self.setting = world, setting

    def suits(self, picture_id: str) -> bool:
        """Return whether a picture is from this world or from a setting that goes with it."""
        picture = self._by_id().get(picture_id)
        return picture is None or self._suits(picture)

    def _suits(self, picture: Picture) -> bool:
        own = bool(self.world) and picture.world == self.world
        return own or closeness(picture.setting, self.setting) > 0

    def _by_id(self) -> dict[str, Picture]:
        with self._lock:
            if self._pictures is None:
                self._pictures = self._load()
                if self._import_old_files():
                    self._pictures = self._load()
            return self._pictures

    def _checked(self) -> dict[str, bool]:
        with self._lock:
            if self._verdicts is None:
                raw = read_json(self._gallery / _CHECKS)
                self._verdicts = {k: v for k, v in raw.items() if isinstance(v, bool)}
            return self._verdicts

    def verdict(self, picture_id: str, subject: str) -> bool | None:
        """Return whether the model found the picture fitting, or ``None`` if it wasn't asked."""
        return self._checked().get(f"{picture_id}|{subject_key(subject)}")

    def remember(self, said: dict[tuple[str, str], bool]) -> None:
        """Save answers about ``(picture id, subject)`` pairs for all worlds."""
        with self._lock:
            # Another running game may have saved answers since.
            self._verdicts = None
            fresh = {f"{pid}|{subject_key(subject)}": ok for (pid, subject), ok in said.items()}
            self._verdicts = {**self._checked(), **fresh}
            write_json(self._gallery / _CHECKS, self._verdicts)

    def name_of(self, picture_id: str) -> str:
        picture = self._by_id().get(picture_id)
        return picture.name if picture is not None else ""

    def caption(self, picture_id: str) -> str:
        """Return the name and description of a picture as one line for the model."""
        found = self.load(picture_id)
        about = found[1] if found is not None else {}
        name = " ".join(self.name_of(picture_id).split())
        desc = " ".join(str(about.get("desc") or about.get("type") or "").split())[:120]
        return f"{name} ({desc})" if desc else name

    def load(self, picture_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Return a picture and its description, or ``None`` if its file is gone or damaged."""
        picture = self._by_id().get(picture_id)
        return read_picture(self.root / picture.path) if picture is not None else None

    def thumb(self, picture_id: str) -> dict[str, Any] | None:
        found = self.load(picture_id)
        return found[0] if found is not None else None

    def add(self, thumb: dict[str, Any], about: dict[str, Any]) -> str:
        """Save a picture and return its id, or an empty string if that failed."""
        pictures = self._by_id()
        known = art_id(thumb)
        if known in pictures:
            return known
        world_setting = self.setting if about.get("world") == self.world else ""
        if world_setting:
            about = {**about, "world_setting": world_setting}
        written = write_picture(self.root, thumb, about)
        if written is None:
            return ""
        file, full = written
        path = file.relative_to(self.root).as_posix()
        setting = _setting(path, full, world_setting)
        pictures[known] = Picture.from_about(path, full, setting)
        return known

    def keep_newer(self, other: PictureLibrary) -> None:
        """Take over pictures that were added to ``other`` while this library was read."""
        self.enter(other.world, other.setting)
        pictures = self._by_id()
        for known, picture in other._by_id().items():
            if known not in pictures and (self.root / picture.path).exists():
                pictures[known] = picture

    def count(self, subject: str) -> int:
        """Return how many pictures have exactly this name and suit this world."""
        return len(self.named(subject))

    def names(self) -> set[str]:
        """Return the keys of everything that has a picture of its own that suits this world."""
        return {subject_key(p.name) for p in self.pictures() if self._suits(p)}

    def is_full(self, subject: str) -> bool:
        """Return whether ``subject`` has so many pictures that no more are drawn."""
        return self.count(subject) >= MAX_PER_NAME

    def named(self, subject: str) -> list[Picture]:
        key = subject_key(subject)
        same = (p for p in self.pictures() if subject_key(p.name) == key and self._suits(p))
        return sorted(same, key=lambda p: p.path)

    def looks(self, picture_id: str) -> set[str]:
        """Return the ids of all designs of the same subject in the same world."""
        picture = self._by_id().get(picture_id)
        if picture is None:
            return {picture_id}
        same = (picture.world, picture.key)
        return {p.id for p in self.pictures() if (p.world, p.key) == same}

    def find(
        self,
        subject: str,
        want: dict[str, Any] | None,
        *,
        loose: bool = False,
        used: frozenset[str] | set[str] = frozenset(),
        skip: frozenset[str] | set[str] = frozenset(),
        salt: str = "",
    ) -> Picture | None:
        """Return the best picture for ``subject``, or ``None``.

        ``want`` describes the subject like ``describe_world``. A match has the same name, or the
        same type and color, or all the words of a subject that is no creature or item. An item
        whose name says what it is, like a sling, never matches a bow. With
        ``loose``, the closest picture of the same sort is returned, however different it is.
        A picture from a setting that clashes with this world, like a hard hat in a world of
        knights, is never returned. ``salt`` varies the choice between equally good pictures from
        world to world.
        """
        key = subject_key(subject)
        if ", turn " in key:  # A scene of one moment never matches another one.
            return None
        want = want or _plain(subject)
        folder = folder_for({**want, "key": key})
        best: tuple[int, bool, int] | None = None
        found = None
        for pic in self.pictures():
            if pic.id in skip or pic.is_grave or pic.folder == MOMENTS:
                continue
            if pic.id in used and not loose:
                continue
            if self.verdict(pic.id, key) is False or not self._suits(pic):
                continue
            score = self._score(pic, key, folder, want, loose)
            if score <= 0:
                continue
            if closeness(pic.setting, self.setting) > 1:
                score += _SETTING
            rank = (score, pic.id not in used, zlib.crc32(f"{salt}|{key}|{pic.id}".encode()))
            if best is None or rank > best:
                best, found = rank, pic
        return found

    def fits(self, picture_id: str, subject: str, want: dict[str, Any] | None) -> bool:
        """Return whether a picture found earlier is still a match, and not just the closest."""
        pic = self._by_id().get(picture_id)
        key, want = subject_key(subject), want or _plain(subject)
        if pic is None or self.verdict(picture_id, key) is False or not self._suits(pic):
            return False
        return self._score(pic, key, folder_for({**want, "key": key}), want, False) > 0

    def alike(self, picture_id: str, want: dict[str, Any] | None) -> bool:
        """Return whether a picture shows the same sort of thing, as far as names tell."""
        pic = self._by_id().get(picture_id)
        return pic is not None and (want is None or _alike(pic, want))

    @staticmethod
    def _score(pic: Picture, key: str, folder: str, want: dict[str, Any], loose: bool) -> int:
        if subject_key(pic.name) == key:
            return _EXACT
        words = set(words_of(key))
        hits = {w for w in words if w in pic.words or folder_of_word(w) == pic.folder}
        named = words & set(words_of(pic.name))
        shown = {w for w in words if w in pic.main or folder_of_word(w) == pic.folder}
        same_type = bool(want["type"]) and pic.type == want["type"]
        same_color = want.get("color") in pic.colors
        # Creatures and items never stand in for each other.
        solid = want["group"] in ("creature", "item")
        if solid and pic.group != want["group"]:
            return 0
        if want["type"] == "book" and not _alike(pic, want):
            return 0  # Nothing else comes close to a book.
        # "Caleb the Town Warden" is no town. Files added by hand have only their folder.
        person = pic.type == "person" or (not pic.type and sort_of(pic.folder) == "figure")
        if want["group"] == "person":
            if not person:
                return 0
            # A House Councilor has nothing in common with a Sixth House Dreamer.
            named = {w for w in named if sort_of(folder_of_word(w)) in ("figure", "")}
        if want["group"] == "place" and not _same_place(pic, folder, named):
            return 0
        if not loose:
            if solid:
                fits = same_type and same_color and _alike(pic, want)
            else:
                fits = bool(words) and shown == words
            if not fits:
                return 0
        score = (
            _FOLDER * (pic.folder == folder != "other")
            + _TYPE * same_type
            + _SORT * (sort_of(pic.folder) == sort_of(folder) != "")
            + _COLOR * same_color
            + _PEACEFUL * (want["group"] == "person" and pic.group != "creature")
            + _WORD * len(hits)
            + _NAME * (0 if solid else len(named))
            + _TAG * len(pic.tags & set(want.get("tags", ())))
            + _TAG * len(pic.words & set(words_of(str(want.get("desc", "")))))
        )
        return score + (solid or pic.group == "other")

    def graves(self) -> list[str]:
        return [p.id for p in self.pictures() if p.is_grave]

    def summary(self) -> str:
        """Count the pictures by type, for the chat."""
        pictures = self.pictures()
        if not pictures:
            return "The picture library is empty. Pictures from every game are added to it."
        worlds = len({p.world for p in pictures if p.world})
        lines = [f"Picture library: {len(pictures)} pictures from {worlds} game(s)."]
        for group, title in (("creature", "Creatures"), ("item", "Items")):
            chosen = [p for p in pictures if p.group == group]
            for label, counts in (
                ("by type", Counter(p.type for p in chosen)),
                ("by color", Counter(c for p in chosen for c in sorted(p.colors))),
            ):
                if counts:
                    listed = ", ".join(f"{name} {n}" for name, n in counts.most_common())
                    lines.append(f"{title} {label}: {listed}.")
        settings = Counter(p.setting or "unknown" for p in pictures)
        listed = ", ".join(f"{name} {n}" for name, n in settings.most_common())
        lines.append(f"By setting: {listed}.")
        other = sum(p.group == "other" for p in pictures)
        if other:
            lines.append(f"Places, people, gods, graves and scenes: {other}.")
        lines.append(f"They are in {self.root}, sorted into folders like goblins and swords.")
        return "\n".join(lines)

    def _load(self) -> dict[str, Picture]:
        path = self._gallery / _INDEX
        raw = read_json(path)
        old = raw.get("files") if raw.get("version") == _INDEX_VERSION else None
        old = old if isinstance(old, dict) else {}
        files: dict[str, Any] = {}
        for file in sorted(self.root.glob("[!.]*/*.webp")):
            name = file.relative_to(self.root).as_posix()
            try:
                stat = file.stat()
            except OSError:
                continue
            stamp = [stat.st_mtime_ns, stat.st_size]
            known = old.get(name)
            if isinstance(known, dict) and known.get("stamp") == stamp:
                files[name] = known
            else:
                found = read_picture(file)
                files[name] = {"stamp": stamp, "about": found[1] if found else None}
        files = _with_settings(files)
        if files != old:
            write_json(path, {"version": _INDEX_VERSION, "files": files})
        out: dict[str, Picture] = {}
        for name, entry in files.items():
            if entry["about"]:
                picture = Picture.from_about(name, entry["about"], entry["setting"])
                out.setdefault(picture.id, picture)
        return out

    def _import_old_files(self) -> bool:
        """Turn galleries that hold their pictures inside a JSON file into picture files.

        The old file is only replaced after every picture in it was saved and read back.
        """
        old_scenes = self._gallery / "scenes"
        if old_scenes.is_dir():
            target = self.root / SCENES
            target.mkdir(parents=True, exist_ok=True)
            for scene in old_scenes.glob("*.json"):
                shutil.move(scene, target / scene.name)
        if not pillow_available():
            return False
        imported = False
        for file in sorted(self._gallery.glob("[!.]*.json")):
            raw = read_json(file)
            pictures = raw.get("pictures")
            if not isinstance(pictures, dict) or all(isinstance(v, str) for v in pictures.values()):
                continue
            world = _saved_world(file.stem)
            stored = raw.get("about")
            ids, complete = {}, True
            for key, thumb in pictures.items():
                if isinstance(thumb, str):
                    ids[key] = thumb
                    continue
                if not isinstance(thumb, dict) or "img" not in compact_art(thumb):
                    continue  # It cannot be shown anyway.
                base = key.split("~", 1)[0]
                about = {"name": base, **world.get(base, {})}
                if isinstance(stored, dict) and isinstance(stored.get(key), dict):
                    about |= stored[key]
                saved = self.add(thumb, {**about, "key": base, "world": file.stem})
                if not saved or self.thumb(saved) is None:
                    complete = False
                    break
                ids[key] = saved
                imported = True
            if complete:
                write_json(file, {"seed": raw.get("seed"), "pictures": ids})
        return imported


def _setting(path: str, about: dict[str, Any], world_setting: str) -> str:
    folder = folder_for(about) if about.get("desc") else path.split("/", 1)[0]
    return setting_of_picture(about, folder, world_setting)


def _with_settings(files: dict[str, Any]) -> dict[str, Any]:
    """Add the setting of every picture. All pictures of a world tell what world it was."""
    worlds: dict[str, list[dict[str, Any]]] = {}
    for entry in files.values():
        about = entry["about"]
        if about and about.get("world"):
            worlds.setdefault(str(about["world"]), []).append(about)
    settings = {}
    for world, abouts in worlds.items():
        told = Counter(str(a["world_setting"]) for a in abouts if a.get("world_setting"))
        settings[world] = (
            told.most_common(1)[0][0] if told else setting_of_world(map(text_of, abouts))
        )
    return {
        name: {
            **entry,
            "setting": _setting(name, about, settings.get(str(about.get("world")), ""))
            if (about := entry["about"])
            else "",
        }
        for name, entry in files.items()
    }


def _same_place(pic: Picture, folder: str, named: set[str]) -> bool:
    """Return whether ``pic`` can stand for a map tile whose pictures belong in ``folder``.

    No picture is better than a bottle of spring water for a spring.
    """
    if pic.folder == folder != "places":
        return True
    if pic.group in ("creature", "item") or pic.type == "person":
        return False
    return bool(named) and "places" in (pic.folder, folder) and (
        sort_of(pic.folder) in ("place", "")
    )


def _alike(pic: Picture, want: dict[str, Any]) -> bool:
    if want["group"] != "item" or subject_key(pic.name) == subject_key(str(want["name"])):
        return True
    if want["type"] == "book":  # Titles name people and things: "Fargoth's Secrets".
        return pic.type == "book" or pic.kind == "books"
    kind = item_kind(want, by_name=True)
    return pic.kind == kind if kind else bool(want["type"]) and pic.type == want["type"]


def describe_item(item: Entity) -> dict[str, Any]:
    """Describe an item that is not in the world's catalog, like a book."""
    book = "book" in item.tags
    return {
        "name": item.name,
        "group": "item",
        "type": "book" if book else "",
        "tags": sorted(item.tags),
        "color": item.color,
        "desc": BOOK_LOOK if book else "",
    }


def describe_person(subject: str) -> dict[str, Any]:
    """Describe somebody who is not part of the world's content, like a townsperson."""
    return {**_plain(subject), "group": "person", "type": "person"}


def _plain(subject: str) -> dict[str, Any]:
    """Describe a subject that is not part of the world's content."""
    name, _, desc = subject.partition(":")
    return {"name": name, "group": "", "type": "", "desc": desc}


def read_json(path: Path) -> dict[str, Any]:
    """Return the object in a JSON file, or an empty one if it cannot be read."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _saved_world(run_id: str) -> dict[str, dict[str, Any]]:
    """Describe the content of a saved run, or of the stock game if the save is gone."""
    base = InProcessRules().define()
    folder = saves_dir() / run_id
    pantheon = read_json(folder / "state.json").get("pantheon")
    gods = [g for g in pantheon if isinstance(g, dict)] if isinstance(pantheon, list) else []
    try:
        content = load_content(folder / "rules" / "v1", lambda: base)
        return describe_world(apply_content(base, content), gods)
    except (OSError, ValueError, KeyError, TypeError):
        return describe_world(base, gods)


def write_json(path: Path, data: Any) -> bool:
    """Replace ``path`` in one step. A full disk must not interrupt the game."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return False
    return True
