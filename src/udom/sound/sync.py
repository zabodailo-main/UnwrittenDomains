"""Share the library of sounds through the ``sounds`` branch of the game's git repository.

This works like the sharing of universes. Sounds are only ever added: if two machines played the
same game, its pack gets the sounds of both.
"""

from __future__ import annotations

import json
from pathlib import Path

from udom.engine.universe_sync import UniverseSync
from udom.sound import shelf

_AT_ONCE = 200


class SoundSync(UniverseSync):
    """Downloads shared sounds, and uploads this machine's when ``share`` is set."""

    BRANCH = "sounds"
    WHAT = "sound"

    @staticmethod
    def _folder() -> Path:
        return shelf.folder()

    def _run(self) -> None:
        super()._run()
        if self.take_changed():
            shelf.reload()

    def _write_exclude(self) -> None:
        exclude = self._root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(f"*\n!*/\n!/{shelf.PACKS}/*.json\n", encoding="utf-8")

    def _merge(self) -> None:
        # Never "reset --hard": sounds that are not uploaded yet exist nowhere else.
        self._git("reset", "-q", "--mixed", "FETCH_HEAD")
        with shelf.LOCK:
            for name in self._names("MT"):
                path = self._root / name
                try:
                    theirs = shelf.clean_pack(json.loads(self._git("show", f":{name}")))
                except ValueError:
                    continue
                shelf.write_pack(path, shelf.joined(theirs, shelf.read_pack(path)))
            missing = self._names("D")
            for i in range(0, len(missing), _AT_ONCE):
                self._git("checkout-index", "-q", "-f", "--", *missing[i : i + _AT_ONCE])

    def _names(self, kind: str) -> list[str]:
        found = self._git("diff", "--name-only", f"--diff-filter={kind}", "-z").split("\0")
        return [n for n in found if n.startswith(f"{shelf.PACKS}/") and n.endswith(".json")]

    def _files(self) -> set[str]:
        found = (self._root / shelf.PACKS).glob("*.json")
        return {f"{p.name} {p.stat().st_mtime_ns}" for p in found}
