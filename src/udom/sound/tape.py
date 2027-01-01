"""Play tracks from YouTube that follow the game: an album for the places, others for fights.

There are three decks. Two take turns with the tunes of places, so that one is still heard while
the next one loads. The third one keeps one track for all fights, because loading takes several
seconds and a fight begins at once. It waits between the fights and goes on where it was.

The player can set words for the places and for the fights. Then the finds of a search on YouTube
take the place of the usual tracks.

No track is ever cut: each one fades in while the one before fades out.
"""

from __future__ import annotations

import json
import math
import random
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Protocol

from udom.sound import shelf
from udom.sound.band import MUSIC_GAIN, Fights
from udom.sound.deck import Deck, Streamer, Track, clean_track

MOST_WISHES = 10
_FIGHT_FROM_S = 60.0  # These tracks take about a minute to get going.
_FOUND_FIGHT_FROM_S = 30.0  # Finds can be any music, and shorter.
_MOST_FINDS = 20
_SEARCH_AGAIN_S = 300.0
_FADE_S = 4.0
_FIGHT_FADE_S = 2.0  # A fight is heard sooner.
_LEAD_S = 15.0  # The next tune loads so long before the end of this one.
_STAY_S = 1.5  # Who only passes through a place doesn't change the tune.
_TICK_S = 2.0
_FADE_TICK_S = 0.05
_FAILURES = 3  # After so many in a row, it isn't the fault of the tracks.
_RETRY_S = (20.0, 600.0)


class Stage(Protocol):
    """What the tape needs from the sound board."""

    def loudness(self, group: str) -> float: ...


@cache
def playlists() -> Mapping[str, tuple[Track, ...]]:
    """Return the tracks for ``places`` and for ``fights``."""
    raw = json.loads((Path(__file__).parent / "playlists.json").read_text(encoding="utf-8"))
    return {
        key: tuple(t for e in rows if (t := clean_track(e["video"], e["name"])) is not None)
        for key, rows in raw.items()
    }


def volume_of(loudness: float) -> float:
    """Return the volume for mpv, whose scale is cubic."""
    return 100 * min(1.0, max(0.0, loudness) * MUSIC_GAIN) ** (1 / 3)


@dataclass(slots=True)
class _Choice:
    """What the player wants to hear in places or in fights, and what was found for it."""

    words: str = ""
    pool: tuple[Track, ...] = ()
    searching: bool = False
    again_at: float = math.inf
    told: bool = False  # Whether the player knows that the search failed.


class Tape:
    """Decides which track is heard."""

    def __init__(
        self,
        stage: Stage,
        by_itself: Callable[[], bool],
        streamer: Streamer | None,
        on_wish: Callable[[], None] = lambda: None,
        words: Callable[[str], str] = lambda _kind: "",
    ) -> None:
        self._stage = stage
        self._by_itself = by_itself  # Whether places and fights have tracks, or only wishes.
        self._streamer = streamer
        self._on_wish = on_wish  # Called when wishes begin or end.
        self._words = words  # What to search for the "places" and "fights", or nothing.
        self._choices = {"places": _Choice(), "fights": _Choice()}
        # Kind, words and tracks of finished searches. ``None`` if the search didn't work.
        self._finds: list[tuple[str, str, list[Track] | None]] = []
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self._place = ""
        self._arrived = 0.0
        self._fights = Fights()
        self._fighting = False
        self._skip = False
        self._wishes: list[Track] = []
        self._search = 0  # Counts the searches, because only the last one matters.
        self._tunes: dict[str, Track] = {}  # By place.
        self._spots: dict[str, float] = {}  # Where a tune goes on, by its id.
        self._heard: list[str] = []  # The ids of what was chosen, the latest last.
        self._banned: set[str] = set()  # Deleted since the start.
        self._decks: tuple[Deck, Deck, Deck] | None = None
        self._levels: dict[Deck, float] = {}  # How far each deck is faded in, from 0 to 1.
        self._stepped = 0.0
        self._worn = False  # Whether the track for fights has to give way to another.
        self._failures = 0
        self._load_at = 0.0
        self._notes: list[str] = []
        self._told = False  # Whether the player knows that it doesn't work.
        self.playing: Track | None = None

    @property
    def available(self) -> bool:
        """Whether this computer has what is needed."""
        return self._streamer is not None

    @property
    def wishing(self) -> bool:
        """Whether tracks that somebody asked for are still to be played."""
        return bool(self._wishes)

    def follow(self, place: str, turn: int, fight: str = "") -> None:
        """Tell where the hero is, and whether there is a fight."""
        fighting = bool(self._fights.kind(turn, fight))
        if place != self._place:
            self._arrived = time.monotonic() if self._place else 0.0
            self._place = place
        elif fighting == self._fighting:
            return
        self._fighting = fighting
        self._wake.set()

    def rest(self) -> None:
        """Fall silent until the next ``follow``."""
        if self._place:
            self._place = ""
            self._wake.set()

    def settle(self) -> None:
        """Follow a change of the settings."""
        self._wake.set()

    def next_tune(self) -> None:
        """Play something else."""
        self._skip = True
        self._wake.set()

    def drop(self) -> Track | None:
        """Take the track that is heard out of the playlist, and go on with another one."""
        track = self.playing
        if track is None or track.video in self._banned:
            return None
        self._banned.add(track.video)
        self.next_tune()
        return track

    def wish(self, words: str, most: int = 1) -> None:
        """Search for tracks in the background and play them, whatever happens in the game."""
        streamer = self._streamer
        if streamer is None:
            return
        self._search += 1
        number = self._search

        def _find() -> None:
            try:
                found = streamer.search(words, min(most, MOST_WISHES))
                note = f'Found no music for "{words}".'
            except OSError:
                found, note = [], "The music search doesn't work right now."
            with self._lock:
                if number != self._search or self._closed:
                    return
                if found:
                    more = f" and {len(found) - 1} more" if len(found) > 1 else ""
                    note = f"Music: {found[0].name}{more}."
                    self._wishes, self._failures, self._load_at = found, 0, 0.0
            self._notes.append(note)
            self._on_wish()
            self._wake.set()

        threading.Thread(target=_find, name="udom-search", daemon=True).start()

    def forget_wishes(self) -> None:
        """Go back to what the game plays by itself."""
        with self._lock:
            self._search += 1
            self._wishes = []
        self._on_wish()
        self._wake.set()

    def news(self) -> list[str]:
        """Return what the player should know, once."""
        out = []
        while self._notes:
            out.append(self._notes.pop(0))
        return out

    def close(self) -> None:
        """End the thread that runs ``play``, and with it the decks."""
        self._closed = True
        self._wake.set()

    def play(self) -> None:
        """Play until the tape is closed. This is the work of a thread."""
        try:
            while not self._closed:
                self._wake.clear()
                self._wake.wait(self.step(time.monotonic()))
        finally:
            self.playing = None
            for deck in self._decks or ():
                deck.close()

    def step(self, now: float) -> float | None:
        """Do what is due, and return the seconds until the next look, or ``None`` for no end."""
        loudness = self._stage.loudness("stream")
        if loudness > 0 and self._place and self._by_itself():
            self._follow_words(now)
        main = self._main() if loudness > 0 and self._place else None
        if main is None:
            self._skip = False
            self._silence()
            return None
        if self._streamer is None:
            self._tell("There is no music: it needs the programs mpv and yt-dlp. Music "
                       "source (V) can be set to Generated MIDI instead.")
            return None
        if self._decks is None:
            self._decks = tuple(self._streamer.deck(self._wake.set) for _ in range(3))
        front, back, drums = self._decks
        fight = self._fighting and not self._wishes
        if self._skip:
            self._skip = False
            if self.playing is not None and self.playing == drums.track:
                self._worn = True
            elif front.track == main:  # Otherwise, another tune is on its way already.
                self._over(main)
        for deck in (front, back):
            if deck.track is not None and deck.state in ("ended", "failed"):
                track, failed = deck.track, deck.state == "failed"
                deck.stop()
                if failed:
                    self._failed(now)
                if track == self._main():
                    self._over(track)
        if front.state == "ready" and front.track == main and front.left < _LEAD_S:
            if self._by_itself() or len(self._wishes) > 1:
                self._over(main)
        main = self._main()
        if main is None:  # That was the last wish, and the game has no tracks of its own.
            self._silence()
            return None
        if front.track != main:
            if back.track != main:
                due = max(self._load_at, 0.0 if self._wishes else self._arrived + _STAY_S)
                if front.track is None:
                    due = self._load_at
                if now >= due and not self._levels.get(back):  # It may still fade out.
                    back.load(main, self._spots.get(main.video, 0.0))
            elif back.state == "ready":
                if front.track in self._tunes.values():
                    self._spots[front.track.video] = front.position
                front, back = back, front
                self._decks = front, back, drums
        if self._by_itself():
            self._prepare(drums, fight, now, front.state == "ready")
        loud = drums if fight and drums.state == "ready" and not self._worn else front
        self.playing = None
        if loud.state == "ready":
            self.playing, self._failures, self._told = loud.track, 0, False
        fading = self._mix(loud, loudness, now, _FIGHT_FADE_S if loud is drums else _FADE_S)
        return _FADE_TICK_S if fading else _TICK_S

    def _mix(self, loud: Deck, loudness: float, now: float, seconds: float) -> bool:
        """Bring ``loud`` up and the others down a little. Returns whether more is to come."""
        # A look after a long wait must not skip the fade.
        part = min(now - self._stepped, 2 * _FADE_TICK_S) / seconds
        self._stepped = now
        fading = False
        for deck in self._decks or ():
            before = self._levels.get(deck, 0.0) if deck.state == "ready" else 0.0
            goal = 1.0 if deck is loud and deck.state == "ready" else 0.0
            level = min(goal, before + part) if goal else max(goal, before - part)
            self._levels[deck] = level
            fading |= level != goal
            if level or goal:
                # Along a sine, both together stay equally loud.
                deck.play(volume_of(loudness * math.sin(level * math.pi / 2)))
            else:
                deck.pause()
        return fading

    def _prepare(self, drums: Deck, fight: bool, now: float, calm: bool) -> None:
        """Keep a track ready for the next fight."""
        if drums.state == "failed":
            self._failed(now)
        if drums.state == "ready" and drums.left < _FADE_S:
            self._worn = True
        if drums.state in ("ended", "failed") or (self._worn and not self._levels.get(drums)):
            drums.stop()
            self._worn = False
        # The tune of the place comes first, so that there is music soon.
        if drums.track is None and now >= self._load_at and (fight or calm):
            if (track := self._choose("fights")) is not None:
                found = track in self._choices["fights"].pool
                drums.load(track, _FOUND_FIGHT_FROM_S if found else _FIGHT_FROM_S)

    def _follow_words(self, now: float) -> None:
        """Search for what the player wants to hear, and take what was found."""
        while self._finds:
            kind, words, tracks = self._finds.pop(0)
            choice = self._choices[kind]
            if words != choice.words:
                continue  # The player has changed the words since.
            choice.searching = False
            if tracks:
                self._use(kind, tuple(tracks))
                continue
            self._use(kind, ())
            if tracks is None:
                choice.again_at = now + _SEARCH_AGAIN_S
            if not choice.told:
                choice.told = True
                why = f'Found no music for "{words}".'
                if tracks is None:
                    why = f'The search for "{words}" doesn\'t work right now.'
                self._notes.append(f"{why} The usual music is played instead.")
        for kind, choice in self._choices.items():
            words = self._words(kind)
            if words != choice.words:
                self._choices[kind] = choice = _Choice(words, choice.pool)
                if not words:
                    self._use(kind, ())
                    continue
            elif now < choice.again_at:
                continue
            choice.again_at = math.inf
            self._search_for(kind, choice)

    def _search_for(self, kind: str, choice: _Choice) -> None:
        streamer, words = self._streamer, choice.words
        if streamer is None:
            return
        choice.searching = True

        def _find() -> None:
            try:
                tracks = streamer.search(words, _MOST_FINDS)
            except OSError:
                tracks = None
            self._finds.append((kind, words, tracks))
            self._wake.set()

        threading.Thread(target=_find, name="udom-search", daemon=True).start()

    def _use(self, kind: str, pool: tuple[Track, ...]) -> None:
        """Draw from these tracks from now on, or from the usual ones if there are none."""
        choice = self._choices[kind]
        if kind == "places" and (self._tunes and pool != choice.pool):
            self._tunes = {}
            self._arrived = 0.0
        elif kind == "fights" and pool != choice.pool:
            self._worn = True
        choice.pool = pool

    def _silence(self) -> None:
        self.playing = None
        self._levels.clear()
        for deck in self._decks or ():
            deck.pause()

    def _main(self) -> Track | None:
        """Return the first wish, or else the tune of this place."""
        with self._lock:
            if self._wishes:
                return self._wishes[0]
        if not self._by_itself():
            return None
        if self._place not in self._tunes and (track := self._choose("places")) is not None:
            self._tunes[self._place] = track
        return self._tunes.get(self._place)

    def _over(self, track: Track) -> None:
        """Go on after a track: with the next wish, or with another tune for this place."""
        self._spots.pop(track.video, None)
        with self._lock:
            wished = self._wishes[:1] == [track]
            if wished:
                del self._wishes[0]
            last = wished and not self._wishes
        if last:
            self._on_wish()
        if not wished:
            self._tunes = {p: t for p, t in self._tunes.items() if t != track}

    def _choose(self, kind: str) -> Track | None:
        """Draw a track that wasn't drawn for long. Deleted ones are left out."""
        choice = self._choices[kind]
        if choice.searching and (kind == "fights" or self.playing is None):
            return None  # A few seconds of silence are better than a start with other music.
        for tracks in (choice.pool, playlists()[kind]):
            pool = [
                t
                for t in tracks
                if t.video not in self._banned and not shelf.is_gone(t.piece)
            ]
            if pool:
                break
        else:
            return None
        pool.sort(key=lambda t: self._heard.index(t.video) if t.video in self._heard else -1)
        fresh = [t for t in pool if t.video not in self._heard]
        track = random.choice(fresh or pool[: (len(pool) + 1) // 2])
        self._heard = [*(v for v in self._heard if v != track.video), track.video]
        return track

    def _failed(self, now: float) -> None:
        self._failures += 1
        if self._failures >= _FAILURES:
            shortest, longest = _RETRY_S
            self._load_at = now + min(longest, shortest * 2 ** (self._failures - _FAILURES))
            self._tell("The music from YouTube can't be loaded right now. It goes on by itself "
                       "once that works again.")

    def _tell(self, note: str) -> None:
        if not self._told:
            self._told = True
            self._notes.append(note)
