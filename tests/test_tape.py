"""The music from YouTube: which track is heard when. No test starts mpv or uses the network."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest

from udom.config import ALBUM, MIDI, SOUND_DEFAULTS
from udom.engine.game import GameEngine, new_game
from udom.rules.client import InProcessRules
from udom.sound import shelf
from udom.sound.board import SoundBoard
from udom.sound.deck import MpvDeck, State, Streamer, Track, read_finds
from udom.sound.desk import MusicDesk
from udom.sound.tape import Tape, playlists
from udom.ui.screen import BufferScreen

RULES = InProcessRules()
WISH = Track("abcdefghijk", "A wish")


class _Deck:
    def __init__(self) -> None:
        self.track: Track | None = None
        self.state: State = "empty"
        self.position = 0.0
        self.running = False

    def load(self, track: Track, start: float = 0.0) -> None:
        self.track, self.state, self.position, self.running = track, "loading", start, False

    def play(self, _volume: float) -> None:
        self.running = self.state == "ready"

    def pause(self) -> None:
        self.running = False

    def stop(self) -> None:
        self.track, self.state, self.running = None, "empty", False

    def close(self) -> None:
        self.stop()


class _Room:
    """A tape with decks that load when the test says so."""

    def __init__(self, found: list[Track] | None = None) -> None:
        self.decks: list[_Deck] = []
        self.level, self.album, self.now = 1.0, True, time.monotonic()
        self.tape = Tape(
            self, lambda: self.album, Streamer(self._deck, lambda *_: list(found or []))
        )

    def _deck(self, _wake: Callable[[], None]) -> _Deck:
        self.decks.append(_Deck())
        return self.decks[-1]

    def loudness(self, _group: str) -> float:
        return self.level

    def run(self, seconds: float = 5.0, *, loaded: State | None = "ready") -> Track | None:
        for _ in range(3):
            self.now += seconds
            self.tape.step(self.now)
            for deck in self.decks:
                if loaded and deck.state == "loading":
                    deck.state = loaded
        self.tape.step(self.now)
        assert sum(d.running for d in self.decks) <= 1, "never two tracks at once"
        return next((d.track for d in self.decks if d.running), None)

    def deck(self) -> _Deck:
        return next(d for d in self.decks if d.running)


def _wish(room: _Room, most: int = 1) -> None:
    room.tape.wish("something", most)
    end = time.monotonic() + 5
    while not room.tape._notes and time.monotonic() < end:
        time.sleep(0.01)


def test_every_place_has_its_tune_and_goes_on_where_it_was() -> None:
    room = _Room()
    room.tape.follow("town", 1)
    town = room.run()
    assert town in playlists()["places"] and room.tape.playing == town
    room.deck().position = 80.0
    room.tape.follow("cave", 2)
    room.tape.step(time.monotonic())
    assert room.deck().track == town, "the old tune is heard until the new one is there"
    cave = room.run()
    assert cave in playlists()["places"] and cave != town
    room.tape.follow("town", 9)
    assert room.run() == town
    assert room.deck().position == 80.0
    room.deck().state = "ended"
    assert room.run() not in (town, None)


def test_a_fight_has_its_track_ready_and_then_the_place_goes_on() -> None:
    room = _Room()
    room.tape.follow("cave", 1)
    cave = room.run()
    room.tape.follow("cave", 2, "fight")
    room.tape.step(room.now)
    drums = room.deck()
    assert drums.track in playlists()["fights"]
    room.tape.follow("cave", 4)
    room.tape.step(room.now)
    assert drums.running, "the enemy may only be around the corner"
    first = drums.track
    room.tape.follow("cave", 9)
    assert room.run() == cave
    assert drums.track == first, "a short fight doesn't use up its track"
    drums.position = 200.0
    room.run()
    assert drums.track != first


def test_a_wish_outlasts_places_and_fights() -> None:
    other = Track("bbbbbbbbbbb", "Another")
    room = _Room([WISH, other])
    room.tape.follow("cave", 1)
    cave = room.run()
    _wish(room, 2)
    assert "A wish and 1 more" in room.tape.news()[0]
    assert room.run() == WISH
    room.tape.follow("town", 2, "boss")
    assert room.run() == WISH
    room.deck().state = "ended"
    assert room.run() == other
    room.tape.follow("cave", 20)
    room.tape.forget_wishes()
    assert room.run() == cave


def test_without_the_album_only_wishes_are_played() -> None:
    room = _Room([WISH])
    room.album = False
    room.tape.follow("cave", 1)
    assert room.run() is None and not room.decks
    _wish(room)
    assert room.run() == WISH
    room.deck().state = "ended"
    assert room.run() is None and not room.tape.wishing


def test_without_network_it_tries_less_and_less_and_says_so_once() -> None:
    room = _Room()
    room.tape.follow("cave", 1)
    for _ in range(40):
        assert room.run(0.1, loaded="failed") is None
    assert len(room.tape.news()) == 1
    assert room.tape._failures < 6
    assert room.run(700) is not None
    room.level = 0
    assert room.run() is None


def test_without_the_programs_it_says_what_is_missing() -> None:
    room = _Room()
    room.tape = Tape(room, lambda: True, None)
    room.tape.follow("cave", 1)
    assert room.run() is None
    (note,) = room.tape.news()
    assert "mpv and yt-dlp" in note and "Generated MIDI" in note


def test_the_third_deletion_of_a_track_is_for_good() -> None:
    state = new_game(RULES)
    bad = playlists()["places"][0]
    for times in (1, 2, 3):
        board = SoundBoard({"sound": dict(SOUND_DEFAULTS)}, lambda _path: None)
        engine = GameEngine(state, RULES, BufferScreen(100, 30), sound=board)
        assert not shelf.is_gone(bad.piece)
        board.tape.playing = bad
        engine.handle_player_key("N")
        assert bad.name in state.messages[-1].text
        assert ("for good. It will never" in state.messages[-1].text) == (times == 3)
        assert bad not in {board.tape._choose("places") for _ in range(30)}
    assert shelf.is_gone(bad.piece)
    fresh = _Room().tape
    assert bad not in {fresh._choose("places") for _ in range(30)}


def test_the_ai_composes_only_for_generated_music() -> None:
    settings: dict[str, Any] = {"sound": dict(SOUND_DEFAULTS)}
    assert settings["sound"]["music_source"] == ALBUM
    board = SoundBoard(settings, lambda _path: None)
    engine = GameEngine(new_game(RULES), RULES, BufferScreen(100, 30), settings=settings,
                        sound=board)
    assert not engine._wants_new_music()
    assert "Generated MIDI" in engine._ask_for_music()
    assert board.loudness("stream") > 0 == board.loudness("midi")
    settings["sound"]["music_source"] = MIDI
    assert engine._wants_new_music()
    assert board.loudness("midi") > 0 == board.loudness("stream")
    board.tape._wishes = [WISH]
    assert board.loudness("stream") > 0 == board.loudness("midi"), "never both"


@pytest.mark.parametrize("raw", [None, "play", {}, {"do": "rm"}, {"do": "play"}, {"do": ["on"]},
                                 {"do": "play", "query": "\n\t"}])
def test_useless_orders_do_nothing(raw: Any) -> None:
    board = SoundBoard({"sound": dict(SOUND_DEFAULTS)}, lambda _path: None)
    asked: list[bool] = []
    assert "/music" in MusicDesk(board, lambda on: asked.append(on) or "").obey(raw)
    assert not asked and not board.tape.wishing


def test_orders_of_the_player_and_the_gm_reach_the_music() -> None:
    searched: list[tuple[str, int]] = []

    def _search(words: str, most: int) -> list[Track]:
        searched.append((words, most))
        return [WISH]

    board = SoundBoard({"sound": dict(SOUND_DEFAULTS)}, lambda _path: None,
                       streamer=Streamer(lambda _wake: _Deck(), _search))
    desk = MusicDesk(board, lambda on: f"switched {on}")
    for order in (lambda: desk.command(" play  Boards of\x1b Canada "),
                  lambda: desk.obey({"do": "mix", "query": "jungle 1994"})):
        board.tape._notes.clear()
        order()
        end = time.monotonic() + 5
        while not board.tape._notes and time.monotonic() < end:
            time.sleep(0.01)
    assert searched == [("Boards of Canada", 1), ("jungle 1994", 10)]
    assert board.tape.wishing
    desk.command("default")
    assert not board.tape.wishing
    assert desk.command("stop") == "switched False"


def test_finds_are_checked() -> None:
    text = (
        "abcdefghijk\t200.0\tGood \x1b[31mone\n"
        "--exec=evil\t10\tBad id\n"
        "bbbbbbbbbbb\t7200\tWhole album\n"
        "ccccccccccc\tNA\tLive now\n"
        "broken line\n"
    )
    assert read_finds(text, 5) == [Track("abcdefghijk", "Good [31mone")]
    assert read_finds("bbbbbbbbbbb\t7200\tWhole album\n", 1)[0].name == "Whole album"


def test_news_of_an_earlier_track_is_not_taken_for_the_current_one() -> None:
    deck = MpvDeck("/nowhere/mpv", "/nowhere/yt-dlp", lambda: None)
    deck.load(WISH)
    assert deck.state == "failed", "there is no such program"
    deck._state, deck._load = "loading", 2
    deck._hear({"event": "file-loaded"})
    assert deck.state == "loading"
    deck._hear({"request_id": 2, "error": "success", "data": {"playlist_entry_id": 2}})
    deck._hear({"event": "end-file", "reason": "error", "playlist_entry_id": 1})
    assert deck.state == "loading"
    deck._hear({"event": "file-loaded"})
    assert deck.state == "ready"
    deck._hear({"event": "end-file", "reason": "eof", "playlist_entry_id": 2})
    assert deck.state == "ended"
