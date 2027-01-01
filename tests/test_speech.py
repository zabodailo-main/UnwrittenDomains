"""Tests for the voice that reads the words of the GM."""

from __future__ import annotations

import sys
import threading
import time
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from udom.ai.provider import AIResponse
from udom.config import SOUND_DEFAULTS, load_settings, save_settings
from udom.engine.cues import listen_to_gm
from udom.engine.game import GameEngine, GameState, new_game
from udom.gm.chat import _append_chat
from udom.gm.narrator import GMNarrator
from udom.rules.client import InProcessRules
from udom.sound.board import SoundBoard
from udom.sound.kokoro import Kokoro
from udom.sound.speech import SystemVoice, spoken
from udom.ui.screen import BufferScreen
from udom.ui.views.sound import SoundMenu, render_sound, run_sound_view

RULES = InProcessRules()


class _Sound:
    """Is heard until somebody stops it or the test lets it end."""

    code: int | None = None

    def poll(self) -> int | None:
        return self.code

    def terminate(self) -> None:
        self.code = -15


class _Player:
    def __init__(self) -> None:
        self.sounds: list[_Sound] = []
        self.peaks: list[int] = []

    def __call__(self, path: Path) -> _Sound:
        with wave.open(str(path)) as f:
            self.peaks.append(max(memoryview(f.readframes(f.getnframes())).cast("h")))
        self.sounds.append(_Sound())
        return self.sounds[-1]


class _Voice(SystemVoice):
    def __init__(self) -> None:
        super().__init__("nothing")
        self.said: list[str] = []

    def make(self, text: str, path: Path) -> None:
        self.said.append(text)
        with wave.open(str(path), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(24000)
            f.writeframes(b"\x00\x40" * 50)


def _soon(ready: Callable[[], bool]) -> bool:
    end = time.monotonic() + 5
    while not ready() and time.monotonic() < end:
        time.sleep(0.01)
    return ready()


Make = Callable[..., tuple[SoundBoard, _Player, _Voice, GameState]]


@pytest.fixture
def make_board() -> Iterator[Make]:
    boards: list[SoundBoard] = []

    def _make(kokoro: Kokoro | None = None, **sound: Any) -> Any:
        player, voice, state = _Player(), _Voice(), new_game(RULES)
        quiet = {"narrator": True, "music_on": False, "events": 0, "creatures": 0, "places": 0}
        settings = {"sound": {**SOUND_DEFAULTS, **quiet, **sound}}
        board = SoundBoard(settings, player, kokoro=kokoro, voice=voice)
        boards.append(board)
        board.open()
        board.look(state, RULES.define())
        return board, player, voice, state

    yield _make
    for board in boards:
        board.close()


@pytest.fixture
def heard() -> Iterator[list[str]]:
    out: list[str] = []
    listen_to_gm(lambda _state, text: out.append(text))
    yield out
    listen_to_gm(None)


def test_figures_and_markup_are_not_read() -> None:
    text = (
        "**Equipped** Cap-Lid Shield (+13 Arm, +2 CON); done. Stats: DEX: 41->45, CON: 27->26. "
        "Now: Dmg 12-25, Hit 86, Def 130, Arm 73. The wizard (a liar) waits—beware! [2 turns]"
    )
    assert spoken(text) == [
        "Equipped Cap-Lid Shield; done.",
        "The wizard (a liar) waits, beware!",
    ]
    assert spoken("You can:\n- rest\n- fight") == ["You can: rest.", "fight"]
    assert spoken("(+4) [3]") == []
    long = spoken("ash and dust, " * 60)
    assert len(long) > 3 and max(map(len, long)) <= 260
    assert " ".join(long).split() == ("ash and dust, " * 60).split()


def test_answers_are_read_one_sentence_after_another(make_board: Make) -> None:
    board, player, voice, state = make_board()
    _append_chat(state, "user", "Where am I?")
    _append_chat(state, "gm", "Saved.", kind="system")
    _append_chat(new_game(RULES), "gm", "Another game.")
    _append_chat(state, "gm", "In a cave. It is dark.")
    assert _soon(lambda: voice.said == ["In a cave.", "It is dark."])
    time.sleep(0.1)
    assert len(player.sounds) == 1, "the second one waits for the end of the first"
    player.sounds[0].code = 0
    assert _soon(lambda: len(player.sounds) == 2)


def test_new_words_replace_old_ones_and_a_key_stops_them(make_board: Make) -> None:
    board, player, voice, state = make_board()
    engine = GameEngine(state, RULES, BufferScreen(106, 30), settings=board._settings, sound=board)
    board.speech.say("One. Two. Three.")
    assert _soon(lambda: len(player.sounds) == 1)
    board.speech.say("Four.")
    assert _soon(lambda: len(player.sounds) == 2)
    assert player.sounds[0].code == -15 and "Three." not in voice.said
    assert engine.handle_player_key("ESC") == 0
    assert player.sounds[1].code == -15


def test_music_gets_quieter_while_the_gm_speaks(make_board: Make) -> None:
    board, player, _, _ = make_board(music_on=True)
    full = board.loudness("stream")
    board.speech.say("Listen.")
    assert _soon(lambda: board.loudness("stream") < full / 2)
    player.sounds[0].code = 0
    assert _soon(lambda: board.loudness("stream") == full)


@pytest.mark.parametrize("off", [{"narrator": False}, {"speech": 0}, {"enabled": False}])
def test_the_switches_silence_the_voice(make_board: Make, off: dict[str, Any]) -> None:
    board, player, voice, _ = make_board()
    board.speech.say("One.")
    assert _soon(lambda: len(player.sounds) == 1)
    board._settings["sound"].update(off)
    board.settle()
    assert player.sounds[0].code == -15
    board.speech.say("Two.")
    time.sleep(0.1)
    assert voice.said == ["One."]


def test_hints_about_loot_are_silent_and_stories_are_not(
    heard: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, narrator = new_game(RULES), GMNarrator()
    tip = "Claim the 4 septims to the west before moving on."
    monkeypatch.setattr("udom.gm.narrator.build_tactical_advice", lambda _situation: tip)
    narrator.last_level_id = state.current_level_id
    told = []
    for _ in range(12):
        state.turn += 20
        told.append(narrator.observe(state, RULES, stream_to_chat=True) or "")
    assert any(tip in text for text in told)
    assert heard and not any("Claim" in text for text in heard)


@pytest.mark.parametrize(("line", "expected"), [("It reeks.", "It reeks."), ("", "A rat!")])
def test_the_better_line_of_the_ai_is_read_instead_of_the_first(
    heard: list[str], line: str, expected: str
) -> None:
    state, narrator, go = new_game(RULES), GMNarrator(), threading.Event()

    class _Slow:
        def generate(self, req: Any) -> AIResponse:
            go.wait(5)
            return AIResponse({"commentary": line}, "", "m", 0.0)

    state.gm_commentary = "A rat!"
    narrator._spawn_ai_upgrade(state, "rat", _Slow(), None, "m", aloud="A rat!")  # type: ignore
    assert not heard
    go.set()
    assert _soon(lambda: bool(heard))
    assert heard == [expected]


def test_a_rewritten_hint_stays_silent(heard: list[str]) -> None:
    state, narrator = new_game(RULES), GMNarrator()

    class _Quick:
        def generate(self, req: Any) -> AIResponse:
            return AIResponse({"commentary": "Coins glint in the west."}, "", "m", 0.0)

    state.gm_commentary = "Claim the coins."
    entry: dict[str, Any] = {"text": "Claim the coins."}
    narrator._spawn_ai_upgrade(state, "x", _Quick(), None, "m", chat_entry=entry)  # type: ignore
    assert _soon(lambda: not narrator._ai_busy)
    time.sleep(0.05)
    assert entry["text"] == "Coins glint in the west." and not heard


_WORKER = """
import json, os, sys, wave
for line in sys.stdin:
    order = json.loads(line)
    if order["text"] == "crash":
        os._exit(1)
    if order["text"] != "bad":
        with wave.open(order["path"], "wb") as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(24000); f.writeframes(b"ab" * 9)
    print("failed" if order["text"] == "bad" else "ok", flush=True)
"""


@pytest.fixture
def kokoro(tmp_path: Path) -> Iterator[Kokoro]:
    """An installed Kokoro whose Python runs another worker."""
    home = tmp_path / "kokoro"
    (home / "venv" / "bin").mkdir(parents=True)
    (home / "worker.py").write_text(_WORKER)
    python = home / "venv" / "bin" / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{home}/worker.py"\n')
    python.chmod(0o755)
    (home / "ready").write_text("")
    voice = Kokoro(home)
    yield voice
    voice.close()


def test_kokoro_rests_and_gives_up_only_when_it_crashes(kokoro: Kokoro, tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    kokoro.make("hello", "bm_george", path)
    first = kokoro._process
    assert path.is_file() and first is not None
    for _ in range(3):
        with pytest.raises(OSError):
            kokoro.make("bad", "bm_george", path)
    assert kokoro._process is first and kokoro.can("hello", "bm_george")
    kokoro.rest()
    assert first.poll() is not None
    kokoro.make("hello", "bm_george", path)
    for _ in range(2):
        with pytest.raises(OSError):
            kokoro.make("crash", "bm_george", path)
    assert not kokoro.can("hello", "bm_george")


@pytest.mark.parametrize("change", [{"narrator": False}, {"gm_voice": "system"}])
def test_kokoro_runs_only_while_it_is_needed(
    make_board: Make, kokoro: Kokoro, change: dict[str, Any]
) -> None:
    board, player, _, state = make_board(kokoro, narrator=False)
    _append_chat(state, "gm", "Hello.")
    time.sleep(0.05)
    assert kokoro._process is None, "nobody has switched it on"
    board._settings["sound"]["narrator"] = True
    board.settle()
    _append_chat(state, "gm", "Hello.")
    assert _soon(lambda: len(player.sounds) == 1)
    process = kokoro._process
    assert process is not None
    board._settings["sound"].update(change)
    player.sounds[0].code = 0
    board.settle()
    assert _soon(lambda: process.poll() is not None)


def test_the_system_voice_steps_in(make_board: Make, kokoro: Kokoro) -> None:
    board, player, voice, _ = make_board(kokoro)
    for text in ("Hello.", "Привет.", "crash"):
        board.speech.say(text)
        count = len(player.sounds)
        assert _soon(lambda count=count: len(player.sounds) == count + 1)
    assert voice.said == ["Привет.", "crash"]
    board._settings["sound"]["gm_voice"] = "system"
    board.speech.say("Mine.")
    assert _soon(lambda: voice.said[-1] == "Mine.")


@pytest.mark.parametrize("size", [(80, 25), (106, 30), (149, 39)])
def test_the_sound_screen_chooses_and_installs_the_voice(
    make_board: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: tuple[int, int]
) -> None:
    missing = Kokoro(tmp_path / "none")
    started: list[bool] = []
    monkeypatch.setattr(missing, "start_install", lambda: started.append(True))
    board, player, voice, _ = make_board(missing, narrator=False)
    screen = BufferScreen(*size)
    menu = SoundMenu(board, str, str)
    settings = dict(board._settings)
    render_sound(screen, settings, menu, selected=6)
    shown = screen.render_text()
    assert "George, British man (not installed)" in shown
    assert "i installs the AI voices (290 MB)." in shown and "AI used so far" in shown
    assert "Voice narrator   OFF" in shown
    screen.push_keys(*["DOWN"] * 6, "i", "RIGHT", "ENTER", "ESC")
    run_sound_view(screen, settings, menu)
    assert started == [True]
    assert load_settings()["sound"]["gm_voice"] == "bm_fable"
    time.sleep(0.05)
    assert not voice.said, "it is off"
    screen.push_keys(*["DOWN"] * 5, "ENTER", "ESC")
    run_sound_view(screen, settings, menu)
    assert load_settings()["sound"]["narrator"] is True
    assert _soon(lambda: bool(player.sounds)), "a sample of the voice"


def test_an_unknown_voice_in_the_settings_is_replaced() -> None:
    save_settings({"sound": {"gm_voice": "nobody"}})
    assert load_settings()["sound"]["gm_voice"] == SOUND_DEFAULTS["gm_voice"]
