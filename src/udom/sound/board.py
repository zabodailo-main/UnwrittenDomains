"""Play the game's sounds in the background.

The game reports what happens and never waits: one thread makes and starts the sounds of events
and creatures, another one those of the place, at random moments, and a third one the music.
Trouble with sound, like a missing player, means silence and nothing else.
"""

from __future__ import annotations

import array
import atexit
import os
import queue
import random
import shutil
import subprocess
import tempfile
import threading
import time
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from udom.config import ALBUM
from udom.engine.cues import listen, listen_to_gm
from udom.engine.needs import levels
from udom.rules.api import chebyshev
from udom.sound.band import Band
from udom.sound.body import (
    body_choices,
    body_sounds,
    hero_pitch,
    render_body,
    urges,
    wait_turns,
)
from udom.sound.deck import Streamer
from udom.sound.folk import render_folk
from udom.sound.kokoro import Kokoro
from udom.sound.library import (
    Scene,
    builtin_voice,
    event_sounds,
    event_takes,
    place_echo,
    place_sounds,
    scene_of,
    sound_choices,
    sound_in,
    voice_of,
)
from udom.sound.materials import material_of, material_recipe
from udom.sound.pages import SHEETS, TURNS, render_reading
from udom.sound.speech import Speech, SystemVoice
from udom.sound.steps import PLANKS, STEPS, WALKS, render_walk
from udom.sound.struck import close_echo, render_struck
from udom.sound.synth import NO_ECHO, Echo, random_lowpass, render_sound, render_voice, write_wav
from udom.sound.tape import Tape

if TYPE_CHECKING:
    from udom.engine.entities import Entity
    from udom.engine.game import GameState

# Every system has one of these: macOS, PipeWire, PulseAudio, ALSA.
PLAYERS: tuple[tuple[str, ...], ...] = (("afplay",), ("pw-play",), ("paplay",), ("aplay", "-q"))
PAUSE_S = (2.0, 8.0)  # Between the starts of two sounds of a place.

PLACE_GAIN = (0.1, 0.5)  # Each sound of the land draws its own loudness.

_USUAL = 7  # The level at which a sound is as loud as it was made.
_MOST_EVENTS = 4
_MOST_WITH_ECHOES = 10
_ECHO_AFTER_S = 2.0  # What still plays then is mostly echo and leaves room for other sounds.
_MOST_OF_PLACE = 3
_STAGGER_S = 0.09  # Sounds of one moment start one after another.
_STALE_S = 0.8  # What is this late no longer fits what the screen shows.
_BODY_PAUSE_S = 8.0  # While many turns pass at once, the body still takes its time.
_FORGET_TURNS = 40  # A creature out of sight for longer makes itself heard again.
_VARIANTS = 3
_CACHE = 240
# A creature doesn't always say the same. How high, how long, and where the pitch goes at the end.
_TURNS_OF_PHRASE = ((1.0, 1.0, 1.0), (0.93, 1.3, 0.8), (1.08, 0.75, 1.2), (1.0, 1.1, 0.65))
_FAILURES = 3
# These are always heard, however much else is going on.
# On these, a thing makes less noise. Everything else is as hard as a floor.
_SOFT_GROUND = frozenset({"grass", "forest", "swamp", "sand", "hills", "water"})
_IMPORTANT = frozenset({"death", "level_up", "quest_done", "unique", "low_health"})


class Playing(Protocol):
    """A sound that has been started. ``subprocess.Popen`` is one."""

    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...


Start = Callable[[Path], Playing]


def system_player() -> Start | None:
    """Return a way to play a file with a program of this computer, if it has one."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return None  # The player sits at another computer.
    command = next((c for c in PLAYERS if shutil.which(c[0])), None)
    if command is None:
        return None

    def _start(path: Path) -> Playing:
        return subprocess.Popen(
            [*command, str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    return _start


@dataclass(slots=True)
class _Job:
    key: tuple[str, str] | None  # Without one, it is made anew each time.
    make: Callable[[int], list[float]]  # Takes a number. ``takes`` of them are unalike.
    group: str  # The level in the settings that it belongs to.
    at: float
    pan: float = 0.0
    gain: float = 1.0
    important: bool = False
    takes: int = 1


class SoundBoard:
    """Listens to the game and plays. ``settings`` is the live dictionary of the game."""

    def __init__(
        self,
        settings: Mapping[str, Any],
        start: Start | None = None,
        *,
        pause: tuple[float, float] = PAUSE_S,
        streamer: Streamer | None = None,
        kokoro: Kokoro | None = None,
        voice: SystemVoice | None = None,
    ) -> None:
        self._settings = settings
        self._start = start
        self._pause = pause
        self.scene: Scene | None = None
        self._scene_at: tuple[Any, ...] = ()
        self._level_id = ""
        self._state: GameState | None = None
        self._seen: dict[int, int] = {}
        self._due: dict[str, int] = {}  # The turn in which a need is heard next.
        self._rest = 0.0  # What was left of sleep. It rises while the hero sleeps.
        self._body_at = -_BODY_PAUSE_S
        self._jobs: queue.Queue[_Job | None] = queue.Queue()
        self._cache: dict[tuple[str, str, int], array.array[float]] = {}
        self._dealt: dict[Any, list[Any]] = {}
        self._playing: list[tuple[str, Playing, Path, float]] = []
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._changed = threading.Event()
        self._failures = 0
        self._count = 0
        self._dir: Path | None = None
        self._threads: list[threading.Thread] = []
        self.band = Band(self, lambda: str(self._config.get("music_style", "")))
        self.tape = Tape(self, self._has_album, streamer, self.band.settle, self._words)
        self.speech = Speech(self, lambda: self._config, kokoro, voice)

    @property
    def place(self) -> str:
        """The kind of place around the hero, or nothing before the first look."""
        return self.scene.place if self.scene is not None else ""

    @property
    def available(self) -> bool:
        """Whether this computer can play sounds, as far as is known."""
        return self._start is not None and self._failures < _FAILURES

    @property
    def on(self) -> bool:
        """Whether the player wants sounds and can get them."""
        return self.available and bool(self._config.get("enabled")) and not self._closed.is_set()

    @property
    def _config(self) -> Mapping[str, Any]:
        found = self._settings.get("sound")
        return found if isinstance(found, Mapping) else {}

    def _has_album(self) -> bool:
        return self._config.get("music_source") == ALBUM

    def _words(self, kind: str) -> str:
        return str(self._config.get("music_battle" if kind == "fights" else "music_peace") or "")

    @property
    def choices(self) -> str:
        """Say which music the player has set for peace and battle, if any."""
        return " ".join(
            f'{label} music: "{words}".'
            for label, kind in (("Peace", "places"), ("Battle", "fights"))
            if (words := self._words(kind))
        )

    @property
    def streams(self) -> bool:
        """Whether the music comes from YouTube, and not from the game's own synthesizer."""
        return self._has_album() or self.tape.wishing

    def next_tune(self) -> None:
        """Play another tune."""
        if self.streams:
            self.tape.next_tune()
        else:
            self.band.next_tune()

    def tune_name(self) -> str:
        """Return the name of the tune that is heard, if any."""
        if self.streams:
            return self.tape.playing.name if self.tape.playing is not None else ""
        tune = self.band.playing
        if tune is None:
            return ""
        return str(tune.piece["name"]) if tune.piece else "a tune made up just now"

    def _gain(self, group: str) -> float:
        config = self._config
        level = int(config.get(group, 0)) / _USUAL
        if group == "music":  # It never stops, so its low levels have to be really quiet.
            level **= 1.5
        return int(config.get("volume", 0)) / _USUAL * level

    def loudness(self, group: str) -> float:
        """Return how loud a group is now, 0 if it is switched off.

        Of the ``music``, either the ``midi`` or the ``stream`` is heard.
        """
        if group in ("midi", "stream"):
            if self.streams != (group == "stream"):
                return 0.0
            # A piece of the synthesizer would have to start again to get quieter.
            return self.loudness("music") * (self.speech.duck if group == "stream" else 1.0)
        if not self.on or (group == "music" and not self._config.get("music_on", True)):
            return 0.0
        return self._gain(group)

    def open(self) -> None:
        """Start to listen to the game."""
        if not self.available or self._threads:
            return
        try:
            self._dir = Path(tempfile.mkdtemp(prefix="udom-sound-"))
        except OSError:
            self._start = None
            return
        atexit.register(self.close)
        for work in (
            self._play_jobs,
            self._play_place,
            self._play_music,
            self._play_tape,
            self.speech.play,
        ):
            thread = threading.Thread(target=work, name="udom-sound", daemon=True)
            self._threads.append(thread)
            thread.start()
        listen(self.hear)
        listen_to_gm(self.narrate)

    def close(self) -> None:
        """Stop everything and remove the files."""
        if self._closed.is_set():
            return
        self._closed.set()
        listen(None)
        listen_to_gm(None)
        self._changed.set()
        self.band.close()
        self.tape.close()
        self.speech.close()
        self._jobs.put(None)
        self.hush()
        for thread in self._threads:
            thread.join(timeout=1.0)
        self.hush()  # A sound may have started in the meantime.
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)
        atexit.unregister(self.close)

    def hush(self, group: str = "") -> None:
        """Stop every sound that can be heard, or those of one ``group``."""
        with self._lock:
            for kind, sound, path, _ in self._playing:
                if group in ("", kind):
                    try:
                        sound.terminate()
                    except OSError:
                        pass
                    path.unlink(missing_ok=True)
            self._playing = [entry for entry in self._playing if group not in ("", entry[0])]

    def settle(self) -> None:
        """Follow a change of the settings."""
        if not self.on:
            self.hush()
        self._changed.set()
        self.band.settle()
        self.tape.settle()
        self.speech.settle()

    def narrate(self, state: GameState, text: str) -> None:
        """Read words of the GM aloud, if they belong to the hero's own game."""
        if state is self._state:
            self.speech.say(text)

    def sounds(self, group: str) -> bool:
        """Whether something of this group can be heard."""
        return self._heard(group) > 0

    def follow_duck(self) -> None:
        """Let the music follow the voice of the GM."""
        self.tape.settle()

    def look(self, state: GameState, rules_def: Mapping[str, Any]) -> None:
        """Follow the hero: to another place, and to creatures that come into sight."""
        self._state = state
        hero = state.entities.get(state.player_id)
        if not self.on or hero is None:
            return
        if state.current_level_id != self._level_id:
            if self._level_id:
                self.hush("places")
            self._level_id = state.current_level_id
        at = (state.run_id, state.turn, hero.pos)
        if at != self._scene_at:
            self._scene_at = at
            before, self.scene = self.place, scene_of(state, rules_def)
            if before != self.place:
                self._changed.set()
        level, threatened, boss = state.current_level(), False, False
        for who in state.entities.actors_on(level.id):
            if who.faction != "hostile" or who.pos is None:
                continue
            if (who.pos[1], who.pos[2]) not in level.visible:
                continue
            threatened, boss = True, boss or bool(who.state.get("boss"))
            last = self._seen.get(who.id)
            self._seen[who.id] = state.turn
            if last is None or state.turn - last > _FORGET_TURNS:
                self._voice(state, who, "call")
        self._feel(state, hero, threatened)
        if self.scene is not None and state.alive:
            fight = "boss" if boss else "fight" if threatened else ""
            self.band.follow(self.scene, state.turn, fight)
            self.tape.follow(f"{state.run_id} {level.id}", state.turn, fight)
        else:
            self.band.rest()
            self.tape.rest()

    def _feel(self, state: GameState, hero: Entity, threatened: bool) -> None:
        """Let a tired, hungry or thirsty body be heard, the more often the worse it is."""
        rest = levels(hero)["sleep"]
        asleep, self._rest = rest > self._rest > 0, rest
        felt = urges(hero) if state.alive else {}
        self._due = {need: turn for need, turn in self._due.items() if need in felt}
        for need in felt:
            # A need that got worse, or another game, must not wait for a turn far away.
            soon = state.turn + random.randint(0, 3)
            if need not in self._due or self._due[need] > state.turn + 70:
                self._due[need] = soon
        now = time.monotonic()
        if asleep or now - self._body_at < _BODY_PAUSE_S:
            return
        ready = [n for n in felt if self._due[n] <= state.turn]
        if threatened:  # Nobody yawns at an enemy.
            ready = [n for n in ready if n != "sleep"]
        if ready:
            need = max(ready, key=felt.__getitem__)
            self._due[need] = state.turn + wait_turns(felt[need])
            self._body_at = now
            self.body(self._deal(("body", need), body_choices(need, felt[need])), felt[need])

    def body(self, name: str, urge: float = 0.5) -> None:
        """Play a sound of the hero's body. It is close, so the place adds only a trace."""
        hero = self._state.entities.get(self._state.player_id) if self._state else None
        hz = hero_pitch(hero) if hero is not None else 150.0
        echo = close_echo(self.scene.echo) if self.scene is not None else NO_ECHO

        def _make(_variant: int) -> list[float]:
            seed = random.randrange(1 << 30)
            return render_body(name, urge=urge, hz=hz, echo=echo, seed=seed)

        self._put(_Job(None, _make, "events", time.monotonic()))

    def hear(self, state: GameState, name: str, who: Entity | None = None) -> None:
        """Play what belongs to a cue of the game."""
        # Rules are also tried out on copies of the game, which nobody should hear.
        if state is not self._state or not self.on:
            return
        if name == "pickup" and who is not None:
            self._thing(state, who)
            if who.state.get("unique"):
                self.event("unique")
            return
        if name == "read" and who is not None:
            self._read(state, who)
            return
        spot = self._spot(state, who)
        if spot is None:
            return
        self.event(name, *spot)
        if who is not None and who.id != state.player_id:
            if name in ("hit", "critical") and random.random() < 0.6:
                self._voice(state, who, "pain")
            elif name == "kill":
                self._voice(state, who, "end")

    def event(self, name: str, pan: float = 0.0, gain: float = 1.0) -> None:
        """Play the sound of an event, of the body, or of the hero's feet."""
        if name in body_sounds():
            self.body(name)
            return
        if name in WALKS:
            self._walk(name)
            return
        if name in event_sounds():
            takes = event_takes(name)
            self._put(
                _Job(
                    ("event", name),
                    lambda n: render_sound(takes[n % len(takes)], seed=n + 1),
                    "events",
                    time.monotonic(),
                    pan,
                    gain,
                    name in _IMPORTANT,
                    len(takes),
                )
            )

    def _walk(self, name: str) -> None:
        """Play three steps of these stairs, starting with another one each time."""
        seed = _way_seed(self._state) if self._state is not None else 1
        first = self._deal(("way", seed), range(PLANKS - STEPS + 1))
        echo = close_echo(self.scene.echo) if self.scene is not None else NO_ECHO

        def _make(_variant: int) -> list[float]:
            return render_walk(name, echo=echo, seed=seed, first=first)

        self._put(_Job(None, _make, "events", time.monotonic()))

    def _read(self, state: GameState, item: Entity) -> None:
        """Turn three sheets of a book or scroll, starting with another one each time."""
        kind = "book" if "book" in item.tags else "scroll"
        seed = zlib.crc32(f"{state.run_id} {item.name}".encode())
        first = self._deal(("title", seed), range(SHEETS - TURNS + 1))
        echo = close_echo(self.scene.echo) if self.scene is not None else NO_ECHO

        def _make(_variant: int) -> list[float]:
            return render_reading(kind, echo=echo, seed=seed, first=first)

        self._put(_Job(None, _make, "events", time.monotonic()))

    def _thing(self, state: GameState, item: Entity) -> None:
        """Play the material of an item that the hero takes, never twice the same way."""
        material, size = material_of(item.name, item.template_id, item.tags)
        hero = state.player()
        ground = state.current_level().tile_at(*hero.pos[1:]) if hero.pos else ""
        self.material(material, size, hard=ground not in _SOFT_GROUND)

    def material(self, material: str, size: float = 0.5, *, hard: bool = True) -> None:
        """Play a thing of a material. It is close, so the place adds only a trace."""
        recipe = material_recipe(material)
        echo = close_echo(self.scene.echo) if self.scene is not None else NO_ECHO

        def _make(_variant: int) -> list[float]:
            seed = random.randrange(1 << 30)
            return render_struck(recipe, size=size, hard=hard, echo=echo, seed=seed)

        self._put(_Job(None, _make, "events", time.monotonic()))

    def sample_voice(self, number: int) -> None:
        """Play the voice of a creature the hero has met, or else any voice."""
        state = self._state
        met = [state.entities.get(i) for i in self._seen] if state is not None else []
        known = [who for who in met if who is not None]
        if state is not None and known:
            who = known[number % len(known)]
            voice = voice_of(state, who.template_id, who.name, sorted(who.tags))
        else:
            voice = builtin_voice(f"sample {number}", "", ())
        self._speak("sample", voice, "call", 0.0, 1.0)

    def sound_of_place(self, place: str) -> None:
        """Play one of the sounds of a kind of place, as loud as they get."""
        scene = self.scene if self.scene is not None and self.scene.place == place else None
        if scene is not None:
            choices = sound_choices(scene, place)
            name = random.choices(list(choices), list(choices.values()))[0]
            recipe, echo = sound_in(scene, place, name), scene.echo
        else:
            recipe, echo = random.choice(list(place_sounds(place).values())), place_echo(place)
        self._put(
            _Job(
                None,
                lambda n: _of_place(recipe, echo),
                "places",
                time.monotonic(),
                gain=PLACE_GAIN[1],
            )
        )

    def _voice(self, state: GameState, who: Entity, mood: str) -> None:
        spot = self._spot(state, who)
        if spot is not None:
            voice = voice_of(state, who.template_id, who.name, sorted(who.tags))
            self._speak(who.template_id, voice, mood, *spot)

    def _speak(
        self, tid: str, voice: Mapping[str, Any], mood: str, pan: float, gain: float
    ) -> None:
        said = _in_mood(voice, mood)
        self._put(
            _Job(
                (mood, f"{tid} {sorted(said.items())}"),
                lambda n: render_voice(_phrased(said, n % len(_TURNS_OF_PHRASE)), n + 1),
                "creatures",
                time.monotonic(),
                pan,
                gain,
                takes=len(_TURNS_OF_PHRASE),
            )
        )

    @staticmethod
    def _spot(state: GameState, who: Entity | None) -> tuple[float, float] | None:
        """Return the side and the loudness of somebody, or ``None`` if the hero can't tell."""
        if who is None or who.id == state.player_id:
            return 0.0, 1.0
        hero = state.entities.get(state.player_id)
        if hero is None or hero.pos is None or who.pos is None or who.pos[0] != hero.pos[0]:
            return None
        here, there = (hero.pos[1], hero.pos[2]), (who.pos[1], who.pos[2])
        if there not in state.current_level().visible:
            return None
        side = max(-0.8, min(0.8, (there[0] - here[0]) / 8))
        return side, max(0.35, 1 - 0.07 * (chebyshev(here, there) - 1))

    def _put(self, job: _Job) -> None:
        if self.on and self._gain(job.group) > 0:
            self._jobs.put(job)

    def _play_jobs(self) -> None:
        free_at = 0.0
        while (job := self._jobs.get()) is not None:
            try:
                if not self.on or (not job.important and time.monotonic() - job.at > _STALE_S):
                    continue
                if not job.important and self._is_crowded():
                    continue
                samples = self._samples(job)
                if (early := free_at - time.monotonic()) > 0:
                    time.sleep(early)
                self._play(job.group, samples, job.pan, job.gain)
                free_at = time.monotonic() + _STAGGER_S
            except Exception:  # Sound must never disturb the game.
                self._failures += 1

    def _samples(self, job: _Job) -> array.array[float]:
        if job.key is None:
            return array.array("f", job.make(0))
        take = self._deal(job.key, range(job.takes))
        variant = take + job.takes * random.randrange(_VARIANTS)
        key = (*job.key, variant)
        if key not in self._cache:
            if len(self._cache) >= _CACHE:
                del self._cache[next(iter(self._cache))]
            self._cache[key] = array.array("f", job.make(variant))
        return self._cache[key]

    def _deal[T](self, occasion: Any, choices: Sequence[T]) -> T:
        """Return one of the choices, like a card: each comes once before the first comes again."""
        dealt = self._dealt.setdefault(occasion, [])
        fresh = [c for c in choices if c not in dealt]
        if not fresh:
            del dealt[:-1]  # The last one must not come twice in a row.
            fresh = [c for c in choices if c not in dealt] or list(choices)
        dealt.append(random.choice(fresh))
        return dealt[-1]

    def _play_place(self) -> None:
        recent: list[str] = []
        while not self._closed.is_set():
            self._changed.clear()
            scene = self.scene
            if scene is None or not self.on or self._gain("places") <= 0:
                self._changed.wait()
                continue
            # A change of place starts the wait again, so that the new place is heard next.
            if self._changed.wait(random.uniform(*self._pause)):
                continue
            if self._heard("places") >= _MOST_OF_PLACE:
                continue
            try:
                scene = self.scene or scene  # The hero may have walked on during the wait.
                land = random.choices(list(scene.lands), list(scene.lands.values()))[0]
                choices = sound_choices(scene, land)
                fresh = {n: w for n, w in choices.items() if n not in recent} or choices
                name = random.choices(list(fresh), list(fresh.values()))[0]
                recent = [*recent, name][-4:]
                samples = _of_place(sound_in(scene, land, name), scene.echo)
                if scene.place == self.place:
                    side, gain = random.uniform(-0.8, 0.8), random.uniform(*PLACE_GAIN)
                    self._play("places", samples, side, gain)
            except Exception:  # Sound must never disturb the game.
                self._failures += 1

    def _play(
        self, group: str, samples: array.array[float] | list[float], pan: float, gain: float
    ) -> None:
        self.play_file(group, lambda path, level: write_wav(path, samples, pan, gain * level))

    def play_file(self, group: str, write: Callable[[Path, float], None]) -> None:
        """Play what ``write`` puts into a file. It gets the loudness of the group."""
        gain = self._gain(group)
        start, folder = self._start, self._dir
        if start is None or folder is None or gain <= 0:
            return
        with self._lock:
            self._count += 1
            path = folder / f"{self._count}.wav"
        write(path, gain)
        with self._lock:
            if self.on:
                self._playing.append((group, start(path), path, time.monotonic()))
            else:
                path.unlink(missing_ok=True)

    def _play_music(self) -> None:
        try:
            self.band.play()
        except Exception:  # Sound must never disturb the game.
            self._failures += 1

    def _play_tape(self) -> None:
        try:
            self.tape.play()
        except Exception:  # Sound must never disturb the game.
            self._failures += 1

    def tidy(self) -> None:
        """Forget the finished sounds and remove their files."""
        self._heard()

    def _heard(self, *groups: str) -> int:
        """Return how many sounds can be heard, and forget the finished ones."""
        with self._lock:
            still = []
            for entry in self._playing:
                code = entry[1].poll()
                if code is None:
                    still.append(entry)
                    continue
                entry[2].unlink(missing_ok=True)
                # A negative code means that the sound was stopped, which is no failure.
                self._failures = self._failures + 1 if code > 0 else 0
            self._playing = still
            return sum(entry[0] in groups for entry in still)

    def _is_crowded(self) -> bool:
        """Return whether one more sound would be too many. Echoes that fade hardly count."""
        whole = self._heard("events", "creatures")
        with self._lock:
            fresh = sum(
                time.monotonic() - entry[3] < _ECHO_AFTER_S
                for entry in self._playing
                if entry[0] in ("events", "creatures")
            )
        return fresh >= _MOST_EVENTS or whole >= _MOST_WITH_ECHOES


def _way_seed(state: GameState) -> int:
    """Return the number of the stairs or gate at the hero, the same at both of its ends."""
    hero, level = state.player(), state.current_level()
    way = level.exit_at(*hero.pos[1:]) if hero.pos else None
    ends = sorted({level.id, str((way or {}).get("to_level") or level.id)})
    return zlib.crc32(" ".join([state.run_id, *ends]).encode())


def _of_place(recipe: Mapping[str, Any], echo: Echo) -> list[float]:
    """Make a sound of a place. A random filter makes it another one each time."""
    render = render_folk if "in" in recipe else render_sound
    return render(recipe, echo, random.randrange(1 << 30), random_lowpass())


def _phrased(voice: Mapping[str, Any], turn: int) -> dict[str, Any]:
    """Let a creature say the same in another way, still with its own voice."""
    high, long, end = _TURNS_OF_PHRASE[turn]
    pitch = [hz * high for hz in voice.get("pitch") or [200.0]]
    if end != 1:
        pitch = [*pitch[: max(1, len(pitch) - 1)], pitch[-1] * end]
    return {**voice, "pitch": pitch, "len": voice.get("len", 0.4) * long}


def _in_mood(voice: Mapping[str, Any], mood: str) -> dict[str, Any]:
    """Bend a voice: shorter and higher in pain, and sinking at the end."""
    out = dict(voice)
    pitch = list(voice.get("pitch") or [200.0])
    if mood == "pain":
        times = min(2, int(voice.get("repeat", 1)))
        out.update(
            pitch=[hz * 1.25 for hz in pitch], len=voice.get("len", 0.4) * 0.5, repeat=times
        )
    elif mood == "end":
        out.update(pitch=[*pitch, pitch[-1] * 0.5], len=voice.get("len", 0.4) * 1.3)
    return out
