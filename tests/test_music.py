"""The music: pieces by the AI, the game's own, and when the band plays what."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from udom.ai.provider import AIResponse
from udom.engine.game import GameEngine, new_game
from udom.rules.client import InProcessRules
from udom.sound import band as band_module
from udom.sound import shelf
from udom.sound.ai import SoundAI
from udom.sound.band import Band
from udom.sound.composer import Composer
from udom.sound.library import Scene, pieces_of, scene_of
from udom.sound.music import (
    clean_piece,
    compose,
    instruments,
    manner,
    moods,
    new_tune,
    styles,
)
from udom.sound.orchestra import play_part
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
PIECE: dict[str, Any] = {
    "name": "Long Road",
    "mood": "travel",
    "style": "folk",
    "mode": "dorian",
    "meter": 4,
    "bpm": 9000,
    "chords": [1, 4, 5, 1],
    "melody": ["1:1.5 2:0.5 3:2", "5:9", "4b:1 r:1 ??? 3:1", "1:4"],
    "other_chords": [6, 4, 2, 5],
    "other_melody": ["6:4", "4:4", "2:4", "5:4"],
    "figure": [0, 1, 2],
    "drums": {"low": "x...x...", "mid": "", "high": "rm -rf"},
    "band": {"pad": "strings", "tune": "kazoo"},
}


def test_pieces_of_the_ai_are_tamed_or_refused() -> None:
    piece = clean_piece(PIECE)
    assert piece is not None
    assert piece["bpm"] < 200
    assert piece["band"] == {"pad": "strings"}
    assert piece["drums"] == {"low": "x...x..."}
    assert "figure" not in piece  # Three notes don't fill a bar.
    tune = new_tune("World", "travel", "folk", piece=piece)
    assert [sum(beats for *_, beats in bar) for bar in tune.melodies[0]] == [4, 4, 4, 4]
    for broken in ({"mood": "disco"}, {"melody": ["1:4"]}, {"melody": ["r:4"] * 4}):
        assert clean_piece({**PIECE, **broken}) is None


@pytest.mark.parametrize("style", styles())
def test_every_style_can_play_every_mood(style: str) -> None:
    for mood in moods():
        tune = new_tune("World", mood, style, seed=7)
        for part in range(len(tune.form)):
            notes = compose(tune, part)
            assert notes
            assert all(0 <= n.at < 4 * tune.meter and n.beats > 0 for n in notes)
    left, right = play_part(new_tune("World", "boss", style, seed=7), 1)
    assert 0.05 < max(map(abs, left)) < 1.5
    assert len(left) == len(right)


class _Stage:
    def __init__(self) -> None:
        self.level = 1.0
        self.log: list[str] = []

    def loudness(self, _group: str) -> float:
        return self.level

    def play_file(self, _group: str, _write: Callable[[Path, float], None]) -> None:
        self.log.append("play")

    def hush(self, _group: str = "") -> None:
        self.log.append("hush")

    def tidy(self) -> None:
        pass


def _soon(ready: Callable[[], bool]) -> bool:
    end = time.monotonic() + 5
    while not ready() and time.monotonic() < end:
        time.sleep(0.01)
    return ready()


@pytest.fixture
def stage(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[_Stage, Band, dict[str, str]]]:
    monkeypatch.setattr(band_module, "play_part", lambda *_: ([0.0], [0.0]))
    chosen = {"style": "auto"}
    stage = _Stage()
    band = Band(stage, lambda: chosen["style"])
    thread = threading.Thread(target=band.play, daemon=True)
    thread.start()
    yield stage, band, chosen
    band.close()
    thread.join(5)
    assert not thread.is_alive()


def test_a_fight_cuts_in_and_the_player_can_change_the_style(
    stage: tuple[_Stage, Band, dict[str, str]],
) -> None:
    board, band, chosen = stage
    meadow = Scene("field", {}, world="World", style="castle")
    band.follow(meadow, 1)
    assert _soon(lambda: band.playing is not None and band.playing.style == "castle")
    band.follow(meadow, 2, "fight")
    assert _soon(lambda: band.playing is not None and band.playing.mood == "fight")
    assert board.log[-2:] == ["hush", "play"]
    chosen["style"] = "metal"
    band.settle()
    assert _soon(lambda: band.playing is not None and band.playing.style == "metal")
    board.level = 0.0
    band.settle()
    assert _soon(lambda: band.playing is None)
    assert board.log[-1] == "hush"


class _Provider:
    calls = 0

    def __init__(self, data: Any) -> None:
        self.data = data

    async def generate(self, req: Any) -> AIResponse:
        self.calls += 1
        self.prompt = req.prompt
        return AIResponse(self.data, "", "m", 0.0, usage={"total_tokens": 1200})


def test_a_world_gets_its_music_once_and_shares_it() -> None:
    provider = _Provider({"style": "wasteland", "pieces": [PIECE, {"mood": "travel"}]})
    state = new_game(RULES)
    state.offline_mode, state.world_concept = False, {}
    ai = SoundAI(provider)
    composer, scene = Composer(ai), scene_of(state, RULES.define())
    composer.ensure_started(state, scene)
    assert not provider.calls  # Not in the first moments of a game.
    state.turn += 50
    composer.ensure_started(state, scene)
    assert ai.thread is not None
    ai.thread.join(5)
    assert "{{" not in provider.prompt
    assert composer.collect(state) == 1
    assert [p["style"] for p in pieces_of(state)] == ["wasteland"]
    assert scene_of(state, RULES.define()).style == "wasteland"
    assert [p["name"] for p in shelf.pieces("wasteland", "travel")] == ["Long Road"]
    state.turn += 50
    composer.ensure_started(state, scene)
    assert provider.calls == 1


def test_the_key_switches_only_the_music(tmp_path: Path) -> None:
    from udom.config import SOUND_DEFAULTS, load_settings
    from udom.sound.board import SoundBoard

    settings: dict[str, Any] = {"sound": dict(SOUND_DEFAULTS)}
    board = SoundBoard(settings, lambda _path: None)
    engine = GameEngine(new_game(RULES), RULES, BufferScreen(100, 30), settings=settings,
                        sound=board)
    settings["sound"].update(music=1, places=1)
    assert 0 < board.loudness("music") < board.loudness("places") / 2, "low is really quiet"
    engine.handle_player_key("V")
    assert board.loudness("music") == 0
    assert board.on
    assert load_settings()["sound"]["music_on"] is False


@pytest.mark.parametrize("style", list(styles()))
def test_every_drum_line_of_a_style_has_its_own_instrument(style: str) -> None:
    for mood in moods():
        kit = manner(style, mood).get("kit") or styles()[style]["kit"]
        assert len(set(kit.values())) == 3


@pytest.mark.parametrize("written", [True, False])
def test_rhythm_leads_in_a_fight(written: bool) -> None:
    piece = clean_piece({**PIECE, "mood": "fight", "style": "castle", "bpm": 130})
    for seed in range(3):
        tune = new_tune("World", "fight", "castle", seed=seed, piece=piece if written else None)
        calls = [n for n in compose(tune, tune.form.index("other"))
                 if n.instrument == tune.band["tune"]]
        assert {n.at for n in calls} == {0, 4, 8, 12}
        theme = compose(tune, tune.form.index("theme"))
        struck = [n for n in theme if n.instrument == tune.band["tune"]]
        assert struck and len({n.tone % 12 for n in struck if n.at < 4}) <= 2
        assert sum(n.beats <= 0.5 for n in theme) > 0.8 * len(theme)


def test_bells_are_in_tune_and_leave_the_melody_to_others() -> None:
    piece = clean_piece({**PIECE, "mood": "deep", "band": {"tune": "bell", "chords": "bell"}})
    tune = new_tune("World", "deep", "folk", piece=piece)
    assert tune.band["chords"] == "bell" and tune.band["tune"] != "bell"
    for how in instruments().values():
        if "tone" not in how:  # Not a drum.
            assert float(how["ratio"]).is_integer()
            assert how.get("wide", 0) <= 13
