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
from udom.sound.band import ENOUGH, Band
from udom.sound.composer import PAUSE_TURNS, Composer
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


def _numbered(count: int, mood: str = "travel") -> list[dict[str, Any]]:
    made = (
        clean_piece({**PIECE, "mood": mood, "name": f"No {i}", "bpm": 60 + i})
        for i in range(count)
    )
    return [p for p in made if p is not None]


def test_new_pieces_come_next_and_all_are_heard_before_one_comes_again() -> None:
    band = Band(_Stage(), lambda: "auto")
    first, late = _numbered(5)[:4], _numbered(5)[4]
    scene = Scene("field", {}, world="World", style="folk", pieces=tuple(first))

    def _play() -> str:
        return band._choose(scene, "travel", "folk").name

    heard = [_play()]
    band.queue([late])
    heard.append(_play())
    assert heard[1] == late["name"]
    scene = Scene("field", {}, world="World", style="folk", pieces=(*first, late))
    heard += [_play() for _ in range(40)]
    everything = {"", *(p["name"] for p in (*first, late))}  # "" is the game's own tune.
    assert set(heard[:6]) == everything
    assert all(len(set(heard[k : k + 3])) == 3 for k in range(len(heard) - 2))


def test_pieces_of_other_worlds_are_played_at_once() -> None:
    shelf.add("other-run", {"music": {p["name"]: p for p in _numbered(3)}})
    band = Band(_Stage(), lambda: "auto")
    scene = Scene("field", {}, world="New World", style="folk")
    assert {band._choose(scene, "travel", "folk").name for _ in range(4)} == {
        *("No 0", "No 1", "No 2", "")
    }
    assert band._choose(scene, "town", "folk").name == ""


def test_the_band_lacks_pieces_only_when_nearly_all_were_heard() -> None:
    band = Band(_Stage(), lambda: "auto")
    assert band.lacking() == ""
    scene = Scene("field", {}, world="World", style="folk", pieces=tuple(_numbered(4)))
    band.follow(scene, 1)
    assert band.lacking() == ""
    for _ in range(5):
        band._choose(scene, "travel", "folk")
    assert band.lacking() == "travel"
    full = Scene("field", {}, world="World", style="folk", pieces=tuple(_numbered(ENOUGH)))
    band.follow(full, 2)
    for _ in range(ENOUGH + 1):
        band._choose(full, "travel", "folk")
    assert band.lacking() == ""


def test_the_ai_composes_ahead_for_the_mood_that_runs_out() -> None:
    provider = _Provider({"style": "metal", "pieces": [PIECE, {**PIECE, "bpm": 50}]})
    state = new_game(RULES)
    state.offline_mode = False
    old = clean_piece(PIECE)
    state.world_concept = {"music": {"style": "folk", "pieces": [old]}}
    ai, queued = SoundAI(provider), []
    composer, scene = Composer(ai), scene_of(state, RULES.define())
    composer.on_new = queued.extend

    def _turn(passed: int, lacking: str) -> int:
        state.turn += passed
        composer.ensure_started(state, scene, lacking=lambda: lacking)
        if ai.thread is not None:
            ai.thread.join(5)
        return provider.calls

    _turn(0, "travel")
    assert _turn(50, "") == 0
    assert _turn(1, "travel") == 1
    assert "1:1.5 2:0.5 3:2" in provider.prompt and "{{" not in provider.prompt
    assert "`town`" not in provider.prompt
    assert composer.collect(state) == 2
    assert [p["name"] for p in pieces_of(state)] == ["Long Road", "Long Road 2", "Long Road 3"]
    note = state.messages[-1]
    assert note.text == (
        "Composed 2 new music themes for the mood travel, stored as: Long Road 2, Long Road 3."
    )
    assert note not in state.story_messages() and note.text not in state.unread_messages
    assert queued == pieces_of(state)[1:] and {p["style"] for p in queued} == {"folk"}
    assert len(shelf.pieces("folk", "travel")) == 2
    assert _turn(1, "travel") == 1  # It takes a break.
    provider.data = None
    assert _turn(PAUSE_TURNS, "travel") == 2
    composer.collect(state)
    assert _turn(PAUSE_TURNS, "travel") == 3
    composer.collect(state)
    assert _turn(PAUSE_TURNS, "travel") == 3  # Longer after every failure.


def test_a_deleted_tune_makes_room_at_once(
    stage: tuple[_Stage, Band, dict[str, str]],
) -> None:
    _, band, _ = stage
    pieces = _numbered(2)
    assert band.drop() is None
    band.follow(Scene("field", {}, world="World", style="folk", pieces=tuple(pieces)), 1)
    deleted = set()
    for _ in range(3):
        assert _soon(lambda: band.playing is not None and band.playing is not band._dropped)
        tune = band.drop()
        assert tune is not None
        assert band.drop() is None, "pressing twice doesn't hit the same tune twice"
        deleted.add(tune.name)
    assert deleted == {"No 0", "No 1", ""}
    assert _soon(lambda: band.playing is not None and band.playing is not band._dropped)
    assert band.playing is not None and band.playing.piece is None
    assert band.lacking() == "travel"


def test_the_third_deletion_is_for_good() -> None:
    from udom.sound.board import SoundBoard

    bad, good = _numbered(2)
    pack = {"music": {"a": bad, "b": good}}
    shelf.add("other-run", pack)
    state = new_game(RULES)
    state.world_concept = {"music": {"style": "folk", "pieces": [bad, good]}}
    for times in (1, 2, 3):
        board = SoundBoard({}, lambda _path: None)  # As after a new start.
        engine = GameEngine(state, RULES, BufferScreen(100, 30), sound=board)
        scene = scene_of(state, RULES.define())
        assert bad in board.band._pieces(scene, "travel", "folk")
        board.band.playing = new_tune("World", "travel", "folk", piece=bad)
        engine.handle_player_key("N")
        assert board.band._pieces(scene, "travel", "folk") == [good]
        note = state.messages[-1]
        assert '"No 0"' in note.text and not note.is_story
        assert ("for good. It will never" in note.text) == (times == 3)
    assert pieces_of(state) == [good]
    assert shelf.pieces("folk", "travel") == [good]
    # Neither another machine, another pack, nor an old universe brings it back.
    path = shelf.folder() / shelf.PACKS / "other-run.json"
    assert shelf.joined(shelf.clean_pack(pack), shelf.read_pack(path))["music"] == {
        "travel: No 1": good
    }
    shelf.add("third-run", {"music": {"x": {**bad, "name": "Renamed"}}})
    assert shelf.pieces("folk", "travel") == [good]
    old = Scene("field", {}, world="World", style="folk", pieces=(bad, good))
    fresh = Band(_Stage(), lambda: "auto")
    assert {fresh._choose(old, "travel", "folk").name for _ in range(9)} == {"", "No 1"}


def test_the_key_opens_the_screen_at_the_music_switch(tmp_path: Path) -> None:
    from udom.config import SOUND_DEFAULTS, load_settings
    from udom.sound.board import SoundBoard

    settings: dict[str, Any] = {"sound": dict(SOUND_DEFAULTS)}
    board = SoundBoard(settings, lambda _path: None)
    screen = BufferScreen(100, 30, keys=["ENTER", "ESC"])
    engine = GameEngine(new_game(RULES), RULES, screen, settings=settings, sound=board)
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
