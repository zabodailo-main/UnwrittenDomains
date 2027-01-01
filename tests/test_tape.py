"""The music from YouTube: which track is heard when. No test starts mpv or uses the network."""

from __future__ import annotations

import threading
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
        self.left = 300.0
        self.running = False
        self.volume = 0.0

    def load(self, track: Track, start: float = 0.0) -> None:
        assert not self.running, "a track that is heard is never cut"
        self.track, self.state, self.position, self.left = track, "loading", start, 300.0

    def play(self, volume: float) -> None:
        self.volume = volume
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
            self.fade()
            for deck in self.decks:
                if loaded and deck.state == "loading":
                    deck.state = loaded
        self.fade()
        assert sum(d.running for d in self.decks) <= 1, "never two tracks at once"
        return next((d.track for d in self.decks if d.running), None)

    def fade(self) -> list[list[float]]:
        """Step until nothing changes, and return how loud each deck was all the way."""
        heard = []
        for _ in range(500):
            wait = self.tape.step(self.now)
            heard.append([d.volume if d.running else 0.0 for d in self.decks])
            if wait is None or wait > 1:
                return heard
            self.now += wait
        raise AssertionError("the fade never ends")

    def deck(self) -> _Deck:
        return next(d for d in self.decks if d.running)


def _desk(board: SoundBoard, asked: list[Any]) -> MusicDesk:
    return MusicDesk(
        board, lambda on: asked.append(on) or "", lambda *order: asked.append(order) or ""
    )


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
    drums = room.decks[2]
    assert drums.running and drums.track in playlists()["fights"], "it begins at once"
    room.fade()
    room.tape.follow("cave", 4)
    room.tape.step(room.now)
    assert drums.running, "the enemy may only be around the corner"
    first = drums.track
    room.tape.follow("cave", 9)
    assert room.run() == cave
    drums.position = 200.0
    room.tape.follow("town", 20)
    room.run()
    room.tape.follow("town", 21, "fight")
    assert room.run() == first and drums.position == 200.0, "it goes on where it was"
    room.tape.next_tune()
    assert room.run() not in (first, None) and drums.running
    drums.left = 3.0
    second = drums.track
    assert room.run() != second and drums.running


def test_tracks_are_mixed_and_never_cut() -> None:
    room = _Room()
    room.tape.follow("cave", 1)
    cave = room.run()
    full = room.deck().volume

    def _mixed() -> None:
        heard = room.fade()
        assert sum(sum(v > 0 for v in now) == 2 for now in heard) > 20
        for before, after in zip(heard, heard[1:], strict=False):
            # mpv's volume is cubic.
            steps = [abs(a**3 - b**3) / full**3 for a, b in zip(before, after, strict=True)]
            assert max(steps) < 0.1
        assert sorted(heard[-1]) == [0, 0, full]

    room.tape.follow("cave", 2, "fight")
    _mixed()
    room.tape.follow("cave", 20)
    _mixed()
    for change in (lambda: room.tape.follow("town", 21), room.tape.next_tune,
                   lambda: setattr(room.deck(), "left", 14.0)):
        old = room.deck().track
        change()
        room.now += 5
        room.tape.step(room.now)
        assert room.deck().track == old, "it is heard until the next one is there"
        next(d for d in room.decks if d.state == "loading").state = "ready"
        _mixed()
        assert room.deck().track != old
    room.tape.follow("cave", 30)
    assert room.run() == cave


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
    assert "/music" in _desk(board, asked).obey(raw)
    assert not asked and not board.tape.wishing


def test_orders_of_the_player_and_the_gm_reach_the_music() -> None:
    searched: list[tuple[str, int]] = []

    def _search(words: str, most: int) -> list[Track]:
        searched.append((words, most))
        return [WISH]

    board = SoundBoard({"sound": dict(SOUND_DEFAULTS)}, lambda _path: None,
                       streamer=Streamer(lambda _wake: _Deck(), _search))
    desk = MusicDesk(board, lambda on: f"switched {on}", lambda when, words: f"{when}: {words}")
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
    assert desk.command("battle doom\tmetal") == "battle: doom metal"
    assert desk.obey({"do": "peace"}) == desk.command("peace default") == "peace: "


class _ChoiceRoom(_Room):
    """A room whose player has set words, with a YouTube that answers when ``found`` is called."""

    def __init__(self, **words: str) -> None:
        super().__init__()
        self.words = words
        self.videos: dict[str, list[Track]] = {}
        self.searched: list[str] = []
        self.gate = threading.Event()
        self.tape = Tape(self, lambda: self.album, Streamer(self._deck, self._search),
                         words=lambda kind: self.words.get(kind, ""))

    def _search(self, words: str, _most: int) -> list[Track]:
        self.searched.append(words)
        self.gate.wait(5)
        if words not in self.videos:
            raise OSError
        return self.videos[words]

    def found(self) -> None:
        before = len(self.tape._finds)
        self.gate.set()
        end = time.monotonic() + 5
        while len(self.tape._finds) == before and time.monotonic() < end:
            time.sleep(0.01)
        self.gate.clear()


CALM = [Track(f"calm{i:07}", f"Calm {i}") for i in range(3)]
METAL = [Track(f"metal{i:06}", f"Metal {i}") for i in range(3)]


def test_own_words_for_peace_and_battle_replace_the_usual_tracks() -> None:
    room = _ChoiceRoom(places="calm")
    room.videos = {"calm": CALM, "metal": METAL}
    room.tape.follow("cave", 1)
    assert room.run() is None, "it doesn't start with other music"
    room.found()
    calm = room.run()
    assert calm in CALM and room.decks[2].track in playlists()["fights"]
    room.words["fights"] = "metal"
    assert room.run() == calm
    room.found()
    room.run()
    assert room.decks[2].track in METAL
    room.tape.follow("cave", 2, "fight")
    assert room.run() in METAL
    room.words = {}
    assert room.run() is not None
    assert room.run() in playlists()["fights"]
    room.tape.follow("cave", 20)
    assert room.run() in playlists()["places"]
    assert room.searched == ["calm", "metal"] and not room.tape.news()


def test_a_tune_goes_on_while_new_words_are_searched() -> None:
    room = _ChoiceRoom()
    room.videos = {"calm": CALM}
    room.tape.follow("cave", 1)
    usual = room.run()
    room.words["places"] = "calm"
    assert room.run() == usual
    room.tape.follow("town", 2)
    assert room.run() in playlists()["places"], "a new place has music too"
    room.found()
    assert room.run() in CALM


@pytest.mark.parametrize("videos", [{}, {"calm": []}])
def test_without_finds_the_usual_music_is_played_and_it_says_so_once(
    videos: dict[str, list[Track]],
) -> None:
    room = _ChoiceRoom(places="calm")
    room.videos = videos
    room.tape.follow("cave", 1)
    room.run()
    room.found()
    usual = room.run()
    assert usual in playlists()["places"]
    (note,) = room.tape.news()
    assert '"calm"' in note and "usual" in note
    room.run(150)
    assert len(room.searched) == (1 if videos else 2), "only a search that failed is repeated"
    if not videos:
        room.videos = {"calm": CALM}
        room.found()
        assert room.run() in CALM and not room.tape.news()


def test_finds_are_checked() -> None:
    text = (
        "abcdefghijk\t200.0\tGood \x1b[31mone\n"
        "--exec=evil\t10\tBad id\n"
        "bbbbbbbbbbb\t7200\tWhole album\n"
        "ccccccccccc\tNA\tLive now\n"
        "broken line\n"
    )
    good, album = Track("abcdefghijk", "Good [31mone"), Track("bbbbbbbbbbb", "Whole album")
    assert read_finds(text, 5) == [good, album], "long ones are better than hardly any"
    more = "".join(f"{c * 11}\t200\tShort\n" for c in "de")
    assert album not in read_finds(text + more, 5) and len(read_finds(text + more, 5)) == 3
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


def test_a_deck_knows_when_its_track_ends() -> None:
    deck = MpvDeck("/nowhere/mpv", "/nowhere/yt-dlp", lambda: None)
    assert deck.left == float("inf")
    deck._from = 100.0
    deck._hear({"event": "property-change", "id": 1, "name": "duration", "data": 130.5})
    assert deck.left == 30.5
    deck._hear({"event": "property-change", "id": 1, "name": "duration"})
    assert deck.left == float("inf")
