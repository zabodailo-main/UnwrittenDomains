"""Pictures of all past worlds, looked up by name, type and color.

The gallery files stay the only storage. ``.index.json`` just remembers what each file contains,
so finding a match does not have to load every picture. It can be deleted at any time.
"""

from __future__ import annotations

import json
import os
import re
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from udom.config import saves_dir
from udom.rules.client import InProcessRules
from udom.rules.content import apply_content, load_content
from udom.ui.art import dominant_colors

_INDEX = ".index.json"
_INDEX_VERSION = 1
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
_EXACT, _COLOR, _WORD, _TYPE, _TAG = 100, 10, 5, 5, 1


def subject_key(subject: str) -> str:
    """Return the gallery key: the name before any ``:``, without case or article."""
    name = " ".join(subject.split(":", 1)[0].lower().split())
    return re.sub(r"^(a|an|the) ", "", name)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2}


def _creature_type(template: dict[str, Any]) -> str:
    tags = template.get("tags", ())
    return next((kind for tag, kind in _CREATURE_TYPES if tag in tags), "other")


def _item_type(template: dict[str, Any]) -> str:
    category, slot = str(template.get("category", "other")), str(template.get("slot"))
    if category == "weapon" and slot == "missile":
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
                    },
                )
    return out


@dataclass(frozen=True)
class Picture:
    file: str
    key: str
    name: str
    group: str
    type: str
    tags: frozenset[str]
    colors: frozenset[str]

    @property
    def ref(self) -> tuple[str, str]:
        return self.file, self.key

    @property
    def is_grave(self) -> bool:
        return self.key.startswith("grave:")


class PictureLibrary:
    """Read-only view of every gallery file in ``folder``, loaded on first use."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._pictures: list[Picture] | None = None
        self._open_file: tuple[str, dict[str, Any]] = ("", {})

    def pictures(self) -> list[Picture]:
        if self._pictures is None:
            self._pictures = self._load()
        return self._pictures

    def thumb(self, ref: tuple[str, str]) -> dict[str, Any] | None:
        """Return the stored picture, or ``None`` if its file is gone or damaged."""
        name, key = ref
        if self._open_file[0] != name:
            self._open_file = (name, self._read(self._folder / name).get("pictures", {}))
        picture = self._open_file[1].get(key)
        return picture if isinstance(picture, dict) else None

    def find(
        self,
        subject: str,
        want: dict[str, Any] | None,
        *,
        loose: bool = False,
        used: frozenset[tuple[str, str]] | set[tuple[str, str]] = frozenset(),
        skip_file: str = "",
        salt: str = "",
    ) -> Picture | None:
        """Return the best picture for ``subject``, or ``None``.

        A match has the same name, or the same type and color as ``want``. With ``loose``, the
        type alone is enough, and a subject without a type may match by words. ``salt`` varies
        the choice between equally good pictures from world to world.
        """
        key = subject_key(subject)
        if ", turn " in key:  # A scene of one moment never matches another one.
            return None
        words = _words(key)
        best: tuple[int, int] | None = None
        found = None
        for pic in self.pictures():
            if pic.file == skip_file or pic.is_grave:
                continue
            if pic.ref in used and not loose:
                continue
            score = self._score(pic, key, words, want, loose)
            if score <= 0:
                continue
            if pic.ref in used:
                score -= 2 * _EXACT
            rank = (score, zlib.crc32(f"{salt}|{key}|{pic.file}|{pic.key}".encode()))
            if best is None or rank > best:
                best, found = rank, pic
        return found

    @staticmethod
    def _score(
        pic: Picture, key: str, words: set[str], want: dict[str, Any] | None, loose: bool
    ) -> int:
        if subject_key(pic.name) == key:
            return _EXACT
        shared = _WORD * len(words & _words(pic.name))
        if want is None:
            if not loose:
                return 0
            kinds = _words(pic.type) | pic.tags
            shared += _TYPE * bool(words & kinds)
            return shared + len(words & pic.colors) if shared else 0
        if (pic.group, pic.type) != (want["group"], want["type"]):
            return 0
        same_color = want["color"] in pic.colors
        if not same_color and not loose:
            return 0
        tags = _TAG * len(pic.tags & set(want["tags"]))
        return 1 + _COLOR * same_color + shared + tags

    def graves(self, prefix: str, *, skip_file: str = "") -> list[Picture]:
        return [
            p for p in self.pictures() if p.key.startswith(prefix) and p.file != skip_file
        ]

    def summary(self) -> str:
        """Count the pictures by type, for the chat."""
        pictures = self.pictures()
        if not pictures:
            return "The picture library is empty. Pictures from every game are added to it."
        worlds = len({p.file for p in pictures})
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
        other = sum(p.group == "other" for p in pictures)
        if other:
            lines.append(f"Places, people, gods, graves and scenes: {other}.")
        return "\n".join(lines)

    def _load(self) -> list[Picture]:
        path = self._folder / _INDEX
        raw = self._read(path)
        old = raw.get("files") if raw.get("version") == _INDEX_VERSION else None
        old = old if isinstance(old, dict) else {}
        files: dict[str, Any] = {}
        for file in sorted(self._folder.glob("*.json")):
            if file.name.startswith("."):
                continue
            try:
                stat = file.stat()
            except OSError:
                continue
            stamp = [stat.st_mtime_ns, stat.st_size]
            known = old.get(file.name)
            if isinstance(known, dict) and known.get("stamp") == stamp:
                files[file.name] = known
            else:
                files[file.name] = {"stamp": stamp, "pictures": self._describe(file)}
        if files != old:
            write_json(path, {"version": _INDEX_VERSION, "files": files})
        return [
            Picture(
                file=name,
                key=key,
                name=str(about.get("name", key)),
                group=str(about.get("group", "other")),
                type=str(about.get("type", "")),
                tags=frozenset(about.get("tags", ())),
                colors=frozenset(about.get("colors", ())),
            )
            for name, entry in files.items()
            for key, about in entry["pictures"].items()
        ]

    def _describe(self, file: Path) -> dict[str, Any]:
        raw = self._read(file)
        pictures = raw.get("pictures")
        if not isinstance(pictures, dict) or not pictures:
            return {}
        about = raw.get("about")
        if not isinstance(about, dict):
            about = _world_catalog(file.stem)
        out = {}
        for key, thumb in pictures.items():
            colors = dominant_colors(thumb)
            if colors:
                info = about.get(key)
                info = info if isinstance(info, dict) else {}
                out[key] = {"name": key.split("~", 1)[0], **info, "colors": colors}
        return out

    @staticmethod
    def _read(path: Path) -> dict[str, Any]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return raw if isinstance(raw, dict) else {}


def _world_catalog(run_id: str) -> dict[str, dict[str, Any]]:
    """Describe the content of a saved run whose gallery predates stored types."""
    base = InProcessRules().define()
    try:
        content = load_content(saves_dir() / run_id / "rules" / "v1", lambda: base)
        return catalog(apply_content(base, content))
    except (OSError, ValueError, KeyError, TypeError):
        return catalog(base)


def write_json(path: Path, data: Any) -> bool:
    """Replace ``path`` in one step. A full disk must not interrupt the game."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return False
    return True
