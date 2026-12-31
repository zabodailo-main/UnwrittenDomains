"""Play the music in the background and let it follow the game.

One thread makes the next part of a tune while the current one is heard. Another mood takes over
at the end of a part, so that nothing breaks off. Only a fight begins at once.
"""

from __future__ import annotations

import random
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from udom.sound import shelf
from udom.sound.library import Scene
from udom.sound.music import Tune, clean_piece, manner, mood_of, new_tune, styles
from udom.sound.orchestra import Stereo, play_part
from udom.sound.synth import write_stereo

FIGHTS = ("fight", "boss")
MUSIC_GAIN = 0.25  # The music stays behind what happens in the game.
_CALM_TURNS = 3  # A fight counts as over when no enemy was in sight for so long.
_KEPT = 12  # Parts, of about a megabyte each.
_OWN = 0.3  # So often the game plays a tune of its own although the AI wrote some.
_BREATH_S = 0.004  # Between two notes that are made, so that the game stays quick.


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
        self._fight = ("", -1)  # Which kind of fight, and the turn until which it lasts.
        self._changed = threading.Event()
        self._closed = False
        self._skip = False
        self._parts: OrderedDict[tuple[int, str, str, int], Stereo] = OrderedDict()
        self.playing: Tune | None = None

    def follow(self, scene: Scene, turn: int, fight: str = "") -> None:
        """Tell the band where the hero is, and which kind of ``fight`` is going on, if any."""
        if fight:
            self._fight = (fight, turn + _CALM_TURNS)
        elif turn > self._fight[1] or turn < self._fight[1] - _CALM_TURNS:
            self._fight = ("", -1)
        mood = self._fight[0] or mood_of(scene.place)
        before, self._scene = self._scene, scene
        changed = before is None or before.style != scene.style or before.world != scene.world
        if mood != self._mood or changed:
            self._mood = mood
            self._changed.set()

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

    def close(self) -> None:
        """End the thread that runs ``play``."""
        self._closed = True
        self._changed.set()

    def play(self) -> None:
        """Play until the band is closed. This is the work of a thread."""
        tunes: dict[str, tuple[Tune, int]] = {}  # Where each mood goes on after a break.
        now_playing, chosen = "", self._style()
        seam = end = loud = 0.0  # When to go on, and when the part that is heard ends.
        while not self._closed:
            self._changed.clear()
            scene, mood, wanted = self._scene, self._mood, self._stage.loudness("music")
            if scene is None or not mood or wanted <= 0:
                self._stage.hush("music")
                self.playing, now_playing, seam = None, "", 0.0
                self._changed.wait()
                continue
            before, chosen = chosen, self._style()
            style = chosen if chosen in styles() else scene.style
            if self._skip or before != chosen:  # The player asked for it, so it counts at once.
                self._skip, seam, now_playing = False, 0.0, ""
                tunes.pop(mood, None)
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

    @staticmethod
    def _choose(scene: Scene, mood: str, style: str) -> Tune:
        """Start a tune: mostly one the AI wrote, for this world or for others of its style."""
        cleaned = [clean_piece(p) for p in scene.pieces if p.get("mood") == mood]
        pieces = [p for p in cleaned if p is not None] or shelf.pieces(style, mood)
        piece = random.choice(pieces) if pieces and random.random() >= _OWN else None
        seed = random.randrange(1 << 30)
        return new_tune(scene.world, mood, style, scene.tone, seed, piece)

    def _part(self, tune: Tune, part: int) -> Stereo:
        key = tune.seed, tune.style, tune.mood, part
        if key not in self._parts:
            self._parts[key] = play_part(tune, part, lambda: time.sleep(_BREATH_S))
            while len(self._parts) > _KEPT:
                self._parts.popitem(last=False)
        return self._parts[key]
