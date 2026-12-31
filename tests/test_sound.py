"""Tests for what is heard, when, and how it is switched off."""

from __future__ import annotations

import json
import math
import time
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from udom.ai.provider import AIResponse
from udom.config import SOUND_DEFAULTS, load_settings, save_settings, settings_path
from udom.engine.cues import cue
from udom.engine.game import GameEngine, GameState, new_game
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm.creature_voices import CreatureVoices
from udom.rules.client import InProcessRules
from udom.sound.board import SoundBoard, system_player
from udom.sound.library import (
    VOICES_KEY,
    place_echo,
    place_names,
    place_sounds,
    voice_of,
)
from udom.sound.synth import NO_ECHO, RATE, clean_voice, render_sound, render_voice
from udom.ui.screen import BufferScreen
from udom.ui.views.sound import SoundMenu, run_sound_view

NEVER = (900.0, 900.0)


class _Sound:
    def __init__(self, code: int | None) -> None:
        self.code = code

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.code = -15


class _Player:
    """Stands in for ``afplay``."""

    def __init__(self, code: int | None = 0) -> None:
        self.code = code
        self.peaks: list[int] = []
        self.sounds: list[_Sound] = []

    def __call__(self, path: Path) -> _Sound:
        with wave.open(str(path)) as wav:
            data = memoryview(wav.readframes(wav.getnframes())).cast("h")
        self.peaks.append(max(abs(v) for v in data))
        self.sounds.append(_Sound(self.code))
        return self.sounds[-1]


def _soon(ready: Callable[[], bool]) -> bool:
    end = time.monotonic() + 5
    while not ready() and time.monotonic() < end:
        time.sleep(0.01)
    return ready()


Make = Callable[..., tuple[SoundBoard, _Player, dict[str, Any]]]


@pytest.fixture
def make_board() -> Iterator[Make]:
    boards: list[SoundBoard] = []

    def _make(
        code: int | None = 0, pause: tuple[float, float] = NEVER, **sound: Any
    ) -> tuple[SoundBoard, _Player, dict[str, Any]]:
        player = _Player(code)
        settings = {"sound": {**SOUND_DEFAULTS, **sound}}
        boards.append(SoundBoard(settings, player, pause=pause))
        boards[-1].open()
        return boards[-1], player, settings

    yield _make
    for board in boards:
        board.close()


def _hidden_foe(state: GameState) -> Any:
    rules = InProcessRules()
    level, hero = state.current_level(), state.player()
    assert hero.pos is not None
    x, y = hero.pos[1] + 1, hero.pos[2]
    template = rules.define()["monster_templates"][0]
    foe = spawn_entity_from_template(state.entities, "actor", template, level.id, x, y)
    foe.faction = "hostile"
    level.visible.discard((x, y))
    return foe


def test_only_the_hero_s_own_game_and_visible_creatures_are_heard(make_board: Make) -> None:
    board, player, _ = make_board()
    state, other = new_game(InProcessRules()), new_game(InProcessRules())
    foe = _hidden_foe(state)
    board.look(state)
    cue(other, "door")
    cue(state, "hit", foe)
    time.sleep(0.2)
    assert not player.peaks
    cue(state, "door")
    assert _soon(lambda: len(player.peaks) == 1)
    level = state.current_level()
    level.visible.add((foe.pos[1], foe.pos[2]))
    board.look(state)
    assert _soon(lambda: len(player.peaks) == 2)
    board.look(state)  # It has been heard already.
    time.sleep(0.2)
    assert len(player.peaks) == 2


def test_levels_and_the_switch_count_at_once(make_board: Make) -> None:
    board, player, settings = make_board(code=None)
    board.event("door")
    assert _soon(lambda: len(player.peaks) == 1)
    settings["sound"]["volume"] = 1
    board.event("door")
    assert _soon(lambda: len(player.peaks) == 2)
    assert player.peaks[1] < player.peaks[0] / 2
    settings["sound"]["enabled"] = False
    board.settle()
    assert all(sound.code == -15 for sound in player.sounds)
    board.event("door")
    time.sleep(0.2)
    assert len(player.peaks) == 2


def test_sounds_that_are_stopped_are_no_failures_but_a_broken_player_is(make_board: Make) -> None:
    for code, works in ((-15, True), (1, False)):
        board, player, _ = make_board(code=code)
        for n in range(1, 5):
            board.event("door")
            _soon(lambda n=n, player=player: len(player.peaks) == n)
        board.event("door")
        assert _soon(lambda board=board, works=works: board.available is works)


def test_a_place_is_heard_by_itself(make_board: Make) -> None:
    board, player, settings = make_board(pause=(0.0, 0.01), events=0, creatures=0)
    board.look(new_game(InProcessRules()))
    assert _soon(lambda: len(player.peaks) >= 6)
    assert max(player.peaks) < 32767 * 0.05  # Barely, and never the same.
    assert len(set(player.peaks)) > 1
    settings["sound"]["places"] = 0
    board.settle()
    time.sleep(0.2)
    count = len(player.peaks)
    time.sleep(0.2)
    assert len(player.peaks) == count


def test_every_place_has_ten_sounds_and_open_land_has_no_echo() -> None:
    assert {place: len(place_sounds(place)) for place in place_names()} == dict.fromkeys(
        place_names(), 10
    )
    assert {place_echo(p) for p in ("desert", "steppe", "field")} == {NO_ECHO}
    assert 0 < place_echo("forest")[0] < place_echo("town")[0] < place_echo("city")[0]


def test_a_low_pass_dulls_a_sound_and_resonance_rings_without_getting_louder() -> None:
    hiss = {"len": 0.5, "pitch": [200], "noise": 1, "color": [3000], "width": 1}

    def _measure(lowpass: tuple[float, float] | None) -> tuple[float, float]:
        out = render_sound(hiss, lowpass=lowpass)
        rms = math.sqrt(sum(x * x for x in out) / len(out))
        crossings = sum((a < 0) != (b < 0) for a, b in zip(out, out[1:], strict=False))
        return crossings / len(out) * RATE / 2, rms

    (plain, loud), (dull, dull_loud), (ringing, ringing_loud) = map(
        _measure, (None, (500, 0.7), (500, 9))
    )
    assert dull < plain / 2
    assert abs(ringing - 500) < 60  # What is left whistles at the cutoff.
    assert dull_loud <= loud * 1.01 and ringing_loud <= loud * 1.01


def test_a_sound_of_a_place_has_another_filter_each_time(
    make_board: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    used: list[Any] = []

    def _render(*args: Any) -> list[float]:
        used.append(args[3])
        return [0.1] * 100

    monkeypatch.setattr("udom.sound.board.render_sound", _render)
    board, player, _ = make_board()
    for n in range(1, 7):
        board.sound_of_place("forest")
        assert _soon(lambda n=n: len(player.peaks) == n)
    assert len(set(used)) == 6
    board.look(new_game(InProcessRules()))
    board._pause = (0.0, 0.01)
    board.place = "swamp"
    board.settle()
    assert _soon(lambda: len(used) >= 10)
    assert len(set(used)) == len(used)


def test_no_sound_over_ssh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSH_CONNECTION", "1.2.3.4 5 6.7.8.9 22")
    assert system_player() is None


@pytest.mark.parametrize("raw", [None, "loud", {"pitch": "high"}, {"pitch": [], "len": 1}])
def test_a_useless_voice_is_refused(raw: Any) -> None:
    assert clean_voice(raw) is None


def test_a_wild_voice_is_tamed() -> None:
    voice = clean_voice({"pitch": [1e9, -5], "len": 900, "repeat": 1e6, "ratio": float("nan")})
    assert voice is not None
    samples = render_voice(voice)
    assert len(samples) < 22050 * 6
    assert max(abs(v) for v in samples) <= 1


def test_settings_survive_old_and_broken_files() -> None:
    assert load_settings()["sound"] == SOUND_DEFAULTS
    save_settings({"sound": {"enabled": False, "volume": 99, "events": "x", "places": True}})
    assert load_settings()["sound"] == {**SOUND_DEFAULTS, "enabled": False, "volume": 10}


def test_v_switches_the_sound_and_saves_only_that(make_board: Make) -> None:
    board, _, settings = make_board()
    save_settings({"theme": "morrowind"})
    settings["theme"] = "changed but not saved"
    screen = BufferScreen(106, 30)
    rules = InProcessRules()
    engine = GameEngine(new_game(rules), rules, screen, settings=settings, sound=board)
    engine.handle_player_key("v")
    assert not board.on
    saved = json.loads(settings_path().read_text())
    assert (saved["theme"], saved["sound"]["enabled"]) == ("morrowind", False)
    engine.handle_player_key("v")
    assert board.on


def test_sound_screen_changes_levels_and_asks_for_voices(make_board: Make) -> None:
    board, player, settings = make_board()
    asked: list[str] = []
    menu = SoundMenu(board, lambda: "built in", lambda: asked.append("ask") or "On its way.")
    screen = BufferScreen(80, 25)
    screen.push_keys("DOWN", "RIGHT", "UP", "UP", "ENTER", "ESC")
    run_sound_view(screen, settings, menu)
    assert load_settings()["sound"]["volume"] == 6
    assert asked == ["ask"]
    assert _soon(lambda: len(player.peaks) == 1)


class _Provider:
    def __init__(self, data: Any) -> None:
        self.data = data
        self.calls = 0

    async def generate(self, req: Any) -> AIResponse:
        self.calls += 1
        return AIResponse(data=self.data, raw="", model="m", latency_s=0.0)


def test_only_worlds_that_want_voices_ask_the_ai() -> None:
    rules = InProcessRules()
    first, second = rules.define()["monster_templates"][:2]
    voice = {"id": first["id"].upper(), "pitch": [111, 99], "len": 0.5}
    provider = _Provider({"voices": [voice, {"id": second["id"], "pitch": "?"}]})
    state = new_game(InProcessRules())
    state.offline_mode = False
    state.world_concept = {}
    job = CreatureVoices(provider)
    job.ensure_started(state, rules)
    assert provider.calls == 0  # An old world keeps the built-in voices.

    job.request(state, rules)
    assert job.thread is not None
    job.thread.join(5)
    assert job.collect(state)
    assert voice_of(state, first["id"], first["name"])["pitch"] == [111, 99]
    assert state.world_concept[VOICES_KEY][second["id"]] == {}
    CreatureVoices(provider).ensure_started(state, rules)
    assert provider.calls == 1  # Creatures without an answer aren't asked for again.
