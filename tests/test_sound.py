"""Tests for what is heard, when, and how it is switched off."""

from __future__ import annotations

import json
import math
import subprocess
import time
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIResponse
from udom.config import SOUND_DEFAULTS, load_settings, save_settings, settings_path
from udom.engine.cues import cue
from udom.engine.game import GameEngine, GameState, new_game
from udom.gen.fallback._common import spawn_entity_from_template
from udom.rules.client import InProcessRules
from udom.sound import shelf
from udom.sound.ai import SoundAI
from udom.sound.board import SoundBoard, system_player
from udom.sound.body import body_sounds, render_body
from udom.sound.folk import folk_sounds, render_folk
from udom.sound.library import (
    MADE_KEY,
    VOICES_KEY,
    Scene,
    event_sounds,
    event_takes,
    place_echo,
    place_names,
    place_sounds,
    scene_of,
    sound_choices,
    sound_in,
    voice_of,
)
from udom.sound.materials import material_names, material_of, material_recipe
from udom.sound.pages import render_reading
from udom.sound.scenery import FIRST_TURNS, PAUSE_TURNS, Scenery
from udom.sound.steps import render_walk
from udom.sound.struck import clean_struck, render_struck
from udom.sound.sync import SoundSync
from udom.sound.synth import NO_ECHO, RATE, clean_sound, clean_voice, render_sound, render_voice
from udom.sound.voices import CreatureVoices
from udom.ui.screen import BufferScreen
from udom.ui.views.sound import SoundMenu, run_sound_view

NEVER = (900.0, 900.0)
RDEF = InProcessRules().define()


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
        settings = {"sound": {**SOUND_DEFAULTS, "music_on": False, **sound}}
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
    board.look(state, RDEF)
    cue(other, "door")
    cue(state, "hit", foe)
    time.sleep(0.2)
    assert not player.peaks
    cue(state, "door")
    assert _soon(lambda: len(player.peaks) == 1)
    level = state.current_level()
    level.visible.add((foe.pos[1], foe.pos[2]))
    board.look(state, RDEF)
    assert _soon(lambda: len(player.peaks) == 2)
    board.look(state, RDEF)  # It has been heard already.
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
    board.look(new_game(InProcessRules()), RDEF)
    assert _soon(lambda: len(player.peaks) >= 6)
    assert max(player.peaks) < 32767 * 0.16  # At most half as loud, and never the same.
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
    board.look(new_game(InProcessRules()), RDEF)
    board._pause = (0.0, 0.01)
    board.scene = Scene("swamp", {"swamp": 1.0})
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
    save_settings({"sound": {"enabled": False, "volume": 99, "events": "x", "places": True,
                             "music_peace": " dark\n ambient ", "music_battle": 7}})
    assert load_settings()["sound"] == {
        **SOUND_DEFAULTS, "enabled": False, "volume": 10, "music_peace": "dark ambient"
    }


def test_v_opens_the_sound_screen_and_v_there_saves_only_the_switch(make_board: Make) -> None:
    board, _, settings = make_board()
    save_settings({"theme": "morrowind"})
    settings["theme"] = "changed but not saved"
    screen = BufferScreen(106, 30)
    rules = InProcessRules()
    engine = GameEngine(new_game(rules), rules, screen, settings=settings, sound=board)
    screen.push_keys("ESC")
    assert engine.handle_player_key("v") == 0
    assert board.on
    screen.push_keys("v", "ESC")
    engine.handle_player_key("v")
    assert not board.on
    saved = json.loads(settings_path().read_text())
    assert (saved["theme"], saved["sound"]["enabled"]) == ("morrowind", False)
    screen.push_keys("ENTER", "ESC")
    engine.handle_player_key("v")
    assert board.on


def test_sound_screen_changes_levels_and_asks_for_voices(make_board: Make) -> None:
    board, player, settings = make_board()
    asked: list[str] = []
    menu = SoundMenu(board, lambda: "built in", lambda: asked.append("ask") or "On its way.")
    screen = BufferScreen(80, 25)
    screen.push_keys("DOWN", "RIGHT", "UP", "UP", "ENTER", "UP", "ENTER", "ESC")
    run_sound_view(screen, settings, menu)
    assert load_settings()["sound"]["volume"] == 6
    assert load_settings()["sound"]["new_sounds"] is False
    assert asked == ["ask"]
    assert _soon(lambda: len(player.peaks) == 1)


def _pages(screen: BufferScreen) -> list[str]:
    """Return a list that gets every page the screen shows from now on."""
    seen: list[str] = []
    screen.refresh = lambda: seen.append(screen.render_text())  # type: ignore[method-assign]
    return seen


def test_s_on_the_sound_screen_saves_and_says_whether_it_worked(
    make_board: Make, tmp_path: Path
) -> None:
    board, _, settings = make_board()
    settings["sound"]["volume"] = 9
    (tmp_path / "file").write_text("")
    for path, answer in ((None, "Saved."), (tmp_path / "file" / "x.json", "could not be written")):
        screen = BufferScreen(80, 25)
        screen.push_keys("s", "ESC")
        seen = _pages(screen)
        run_sound_view(screen, settings, SoundMenu(board, str, str), path=path)
        assert "[s] save" in seen[0] and "[ESC] back" in seen[0]
        assert answer not in seen[0] and answer in seen[-1]
    assert load_settings()["sound"]["volume"] == 9


def test_sound_screen_sets_the_music_for_battle(make_board: Make) -> None:
    board, _, settings = make_board()
    screen = BufferScreen(80, 25)
    row = ["DOWN"] * 4

    def _type(*keys: str) -> str:
        screen.push_keys(*row, "ENTER", *keys, "ESC")
        run_sound_view(screen, settings, SoundMenu(board, str, str), start="music")
        assert settings["sound"]["music_peace"] == ""
        return str(load_settings()["sound"]["music_battle"])

    assert _type(*"doom", "ENTER") == "doom"
    assert _type(*" metal", "ENTER") == "doom metal"
    assert _type("x", "BACKSPACE", "BACKSPACE", "ESC") == "doom metal"
    assert _type(*["BACKSPACE"] * 10, "ENTER") == ""


class _Provider:
    def __init__(self, data: Any) -> None:
        self.data = data
        self.calls = 0

    async def generate(self, req: Any) -> AIResponse:
        self.calls += 1
        self.last = req
        return AIResponse(
            data=self.data, raw="", model="m", latency_s=0.0, usage={"total_tokens": 1200}
        )


def test_only_worlds_that_want_voices_ask_the_ai() -> None:
    rules = InProcessRules()
    first, second = rules.define()["monster_templates"][:2]
    voice = {"id": first["id"].upper(), "pitch": [111, 99], "len": 0.5}
    provider = _Provider({"voices": [voice, {"id": second["id"], "pitch": "?"}]})
    state = new_game(InProcessRules())
    state.offline_mode = False
    state.world_concept = {}
    ai = SoundAI(provider)
    job = CreatureVoices(ai)
    job.ensure_started(state, rules)
    assert provider.calls == 0  # An old world keeps the built-in voices.

    job.request(state, rules)
    assert ai.thread is not None
    ai.thread.join(5)
    assert job.collect(state)
    assert voice_of(state, first["id"], first["name"])["pitch"] == [111, 99]
    told = f"Added a new creature voice, stored as: {first['name']}."
    assert state.messages[-1].text == told
    assert state.world_concept[VOICES_KEY][second["id"]] == {}
    CreatureVoices(SoundAI(provider)).ensure_started(state, rules)
    assert provider.calls == 1  # Creatures without an answer aren't asked for again.


def _hall(tiles: dict[tuple[int, int], str], size: int = 21, floor: str = "grass") -> GameState:
    """A map of one kind of floor, with ``tiles`` placed relative to the hero in its middle."""
    state = new_game(InProcessRules())
    level, mid = state.current_level(), size // 2
    for y in range(level.height):
        for x in range(level.width):
            level.set_tile(x, y, floor)
    state.player().pos = (level.id, mid, mid)
    for (dx, dy), tile in tiles.items():
        level.set_tile(mid + dx, mid + dy, tile)
    return state


def _ring(dist: int, tile: str) -> dict[tuple[int, int], str]:
    span = range(-dist, dist + 1)
    return {(x, y): tile for x in span for y in span if max(abs(x), abs(y)) == dist}


def test_near_walls_answer_soon_and_open_places_softly() -> None:
    echoes = {}
    for name, tiles in (("small", _ring(2, "wall")), ("large", _ring(8, "wall")), ("open", {})):
        state = _hall(tiles, floor="floor")
        state.current_level().kind = "dungeon"
        echoes[name] = scene_of(state, RDEF).echo
    assert echoes["small"][0] < echoes["large"][0]
    assert echoes["open"][2] < echoes["small"][2] / 2
    meadow = _hall(_ring(2, "wall"))
    meadow.current_level().kind = "overworld_chunk"
    assert scene_of(meadow, RDEF).echo == NO_ECHO


def test_neighboring_lands_are_heard_by_their_share() -> None:
    state = _hall({(x, y): "water" for x in (5, 6, 7) for y in range(-7, 8)})
    state.current_level().kind = "overworld_chunk"
    lands = scene_of(state, RDEF).lands
    assert set(lands) in ({"shore", "field"}, {"shore", "steppe"})
    assert abs(sum(lands.values()) - 1) < 1e-9 and 0.1 < lands["shore"] < 0.6


def test_machines_are_only_heard_in_worlds_that_have_them() -> None:
    for place in place_names():
        old = sound_choices(Scene(place, {place: 1.0}), place)
        new = sound_choices(Scene(place, {place: 1.0}, era="scifi"), place)
        assert len(old) >= 5, "Fewer would repeat too soon"
        assert set(old) < set(new) or set(old) == set(new)
        assert not any("technological" in place_sounds(place)[n]["flavors"] for n in old)
    grim = sound_choices(Scene("shrine", {"shrine": 1.0}, liked=("eerie",)), "shrine")
    assert grim["holy shimmer"] > grim["wind chimes"]


def test_the_gm_adds_sounds_now_and_then_and_their_cost_is_counted_apart() -> None:
    drip = {"name": "slow drip", "flavors": ["eerie"], "pitch": [900, 600], "len": 0.1}
    provider = _Provider({"sounds": [drip, {"name": "broken", "pitch": []}, "nonsense"]})
    budget = BudgetManager()
    ai = SoundAI(provider, budget)
    job = Scenery(ai)
    state = new_game(InProcessRules())
    state.offline_mode = False

    def _look(turns: int) -> int:
        state.turn += turns
        job.ensure_started(state, scene_of(state, RDEF))
        if ai.thread is not None:
            ai.thread.join(5)
        job.collect(state)
        return provider.calls

    assert _look(0) == 0
    assert _look(FIRST_TURNS) == 1
    assert _look(PAUSE_TURNS - 1) == 1
    assert _look(1) == 2
    scene = scene_of(state, RDEF)
    assert "Walls:" in provider.last.prompt and "slow drip" in provider.last.prompt
    assert list(state.world_concept[MADE_KEY][scene.place]) == ["slow drip"]
    told = f"Added a new sound for the place {scene.place}, stored as: slow drip."
    assert state.messages[-1].text == told
    assert "slow drip" in sound_choices(scene, scene.place)
    assert sound_in(scene, scene.place, "slow drip")["pitch"] == [900, 600]
    assert (budget.used["sound"], budget.tokens["sound"], budget.used["content"]) == (2, 2400, 0)
    assert ai.usage() == "2 of 60 calls, 2,400 tokens"

    budget.caps["sound"] = 2
    assert _look(PAUSE_TURNS) == 2, "The limit of the sounds is their own"


def test_a_wild_sound_of_a_place_is_tamed() -> None:
    assert clean_sound({"len": 1}) is None and clean_sound("wind") is None
    wild = {"pitch": [1e9, 0], "len": 99, "repeat": 1e6, "width": 0, "trem": [1e9, 5], "gap": -1}
    sound = clean_sound(wild)
    assert sound is not None
    samples = render_sound(sound, echo=(0.4, 0.5, 0.4))
    assert len(samples) < RATE * 14
    assert all(abs(v) <= 1 for v in samples)


def test_older_settings_give_the_sounds_the_model_that_made_the_voices() -> None:
    save_settings({"roles": {"autopilot": {}, "content": {"model": "gemini-4-neon-low"}}})
    assert load_settings()["roles"]["sound"]["model"] == "gemini-4-neon-low"


@pytest.mark.parametrize(
    ("name", "tags", "material"),
    [
        ("Leather-Wrapped Iron Sword", ["weapon"], "blade"),
        ("Glass Longsword", ["weapon"], "glass"),
        ("Bonemold Fletcher's Dirk", ["weapon"], "bone"),
        ("Steel-Toe Combat Boots", ["armor"], "leather"),
        ("Dwemer Boots", ["armor"], "metal"),
        ("Singing Ashwood Longbow", ["ranged", "weapon"], "wood"),
        ("Ash-Stalker Cuirass", ["armor"], "metal"),
        ("Coil-Spring Launcher", ["ranged", "weapon"], "metal"),
        ("Ring of Stone Skin", ["jewelry"], "metal"),
        ("Scroll of Iron Skin", ["consumable"], "paper"),
        ("Tin-Varnish Draught", ["buff", "consumable"], "bottle"),
        ("Purified Water Can", ["consumable", "drink"], "metal"),
        ("Trueflame", ["fire", "weapon"], "blade"),
    ],
)
def test_a_name_tells_the_material(name: str, tags: list[str], material: str) -> None:
    assert material_of(name, "", tags)[0] == material


def _ring_s(samples: list[float]) -> float:
    """Return when a sound has faded to a tenth of its peak for good."""
    top = max(map(abs, samples))
    return max(i for i, x in enumerate(samples) if abs(x) > top / 10) / RATE


def test_every_take_sounds_different_but_metal_rings_and_wood_does_not() -> None:
    takes = {
        m: [render_struck(material_recipe(m), seed=n) for n in range(8)] for m in material_names()
    }
    for made in takes.values():
        assert len({tuple(t) for t in made}) == len(made)
        assert all(0.05 < max(map(abs, t)) <= 0.9 for t in made)
    # A single blow, because several of them would blur the comparison.
    once = {"knocks": [1, 1], "drag_chance": 0}
    ring = {
        m: [_ring_s(render_struck({**material_recipe(m), **once}, seed=n)) for n in range(8)]
        for m in ("blade", "metal", "wood", "stone")
    }
    assert min(ring["blade"]) > max(ring["wood"]) > max(ring["stone"])
    assert sum(ring["metal"]) > 1.5 * sum(ring["wood"])


def test_a_thing_taken_sounds_close_even_between_walls(
    make_board: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard: list[dict[str, Any]] = []
    takes: list[dict[str, Any]] = []

    def _render(recipe: Any, **how: Any) -> list[float]:
        heard.append({"recipe": recipe, **how})
        return [0.1] * 50

    monkeypatch.setattr("udom.sound.board.render_struck", _render)
    for floor, walls in (("floor", _ring(3, "wall")), ("grass", {})):
        heard.clear()
        board, _, _ = make_board()
        state = _hall(walls, floor=floor)
        state.current_level().kind = "dungeon" if walls else "overworld_chunk"
        board.look(state, RDEF)
        sword = state.entities.create(
            "item", "Iron Sword", "/", "white", pos=None, template_id="sword", tags=["weapon"]
        )
        cue(state, "pickup", sword)
        assert _soon(lambda: bool(heard))
        board.close()
        takes += heard
    inside, outside = takes
    assert inside["recipe"] == material_recipe("blade")
    assert inside["hard"] and 0 < inside["echo"][0] <= 0.03 and inside["echo"][2] <= 0.12
    assert not outside["hard"] and outside["echo"] == NO_ECHO
    assert inside["seed"] != outside["seed"]


@pytest.mark.parametrize("take", range(4))
@pytest.mark.parametrize("event", ["level_up", "quest_done", "unique"])
def test_the_echo_of_a_triumph_is_long_and_gets_thinner(event: str, take: int) -> None:
    recipe = event_takes(event)[take]
    samples = render_sound(recipe)
    gap = int(RATE * recipe["delay"][0])

    def _brightness(part: list[float]) -> float:
        steps = sum((b - a) ** 2 for a, b in zip(part, part[1:], strict=False))
        return steps / sum(x * x for x in part)

    melody = render_sound({k: v for k, v in recipe.items() if k != "delay"})
    first = math.ceil(len(melody) / gap)
    parts = [samples[k * gap : (k + 1) * gap] for k in range(first, first + 5)]
    loud = [math.sqrt(sum(x * x for x in p) / len(p)) for p in parts]
    assert loud == sorted(loud, reverse=True) and loud[-1] > 0.002
    assert _brightness(parts[-1]) > 1.3 * _brightness(parts[0])


@pytest.mark.parametrize(
    ("name", "tags", "eerie"),
    [
        ("Thistle Sprite", ["ranged", "spirit"], True),
        ("Pale Ghost", ["undead"], True),
        ("Skeleton", ["undead"], False),
        ("Shadeleaf Boar", ["beast"], False),
    ],
)
def test_eerie_creatures_have_a_long_echo(name: str, tags: list[str], eerie: bool) -> None:
    state = new_game(InProcessRules())
    # A voice by the AI gets the echo too.
    state.world_concept = {"voices": {"x": {"pitch": [300, 200], "len": 0.5}}}
    samples = render_voice(voice_of(state, "x", name, tags))
    assert (len(samples) > 3 * RATE) == eerie
    assert max(map(abs, samples)) <= 1


def _rms(part: list[float]) -> float:
    return math.sqrt(sum(x * x for x in part) / len(part))


def test_every_event_has_unlike_sounds_of_similar_loudness() -> None:
    for name in event_sounds():
        takes = [render_sound(t) for t in event_takes(name)]
        assert len(takes) >= 4, name
        assert len({tuple(t) for t in takes}) == len(takes), name
        loud = [_rms(t) for t in takes]
        assert max(loud) < 2 * min(loud), name


def test_sounds_are_dealt_like_cards(make_board: Make) -> None:
    board, _, _ = make_board()
    dealt = [board._deal("door", range(4)) for _ in range(80)]
    assert all(a != b for a, b in zip(dealt, dealt[1:], strict=False))
    assert set(dealt[:4]) == set(range(4))
    assert all(set(dealt[k : k + 7]) == set(range(4)) for k in range(len(dealt) - 7))
    assert [board._deal("one", ["only"]) for _ in range(3)] == ["only"] * 3


@pytest.mark.parametrize(("way", "brighter"), [("stairs_down", False), ("stairs_up", True)])
def test_stairs_take_their_time_and_lead_into_the_dark_or_the_light(
    way: str, brighter: bool
) -> None:
    for seed in range(1, 9):
        samples = render_walk(way, seed=seed, first=seed % 4)
        assert 1.8 < len(samples) / RATE < 4
        third = len(samples) // 3

        def _brightness(part: list[float]) -> float:
            steps = sum((b - a) ** 2 for a, b in zip(part, part[1:], strict=False))
            return steps / sum(x * x for x in part)

        first, last = _brightness(samples[:third]), _brightness(samples[-third:])
        assert (last > first) == brighter


def test_stairs_keep_their_sound_in_both_directions(
    make_board: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    from udom.engine.actions import ascend_or_leave, descend_or_enter
    from udom.engine.level import provide_location_level
    from udom.sound import board as module

    walks: list[tuple[str, int, int]] = []

    def _render(name: str, *, echo: Any, seed: int, first: int) -> list[float]:
        walks.append((name, seed, first))
        return [0.0] * 10

    monkeypatch.setattr(module, "render_walk", _render)
    board, _, _ = make_board()
    rules = InProcessRules()
    state = new_game(rules)
    board.look(state, rules.define())
    hero, surface = state.player(), state.current_level()
    way = next(ex for ex in surface.exits if ex.get("loc_kind") == "dungeon")
    hero.pos = (surface.id, *way["pos"])
    for trip in range(2):
        down = descend_or_enter(state, hero.id, rules, level_provider=provide_location_level)
        assert down.transitioned
        assert _soon(lambda trip=trip: len(walks) == 2 * trip + 1)
        assert ascend_or_leave(state, hero.id, rules).transitioned
        assert _soon(lambda trip=trip: len(walks) == 2 * trip + 2)
    assert [name for name, _, _ in walks] == ["stairs_down", "stairs_up"] * 2
    assert len({seed for _, seed, _ in walks}) == 1
    assert {first for _, _, first in walks} == {0, 1, 2, 3}


@pytest.mark.parametrize("kind", ["book", "scroll"])
def test_reading_takes_its_time(kind: str) -> None:
    takes = [render_reading(kind, seed=seed, first=seed % 4) for seed in range(1, 7)]
    assert all(2 < len(t) / RATE < 4.5 and max(map(abs, t)) <= 0.9 for t in takes)
    assert render_reading(kind, seed=1, first=1) == takes[0]


def test_every_title_has_its_own_pages(
    make_board: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[tuple[str, int, int]] = []

    def _render(kind: str, *, echo: Any, seed: int, first: int) -> list[float]:
        read.append((kind, seed, first))
        return [0.1] * 50

    monkeypatch.setattr("udom.sound.board.render_reading", _render)
    board, _, _ = make_board()
    state = _hall({})
    board.look(state, RDEF)
    for name, tags in (("Scroll of Fire", ["scroll"]), ("Old Bestiary", ["book"])):
        for _ in range(4):
            item = state.entities.create("item", name, "?", "white", pos=None, tags=tags)
            count = len(read)
            cue(state, "read", item)
            assert _soon(lambda count=count: len(read) == count + 1)
    assert [kind for kind, _, _ in read] == ["scroll"] * 4 + ["book"] * 4
    assert len({seed for _, seed, _ in read[:4]}) == 1 and read[0][1] != read[4][1]
    assert {first for _, _, first in read[:4]} == {0, 1, 2, 3}


def test_creatures_and_stairs_are_heard_and_sound_different_each_time(make_board: Make) -> None:
    board, player, _ = make_board()
    said: list[bytes] = []
    for n in range(4):
        board.sample_voice(0)
        assert _soon(lambda n=n: len(player.peaks) == n + 1)
        said = [bytes(sound) for sound in board._cache.values()]
    assert len(set(said)) == 4
    board.event("stairs_down")
    assert _soon(lambda: len(player.peaks) == 5)


def test_fading_echoes_leave_room_for_other_sounds(make_board: Make) -> None:
    board, _, _ = make_board()

    class _Endless:
        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            pass

    old = time.monotonic() - 3
    board._playing += [("creatures", _Endless(), Path("none.wav"), old) for _ in range(5)]
    assert not board._is_crowded()
    board._playing += [
        ("creatures", _Endless(), Path("none.wav"), time.monotonic()) for _ in range(4)
    ]
    assert board._is_crowded()


@pytest.mark.parametrize("unique", [True, False])
def test_only_a_unique_item_gets_a_fanfare(
    make_board: Make, monkeypatch: pytest.MonkeyPatch, unique: bool
) -> None:
    board, _, _ = make_board()
    state = _hall({})
    board.look(state, RDEF)
    played: list[str] = []
    monkeypatch.setattr(board, "event", lambda name, *_: played.append(name))
    monkeypatch.setattr(board, "material", lambda *_, **__: played.append("material"))
    sword = state.entities.create(
        "item", "Dawnbreaker", "/", "white", pos=None, tags=["weapon"], state={"unique": unique}
    )
    cue(state, "pickup", sword)
    assert played == (["material", "unique"] if unique else ["material"])


def test_wild_materials_are_tamed_and_useless_ones_refused() -> None:
    wild = {"hz": [1e9, -5], "modes": [1] * 99, "ring": [99, 99], "knocks": [1e6, 1e6]}
    recipe = clean_struck({**wild, "level": 50, "rustles": [1e9, 1e9], "rustle_hz": [500, 900]})
    assert recipe is not None
    assert len(render_struck(recipe)) < RATE and max(map(abs, render_struck(recipe))) <= 1
    for raw in (None, 3, {}, {"hz": [100, 200]}, {"hz": "loud", "ring": [1, 2]}):
        assert clean_struck(raw) is None


DRIP = {"pitch": [900], "len": 0.1}


def test_machines_share_sounds_and_lose_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)

    def _at(machine: str) -> SoundSync:
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / machine))
        return SoundSync(shelf.folder(), str(remote))

    sync = _at("a")
    shelf.add("run_1", {"sounds": {"cave": {"drip": DRIP}}})
    material = {"words": ["Moonsilk"], "recipe": material_recipe("cloth")}
    shelf.write_pack(shelf.folder() / "packs" / "own.json", {"materials": {"moonsilk": material}})
    sync.run()
    assert sync.status == "up to date"

    sync = _at("b")  # It has played the same game, and a file that can't be read.
    shelf.add("run_1", {"sounds": {"cave": {"tiny wings": DRIP}}})
    (shelf.folder() / "packs" / "bad.json").write_text("{", encoding="utf-8")
    sync.run()
    assert sync.status == "up to date"
    assert set(shelf.sounds("cave")) == {"drip", "tiny wings"}
    assert material_of("Moonsilk Robe", "", ["armor"])[0] == "moonsilk"
    assert "tiny wings" in sound_choices(Scene("cave", {"cave": 1.0}), "cave")

    sync = _at("a")
    sync.run()
    assert set(shelf.sounds("cave")) == {"drip", "tiny wings"}


def test_without_permission_nothing_is_uploaded(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    shelf.add("run_1", {"sounds": {"cave": {"drip": DRIP}}})
    SoundSync(shelf.folder(), str(remote), share=False).run()
    refs = subprocess.run(
        ["git", f"--git-dir={remote}", "for-each-ref"], capture_output=True, text=True, check=True
    )
    assert not refs.stdout


def _needy(state: GameState, **left: float) -> None:
    state.player().state["needs"] = {"food": 100.0, "water": 100.0, "sleep": 100.0, **left}


def test_the_body_complains_more_often_the_worse_it_gets(
    make_board: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("udom.sound.board._BODY_PAUSE_S", 0.0)
    heard: list[str] = []
    monkeypatch.setattr(SoundBoard, "body", lambda self, name, urge=0.5: heard.append(name))

    def _hear(turns: int = 600, **left: float) -> list[str]:
        heard.clear()
        board, _, _ = make_board()
        state = _hall({})
        _needy(state, **left)
        for state.turn in range(turns):
            board.look(state, RDEF)
        board.close()
        return list(heard)

    assert _hear(sleep=31, food=31, water=31) == []
    tired, exhausted = _hear(sleep=29), _hear(sleep=1)
    assert set(tired + exhausted) == {"yawn"}
    assert len(exhausted) > 2 * len(tired) > 0
    assert set(_hear(food=5)) == {"stomach"}
    assert "cough" not in _hear(water=25)
    assert {"cough", "rasp"} & set(_hear(water=0)) and "smack" not in heard


def test_nobody_yawns_asleep_or_at_an_enemy(
    make_board: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("udom.sound.board._BODY_PAUSE_S", 0.0)
    heard: list[str] = []
    monkeypatch.setattr(SoundBoard, "body", lambda self, name, urge=0.5: heard.append(name))
    board, _, _ = make_board()
    state = _hall({})
    for state.turn in range(1, 50):
        _needy(state, sleep=state.turn / 2)
        board.look(state, RDEF)
    heard.clear()  # The first look can't know that the hero sleeps.
    for state.turn in range(50, 58):
        _needy(state, sleep=state.turn / 2)
        board.look(state, RDEF)
    assert heard == []
    foe = _hidden_foe(state)
    state.current_level().visible.add(foe.pos[1:])
    _needy(state, sleep=5)
    for state.turn in range(60, 160):
        board.look(state, RDEF)
    assert heard == []
    state.current_level().visible.discard(foe.pos[1:])
    for state.turn in range(160, 260):
        board.look(state, RDEF)
    assert "yawn" in heard


def test_every_sound_of_the_body_is_a_new_one() -> None:
    for name in body_sounds():
        takes = [render_body(name, seed=n) for n in range(6)]
        assert len({tuple(t) for t in takes}) == len(takes)
        assert all(0.1 < max(map(abs, t)) <= 0.9 for t in takes)
    assert len(render_body("yawn", urge=1, seed=1)) > len(render_body("yawn", urge=0, seed=1))


def test_only_old_towns_with_people_have_cattle_and_murmur() -> None:
    state = _hall({}, floor="floor")
    level = state.current_level()
    level.kind, level.name = "town", "Capital"
    state.world_concept = {"tech_era": "medieval"}
    for who in list(state.entities.actors_on(level.id)):
        if who.faction == "peaceful":
            who.pos = None
    folk = set(folk_sounds("city"))
    assert not folk & set(sound_choices(scene_of(state, RDEF), "city"))  # Nobody lives here.

    x, y = state.player().pos[1:]
    state.entities.create("actor", "Ada", "t", "cyan", pos=(level.id, x + 1, y), faction="peaceful")
    for era, heard in (("medieval", True), ("ancient", True), ("scifi", False)):
        state.world_concept = {"tech_era": era}
        scene = scene_of(state, RDEF)
        assert scene.place == "city"
        assert folk.issubset(sound_choices(scene, "city")) is heard
    state.world_concept = {"tech_era": "medieval"}
    level.kind = "dungeon"
    assert not scene_of(state, RDEF).folk


def test_every_cow_and_every_talk_is_a_new_one(
    make_board: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    for recipe in folk_sounds("town").values():
        takes = [render_folk(recipe, seed=n, lowpass=(350, 9)) for n in range(3)]
        assert len({tuple(t) for t in takes}) == len(takes)
        assert all(0.05 < max(map(abs, t)) <= 0.9 and len(t) < 8 * RATE for t in takes)
    # The place plays them with their own synth.
    monkeypatch.setattr("udom.sound.board.sound_choices", lambda scene, place: {"cow": 1.0})
    board, player, _ = make_board(pause=(0.0, 0.01))
    board.scene = Scene("town", {"town": 1.0}, folk=True)
    board.settle()
    assert _soon(lambda: len(player.peaks) >= 2)
    assert board.available
