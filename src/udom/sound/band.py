"""Play the music in the background and let it follow the game.

One thread makes the next part of a tune while the current one is heard. Another mood takes over
at the end of a part, so that nothing breaks off. Only a fight begins at once.
"""

from __future__ import annotations

import random
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, Protocol

from udom.sound import shelf
from udom.sound.library import Scene
from udom.sound.music import Tune, clean_piece, manner, mood_of, new_tune, styles
from udom.sound.orchestra import Stereo, play_part
from udom.sound.synth import write_stereo

FIGHTS = ("fight", "boss")
MUSIC_GAIN = 0.25  # The music stays behind what happens in the game.
_CALM_TURNS = 3  # A fight counts as over when no enemy was in sight for so long.
_KEPT = 12  # Parts, of about a megabyte each.
ENOUGH = 20  # Written pieces of one style and mood. More would only cost tokens.
_AHEAD = 1  # New ones are wanted when no more than this many are still unheard.
_BREATH_S = 0.004  # Between two notes that are made, so that the game stays quick.


class Fights:
    """Tells when a fight is over: not before nobody was in sight for a few turns."""

    def __init__(self) -> None:
        self._last = ("", -1)  # Which kind of fight, and the turn until which it lasts.

    def kind(self, turn: int, seen: str) -> str:
        """Return the kind of fight that goes on, if what is ``seen`` now is one or nothing."""
        if seen:
            self._last = (seen, turn + _CALM_TURNS)
        elif turn > self._last[1] or turn < self._last[1] - _CALM_TURNS:
            self._last = ("", -1)
        return self._last[0]


class Stage(Protocol):
    """What the band needs from the sound board."""

    def loudness(self, group: str) -> float: ...
    def play_file(self, group: str, write: Callable[[Path, float], None]) -> None: ...
    def hush(self, group: str = "") -> None: ...
    def tidy(self) -> None: ...


class Band:
    """Decides what is played and keeps time."""

    def __init__(self, stage: Stage, style: Callable[[], str]) -> None:
        self._stage = stage
        self._style = style  # What the player has chosen in the settings.
        self._scene: Scene | None = None
        self._mood = ""
        self._fights = Fights()
        self._changed = threading.Event()
        self._closed = False
        self._skip = False
        self._dropped: Tune | None = None  # The last tune that the player deleted.
        self._banned: set[str] = set()  # Marks of the pieces deleted since the start.
        self._parts: OrderedDict[tuple[int, str, str, int], Stereo] = OrderedDict()
        self._heard: dict[tuple[str, str], list[Any]] = {}  # What was played, the latest last.
        self._queued: list[dict[str, Any]] = []
        self.playing: Tune | None = None

    def follow(self, scene: Scene, turn: int, fight: str = "") -> None:
        """Tell the band where the hero is, and which kind of ``fight`` is going on, if any."""
        mood = self._fights.kind(turn, fight) or mood_of(scene.place)
        before, self._scene = self._scene, scene
        changed = before is None or before.style != scene.style or before.world != scene.world
        if mood != self._mood or changed:
            self._mood = mood
            self._changed.set()

    def queue(self, pieces: Iterable[dict[str, Any]]) -> None:
        """Play new ``pieces`` as soon as the current tune is over and their mood is due."""
        self._queued += pieces

    def lacking(self) -> str:
        """Return the mood of this moment if it will soon run out of pieces that are new."""
        scene, mood = self._scene, self._mood
        if scene is None or not mood:
            return ""
        style = self._style_for(scene)
        pieces = self._pieces(scene, mood, style)
        heard = self._heard.get((style, mood), [])
        unheard = sum(p not in heard for p in pieces)
        return mood if len(pieces) < ENOUGH and unheard <= _AHEAD else ""

    def rest(self) -> None:
        """Fall silent until the next ``follow``."""
        self._scene, self._mood = None, ""
        self._changed.set()

    def settle(self) -> None:
        """Follow a change of the settings."""
        self._changed.set()

    def next_tune(self) -> None:
        """Play something else now."""
        self._skip = True
        self._changed.set()

    def drop(self) -> Tune | None:
        """Take the tune that is heard out of the playlist, and go on with another one.

        Returns the tune, or ``None`` if none is playing. It stays away until the game is started
        again. A tune of the game's own is made anew each time, so it never comes back anyway.
        """
        tune = self.playing
        if tune is None or tune is self._dropped:
            return None
        if tune.piece is not None:
            self._banned.add(shelf.mark_of(tune.piece))
        self._dropped = tune
        self._changed.set()
        return tune

    def close(self) -> None:
        """End the thread that runs ``play``."""
        self._closed = True
        self._changed.set()

    def play(self) -> None:
        """Play until the band is closed. This is the work of a thread."""
        tunes: dict[str, tuple[Tune, int]] = {}  # Where each mood goes on after a break.
        now_playing, chosen = "", self._style()
        seam = end = loud = 0.0  # When to go on, and when the part that is heard ends.
        dropped: Tune | None = None
        while not self._closed:
            self._changed.clear()
            scene, mood, wanted = self._scene, self._mood, self._stage.loudness("midi")
            if scene is None or not mood or wanted <= 0:
                self._stage.hush("music")
                self.playing, now_playing, seam = None, "", 0.0
                self._changed.wait()
                continue
            before, chosen = chosen, self._style()
            style = self._style_for(scene)
            if self._skip or before != chosen:  # The player asked for it, so it counts at once.
                self._skip, seam, now_playing = False, 0.0, ""
                tunes.pop(mood, None)
            if self._dropped is not dropped:
                dropped, seam, now_playing = self._dropped, 0.0, ""
                tunes = {m: entry for m, entry in tunes.items() if entry[0] is not dropped}
            tune, part = tunes.get(mood, (None, 0))
            if tune is None or tune.style != style:
                tune, part = self._choose(scene, mood, style), 0
            elif wanted != loud and now_playing == mood and part:
                # A new level counts at once: the current part starts again.
                part, seam, now_playing = part - 1, 0.0, ""
            tunes[mood] = tune, part
            if mood in FIGHTS and now_playing not in FIGHTS:
                seam = 0.0
            elif now_playing != mood:  # The pause after a tune ends when the scene changes.
                seam = min(seam, end)
            sound = self._part(tune, part)
            if self._changed.wait(max(0.0, seam - time.monotonic())):
                continue
            if now_playing != mood and (mood in FIGHTS or not now_playing):
                self._stage.hush("music")
            self._stage.tidy()
            started = time.monotonic()
            self._stage.play_file(
                "music",
                lambda path, gain, s=sound: write_stereo(path, s, (gain * MUSIC_GAIN,) * 2),
            )
            self.playing, now_playing, loud = tune, mood, wanted
            seam = end = max(seam, started) + tune.part_s
            if part + 1 < len(tune.form):
                tunes[mood] = tune, part + 1
            else:
                del tunes[mood]
                seam += random.uniform(*manner(style, mood)["rest"])

    def _style_for(self, scene: Scene) -> str:
        chosen = self._style()
        return chosen if chosen in styles() else scene.style

    def _allowed(self, piece: Mapping[str, Any]) -> bool:
        return shelf.mark_of(piece) not in self._banned and not shelf.is_gone(piece)

    def _pieces(self, scene: Scene, mood: str, style: str) -> list[dict[str, Any]]:
        """Return everything written for a mood: for this world and for others of the style.

        What the player has deleted is left out.
        """
        own = [clean_piece(p) for p in scene.pieces if p.get("mood") == mood]
        out: list[dict[str, Any]] = []
        for piece in (*own, *shelf.pieces(style, mood)):
            if piece is not None and piece not in out and self._allowed(piece):
                out.append(piece)
        return out

    def _choose(self, scene: Scene, mood: str, style: str) -> Tune:
        """Start a tune: a queued piece, else one not heard yet, else one not heard for long.

        A tune of the game's own, with the motif of the world, takes its turn like a piece.
        """
        heard = self._heard.setdefault((style, mood), [])
        piece: Mapping[str, Any] | None
        queued = [p for p in self._queued if p["mood"] == mood and p["style"] == style]
        if queued:
            piece = queued[0]
            self._queued.remove(queued[0])
        else:
            pool = [*self._pieces(scene, mood, style), None]
            fresh = [p for p in pool if p not in heard]
            waiting = sorted((p for p in pool if p in heard), key=heard.index)
            piece = random.choice(fresh or waiting[: (len(waiting) + 1) // 2])
        if piece in heard:
            heard.remove(piece)
        heard.append(piece)
        return new_tune(scene.world, mood, style, scene.tone, random.randrange(1 << 30), piece)

    def _part(self, tune: Tune, part: int) -> Stereo:
        key = tune.seed, tune.style, tune.mood, part
        if key not in self._parts:
            self._parts[key] = play_part(tune, part, lambda: time.sleep(_BREATH_S))
            while len(self._parts) > _KEPT:
                self._parts.popitem(last=False)
        return self._parts[key]
