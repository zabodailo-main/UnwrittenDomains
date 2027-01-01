"""Tests for reusing pictures from earlier worlds."""

from __future__ import annotations

import base64
import json
import threading
import time
import zlib
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from udom.ai.cli_backend import ImageResult
from udom.ai.provider import AIRequest, AIResponse
from udom.engine.game import GameState, new_game
from udom.gen.fallback._common import spawn_entity_from_template
from udom.gm import illustrator as illustrator_mod
from udom.gm.illustrator import Illustrator, grave_env_info, plan_sheet
from udom.gm.picture_files import MAX_PER_NAME, folder_for, subject_key
from udom.gm.picture_library import PictureLibrary, catalog
from udom.rules.client import InProcessRules
from udom.ui.art import _pixels, art_id, dominant_colors
from udom.ui.art_bend import bend_art
from udom.ui.screen import BufferScreen
from udom.ui.views.gm_chat import run_gm_chat

RULES = InProcessRules()
RDEF = RULES.define()
RGB = {
    "red": (200, 20, 20), "brown": (140, 80, 30), "green": (30, 180, 40), "blue": (40, 60, 220),
    "white": (230, 230, 230), "grey": (110, 110, 110), "yellow": (220, 200, 30),
    "cyan": (30, 200, 210), "magenta": (200, 30, 200),
}


def _thumb(color: str, size: int = 8) -> dict[str, Any]:
    raw = bytes(RGB[color]) * (size * size)
    return {"w": size, "h": size, "pixel_aspect": 1, "rgb": base64.b64encode(raw).decode()}


def _unique(name: str, color: str) -> dict[str, Any]:
    thumb = _thumb(color)
    mark = zlib.crc32(name.encode()).to_bytes(4, "big")[1:]
    raw = mark + base64.b64decode(thumb["rgb"])[3:]
    return {**thumb, "rgb": base64.b64encode(raw).decode()}


def _world(folder: Path, run: str, pictures: dict[str, tuple[str, str, str]]) -> Path:
    """Write a past game's gallery, in the format of older versions.

    ``pictures`` is ``{name: (group, type, color)}``. The size makes every picture unique.
    """
    path = folder / f"{run}.json"
    data = {
        "seed": 1,
        "pictures": {k: _unique(k, c) for k, (_, _, c) in pictures.items()},
        "about": {
            k: {"name": k.title(), "group": g, "type": t, "tags": []}
            for k, (g, t, _) in pictures.items()
        },
    }
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class _Provider:
    def __init__(self, result: ImageResult | None = None) -> None:
        self.result = result or ImageResult(None, "timeout")
        self.prompts: list[str] = []

    def generate_image(self, prompt: str, *, cancel_event: threading.Event) -> ImageResult:
        self.prompts.append(prompt)
        return self.result


def _state(*, seed: int = 3, offline: bool = False) -> GameState:
    return new_game(RULES, seed=seed, offline_mode=offline)


def _last(state: GameState) -> str:
    return str(state.gm_chat_history[-1]["text"])


def _finish(art: Illustrator, state: GameState) -> bool:
    deadline = time.monotonic() + 10
    while art.pending and time.monotonic() < deadline:
        if art.collect(state):
            return True
        time.sleep(0.01)
    return False


def test_colors_are_named_like_the_templates() -> None:
    assert {c: dominant_colors(_thumb(c)) for c in RGB} == {c: [c] for c in RGB}
    assert dominant_colors({"w": 1, "h": 1, "rgb": "?"}) == []


def test_same_type_and_color_is_reused_instead_of_drawn(tmp_path: Path) -> None:
    _world(
        tmp_path,
        "run_old",
        {
            "rust hog": ("creature", "beast", "brown"),
            "tin guard": ("creature", "machine", "brown"),
            "frost hog": ("creature", "beast", "blue"),
            "tar boots": ("item", "footwear", "brown"),
        },
    )
    provider, state = _Provider(), _state()
    art = Illustrator(provider, gallery_dir=tmp_path)
    art.request(state, RDEF, "Cave Rat: a brown rat")
    assert _last(state) == "Illustration: Cave Rat (library: Rust Hog)"
    assert art.illustrate_mentions(state, RDEF, "You see Travel Boots.") == ["travel boots"]
    assert provider.prompts == []

    # The choice survives a restart, even when the library has grown since.
    _world(tmp_path, "run_new", {"mud ox": ("creature", "beast", "brown")})
    again = Illustrator(provider, gallery_dir=tmp_path)
    again.request(state, RDEF, "Cave Rat")
    assert _last(state) == "Illustration: Cave Rat (library: Rust Hog)"

    # The world's other brown beast gets another picture. A wrong color is drawn anew.
    again.request(state, RDEF, "Ash Hound")
    assert _last(state) == "Illustration: Ash Hound (library: Mud Ox)"
    again.request(state, RDEF, "Pale Wolf")
    assert again.pending and len(provider.prompts) == 1


@pytest.mark.parametrize("offline", [True, False])
def test_without_drawing_the_type_alone_is_enough(tmp_path: Path, offline: bool) -> None:
    _world(
        tmp_path,
        "run_old",
        {"frost hog": ("creature", "beast", "blue"), "sun gate": ("other", "", "yellow")},
    )
    provider = _Provider(ImageResult(None, "refused", quota_reset_s=600))
    art, state = Illustrator(None if offline else provider, gallery_dir=tmp_path), _state(
        offline=offline
    )
    art.request(state, RDEF, "Cave Rat")
    if not offline:
        # The refused drawing is replaced by the closest picture there is.
        assert _finish(art, state)
        assert "Drawing is paused" in str(state.gm_chat_history[-3]["text"])
        assert "on the web instead" in str(state.gm_chat_history.pop()["text"])
    assert _last(state) == "Illustration: Cave Rat (library: Frost Hog)"
    art.request(state, RDEF, "an old gate")
    if not offline:
        assert "only the closest picture" in str(state.gm_chat_history.pop()["text"])
    assert _last(state).endswith("(library: Sun Gate)")

    # Nothing fits: the player is told why and, if online, gets a web prompt.
    # A picture the GM offered is just skipped.
    shown = len(state.gm_chat_history)
    art.request(state, RDEF, "Iron Helm", explain=False)
    assert len(state.gm_chat_history) == shown
    art.request(state, RDEF, "Iron Helm")
    assert len(state.gm_chat_history) == shown + (1 if offline else 2)
    assert "art" not in state.gm_chat_history[-1]


def test_a_world_covered_by_the_library_needs_no_sheet(tmp_path: Path) -> None:
    world = {f"old {k}": (w["group"], w["type"], w["color"]) for k, w in catalog(RDEF).items()}
    _world(tmp_path / "full", "run_old", world)
    provider, state = _Provider(), _state()
    art = Illustrator(provider, gallery_dir=tmp_path / "full")
    assert not art.start_library(RDEF, {}) and provider.prompts == []
    art.collect(state)
    assert "reuses pictures from earlier games" in _last(state)

    half = dict(list(world.items())[::2])
    _world(tmp_path / "half", "run_old", half)
    assert Illustrator(provider, gallery_dir=tmp_path / "half").start_library(RDEF, {})


def test_no_picture_is_ever_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        illustrator_mod, "slice_sheet", lambda data, *_: [_thumb("red" if data else "blue")]
    )
    state, provider = _state(), _Provider(ImageResult(b"1"))
    path = tmp_path / f"{state.run_id}.json"
    foreign = {"seed": state.seed + 1, "pictures": {"moon": _thumb("white")}}
    path.write_text(json.dumps(foreign), encoding="utf-8")

    art = Illustrator(provider, gallery_dir=tmp_path)
    art.request(state, RDEF, "Cave Rat")
    assert _finish(art, state)
    provider.result = ImageResult(b"")
    art.request(state, RDEF, "Cave Rat", fresh=True)
    assert _finish(art, state)

    ids = {c: art_id(_thumb(c)) for c in ("red", "blue", "white")}
    saved = json.loads(path.read_text(encoding="utf-8"))["pictures"]
    assert saved == {"cave rat~1": ids["red"], "cave rat": ids["blue"]}
    other = json.loads(path.with_stem(f"{path.stem}_1").read_text(encoding="utf-8"))
    assert other["pictures"] == {"moon": ids["white"]}
    found = {(p.name, p.type) for p in PictureLibrary(tmp_path).pictures()}
    assert found == {("Cave Rat", "beast"), ("moon", "")}


def test_old_galleries_get_their_types_from_the_saved_world(tmp_path: Path) -> None:
    from udom.config import data_dir, saves_dir

    gallery = data_dir() / "gallery"
    gallery.mkdir(parents=True)
    rules = saves_dir() / "run_7" / "rules" / "v1"
    rules.mkdir(parents=True)
    look = {"name": "Tin Warden", "desc": "tin", "color": "grey", "glyph": "W", "kind": "machine"}
    (rules / "content.json").write_text(json.dumps({"monsters": {"cave_rat": look}}))
    file = gallery / "run_7.json"
    file.write_text(json.dumps({"seed": 7, "pictures": {"tin warden": _thumb("grey")}}))
    (gallery / "broken.json").write_text("{")

    for _ in range(2):  # The second pass reads the index.
        (pic,) = PictureLibrary(gallery).pictures()
        assert (pic.group, pic.type, pic.colors) == ("creature", "machine", {"grey"})
        assert pic.path == "machines/tin_warden-grey_0.webp"
        assert art_id(PictureLibrary(gallery).thumb(pic.id)) == art_id(_thumb("grey"))
    assert json.loads(file.read_text())["pictures"] == {"tin warden": pic.id}


def test_graves_come_from_the_library_too(tmp_path: Path) -> None:
    state, provider = _state(), _Provider()
    env_key = grave_env_info(state, RDEF)[0]
    colors = {f"grave:{env_key}:0": "red", "grave:town_a_b:0": "blue", "grave:cave_c_d:3": "green"}
    _world(tmp_path, "run_old", {key: ("other", "", color) for key, color in colors.items()})
    art = Illustrator(provider, gallery_dir=tmp_path)
    shown = []
    for n in range(6):
        assert art.illustrate_grave(state, RDEF, f"Cave Rat {n}")
        shown += dominant_colors(state.gm_chat_history[-1]["art"])
    # Graves of other places are used as well, each once before any comes back.
    assert set(shown[:3]) == {"red", "blue", "green"}
    assert all(a != b for a, b in zip(shown, shown[1:], strict=False))
    assert not art.pending and provider.prompts == []


def test_library_command_counts_by_type_and_color(tmp_path: Path) -> None:
    _world(
        tmp_path,
        "run_old",
        {"rust hog": ("creature", "beast", "brown"), "fizz": ("item", "potion", "cyan")},
    )

    class _Screen(BufferScreen):
        def get_key(self) -> str:
            return super().get_key() if self._keys else "ESC"

    state = _state(offline=True)
    art = Illustrator(None, gallery_dir=tmp_path)
    run_gm_chat(_Screen(130, 40, keys=[*"/lib", "ENTER"]), state, RULES, illustrator=art)
    text = _last(state)
    for part in ("2 pictures from 1 game", "Creatures by type: beast 1", "Items by color: cyan 1"):
        assert part in text


@pytest.mark.parametrize(
    ("about", "folder"),
    [
        ({"name": "Dark Elf"}, "elves"),
        ({"name": "Elf Spearman"}, "elves"),
        ({"name": "Goblin Knife"}, "knives"),
        ({"name": "Goblin Archer", "group": "creature", "type": "person"}, "goblins"),
        ({"name": "Sword of the Goblin King", "group": "item", "type": "weapon"}, "swords"),
        ({"name": "Midnight Gavel", "group": "item", "type": "weapon"}, "hammers"),
        ({"name": "Clockwork Hound", "group": "creature", "type": "machine"}, "machines"),
        ({"name": "Lantern Drifter", "group": "creature", "type": "spirit", "desc": "a wisp"},
         "wisps"),
        ({"name": "Odd Thing", "group": "item", "type": "weapon"}, "weapons"),
        ({"name": "Odd Thing"}, "other"),
        ({"name": "Tithe Galleon", "type": "place", "desc": "a vessel carrying sealed chests"},
         "places"),
        ({"name": "Alloy Rig", "group": "item", "type": "body armor", "desc": "chest plates"},
         "armor"),
        ({"name": "Riot Shield", "group": "item", "type": "body armor"}, "shields"),
        ({"name": "Tinker", "key": "tinker, turn 9"}, "moments"),
    ],
)
def test_folder_follows_what_the_name_means(about: dict[str, Any], folder: str) -> None:
    assert folder_for(about) == folder


def test_same_name_gets_the_next_number_and_ten_are_enough(tmp_path: Path) -> None:
    library = PictureLibrary(tmp_path)
    about = {"name": "Dark Elf", "key": "dark elf", "desc": "a hooded elf with a silver bow"}
    for n in range(MAX_PER_NAME):
        assert not library.is_full("Dark Elf")
        library.add(_unique(str(n), "blue" if n else "red"), about)
    library.add(_unique("0", "red"), about)  # The same picture again.
    library.add(_unique("x", "red"), {**about, "name": "Dark Elf King"})
    names = {p.path for p in PictureLibrary(tmp_path).named("dark elf")}
    assert names == {"elves/dark_elf-red-hooded-silver-bow_0.webp"} | {
        f"elves/dark_elf-blue-hooded-silver-bow_{n}.webp" for n in range(1, 10)
    }

    provider, state = _Provider(), _state()
    art = Illustrator(provider, gallery_dir=tmp_path)
    shown = []
    for _ in range(MAX_PER_NAME):
        art.request(state, RDEF, "Dark Elf", fresh=True)
        shown.append(art_id(state.gm_chat_history[-1]["art"]))
    assert len(set(shown)) == MAX_PER_NAME and provider.prompts == []
    assert "no more are drawn" in _last(state)


def test_sheets_never_exceed_the_limit_of_a_name() -> None:
    known = ["Cave Rat: a rat", "Ash Hound: a dog"]
    have = {"cave rat": 9, "ash hound": 7}
    cells = plan_sheet(["Cave Rat: a rat"], RDEF, known=known, count=lambda s: have[subject_key(s)])
    pictures = Counter(c.key for c in cells if c.first is None)
    assert pictures == {"cave rat": 1, "ash hound": 3}


def test_simple_words_find_a_picture(tmp_path: Path) -> None:
    library = PictureLibrary(tmp_path)
    about = {"name": "Silent Spearman", "key": "silent spearman", "desc": "a dark elf"}
    spearman = library.add(_unique("a", "blue"), about)
    for subject in ("dark elf", "a blue elf", "elves", "elf spearman"):
        found = library.find(subject, None)
        assert found is not None and found.id == spearman
    assert library.find("red elf", None) is None


def test_a_detail_in_a_description_is_no_match(tmp_path: Path) -> None:
    library = PictureLibrary(tmp_path)
    ship = {"name": "Galleon", "key": "galleon", "type": "place", "desc": "a ship carrying chests"}
    saved = library.add(_unique("s", "brown"), ship)
    # Older rules filed it by the detail.
    path = tmp_path / "library" / library.pictures()[0].path
    (tmp_path / "library" / "chests").mkdir()
    path.rename(tmp_path / "library" / "chests" / path.name)
    state = _state(offline=True)
    # A game that already uses the wrong picture has to find another one.
    art = Illustrator(None, gallery_dir=tmp_path)
    art._load_gallery(state)
    art._borrowed["chest"] = [saved, "Galleon", True]
    assert art._library.find("Chest: item", None) is None
    assert art._find_borrowed(state, "Chest: item") is None
    chest = {"name": "Treasure Chest", "key": "treasure chest", "desc": "an open box of gold"}
    wanted = art._library.add(_unique("c", "yellow"), chest)
    assert art._find_borrowed(state, "Chest: item") is not None
    assert art._borrowed["chest"][0] == wanted
    found = art._library.find("ship", None)
    assert found is not None and found.id == saved


def test_offline_always_shows_the_closest_picture(tmp_path: Path) -> None:
    _world(
        tmp_path,
        "run_old",
        {
            "frost wolf": ("creature", "beast", "blue"),
            "mud ox": ("creature", "beast", "brown"),
            "brass lamp": ("item", "treasure", "yellow"),
            "old mill": ("other", "", "brown"),
        },
    )
    art, state = Illustrator(None, gallery_dir=tmp_path), _state(offline=True)
    for subject, best in (
        ("Pale Wolf", "Frost Wolf"),  # The same animal beats the color.
        ("Cave Rat", "Mud Ox"),
        ("Ash Hound", "Mud Ox"),  # The best one, although it is in use already.
        ("Iron Warden", "library"),  # Nothing is alike, so any creature.
        ("Iron Helm", "Brass Lamp"),
        ("a strange obelisk", "Old Mill"),
    ):
        art.request(state, RDEF, subject)
        assert "art" in state.gm_chat_history[-1] and best in _last(state)


def test_the_closest_picture_is_of_the_same_kind(tmp_path: Path) -> None:
    library = PictureLibrary(tmp_path)
    beast = {"group": "creature", "type": "beast"}
    for i, about in enumerate(
        (
            {**beast, "name": "Pendulum Ram"},
            {"name": "Vault Bailiff", "group": "creature", "type": "humanoid"},
            {"name": "Spare Tooth", "group": "other", "type": "place", "desc": "a dark wedge"},
        )
    ):
        library.add(_unique(str(i), "brown"), {**about, "key": about["name"].lower()})
    rat = library.add(
        _unique("rat", "blue"), {**beast, "name": "Ratchet-Rat", "key": "ratchet-rat"}
    )
    want = {**beast, "name": "Cave Rat", "desc": "", "tags": [], "color": "brown"}
    art, state = Illustrator(None, gallery_dir=tmp_path), _state(offline=True)
    found = library.find("Cave Rat", want, loose=True)
    assert found is not None and found.id == rat
    for subject in ("goblin", "dark elf"):
        art.request(state, RDEF, subject)
        assert "Vault Bailiff" in _last(state)


def test_a_bow_does_not_stand_in_for_a_sling(tmp_path: Path) -> None:
    library = PictureLibrary(tmp_path)
    ranged = {"group": "item", "type": "ranged weapon"}

    def _add(name: str) -> str:
        return library.add(_unique(name, "brown"), {**ranged, "name": name, "key": name.lower()})

    def _want(name: str) -> dict[str, Any]:
        return {**ranged, "name": name, "desc": "", "tags": [], "color": "brown"}

    bow = _add("Short Bow")
    assert library.find("Woven Sling", _want("Woven Sling")) is None
    assert not library.fits(bow, "Woven Sling", _want("Woven Sling"))
    found = library.find("Yew Longbow", _want("Yew Longbow"))
    assert found is not None and found.id == bow
    # A name that does not say what it is still takes what has its type and color.
    assert library.find("Old Whisper", _want("Old Whisper")) is not None
    sling = _add("Leather Sling")
    found = library.find("Woven Sling", _want("Woven Sling"))
    assert found is not None and found.id == sling


def test_an_item_page_shows_no_picture_of_another_kind(tmp_path: Path) -> None:
    tpl = next(t for t in RDEF["item_templates"] if t["name"] == "Woven Sling")
    state = _state(offline=True)
    sling = spawn_entity_from_template(state.entities, "item", tpl, state.current_level_id, 1, 1)
    art = Illustrator(None, gallery_dir=tmp_path)
    about = {"group": "item", "type": "ranged weapon"}
    bow = art._library.add(
        _unique("b", "brown"), {**about, "name": "Short Bow", "key": "short bow"}
    )
    # The choice that an older version saved is not kept.
    art._load_gallery(state)
    art._borrowed["woven sling"] = [bow, "Short Bow", True]
    assert art.picture_for(state, RDEF, sling) == (None, "No fitting picture yet")
    art._library.add(_unique("s", "blue"), {**about, "name": "Hide Sling", "key": "hide sling"})
    picture, note = art.picture_for(state, RDEF, sling)
    assert picture is not None and "Hide Sling" in note


def test_a_townsperson_never_borrows_a_picture_of_a_town(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _world(tmp_path, "old", {"town": ("other", "", "grey")})
    art, state = Illustrator(_Provider(), gallery_dir=tmp_path), _state()
    monkeypatch.setattr(art, "_blocked_reason", lambda: "Drawing is paused until tomorrow.")
    art.request(state, RDEF, "Caleb the Town Warden")
    assert not any("(library: Town)" in str(m["text"]) for m in state.gm_chat_history)

    _world(tmp_path, "older", {"marshal": ("creature", "person", "blue")})
    art = Illustrator(_Provider(), gallery_dir=tmp_path)
    monkeypatch.setattr(art, "_blocked_reason", lambda: "Drawing is paused until tomorrow.")
    art.request(state, RDEF, "Caleb the Town Warden")
    picture, note = (str(m["text"]) for m in state.gm_chat_history[-2:])
    assert "(library: Marshal)" in picture
    # The player learns why it is not Caleb, and how to get a real portrait.
    assert "paused until tomorrow" in note and "/web Caleb the Town Warden" in note


def test_a_shared_word_does_not_make_another_sort_of_thing_fit(tmp_path: Path) -> None:
    def _add(name: str, group: str, kind: str, desc: str = "") -> None:
        about = {"name": name, "key": name.lower(), "group": group, "type": kind, "desc": desc}
        art._library.add(_unique(name, "grey"), about)

    def _shown(subject: str) -> str | None:
        found = art._find_borrowed(state, subject, loose=True)
        return found[1] if found is not None else None

    art, state = Illustrator(None, gallery_dir=tmp_path), _state(offline=True)
    names = {"water": "Sweet Spring", "town_gate": "Strider Gate"}
    terrain = [{**t, "name": names.get(t["id"], t.get("name"))} for t in RDEF["terrain"]]
    art._rules_def = {**RDEF, "terrain": terrain}
    _add("Erathian Spring Water", "item", "drink", "A tin canteen filled with water")
    _add("Strider Signet", "item", "ring", "a silver ring")
    _add("Sixth House Dreamer", "creature", "person", "A zealot with an iron club")
    _add("Giant Rat Sling", "item", "weapon", "a leather sling")
    assert _shown("Sweet Spring: water") is None
    assert _shown("Strider Gate: town gate") is None
    assert _shown("Mehra the House Councilor") == "Sixth House Dreamer"  # The only person.

    _add("Mountain Lake", "other", "place", "a calm lake")
    _add("Old Town", "other", "place", "a walled town")
    _add("Human", "other", "person", "a traveler")
    assert _shown("Sweet Spring: water") == "Mountain Lake"
    assert _shown("Strider Gate: town gate") == "Old Town"
    assert _shown("Mehra the House Councilor") == "Human"

    rat = next(t for t in RDEF["monster_templates"] if "beast" in t.get("tags", ()))
    lucky = spawn_entity_from_template(
        state.entities, "actor", rat, state.current_level_id, 1, 1
    )
    lucky.name = "Lucky Giant Rat"
    _add("Mud Ox", "creature", "beast")
    assert _shown("Lucky Giant Rat") == "Mud Ox"


def test_a_borrowed_picture_is_checked_once_and_replaced_if_it_does_not_fit(
    tmp_path: Path,
) -> None:
    class _Judge:
        prompts: list[str] = []

        async def generate(self, req: AIRequest) -> AIResponse:
            self.prompts.append(req.prompt)
            data = {"pairs": [{"n": 1, "fits": False}, {"n": 9, "fits": False}]}
            return AIResponse(data=data, raw="", model="m", latency_s=0.0)

    pictures = {
        "ash hound": ("creature", "beast", "grey"),
        "clay hound": ("creature", "beast", "brown"),
    }
    _world(tmp_path, "run_old", pictures)
    judge = _Judge()
    art, state = Illustrator(judge, gallery_dir=tmp_path), _state()
    first = art._find_borrowed(state, "dust hound", loose=True)
    assert first is not None
    art.checks.ensure_started(_state(offline=True), "m")
    art.checks.ensure_started(state, "ollama:tiny")
    assert art.checks.thread is None  # Neither offline nor with a local model.
    art.checks.ensure_started(state, "m")
    assert art.checks.thread is not None
    art.checks.thread.join()
    assert f"wanted: dust hound | picture: {first[1]}" in judge.prompts[0]

    second = art._find_borrowed(state, "dust hound", loose=True)
    assert second is not None and second[1] != first[1]

    # The answer also holds in the next session and in other worlds.
    later = Illustrator(judge, gallery_dir=tmp_path)
    again = later._find_borrowed(_state(seed=8), "dust hound", loose=True)
    assert again is not None and again[1] == second[1]


def _described(library: PictureLibrary, world: str, name: str, desc: str, kind: str) -> str:
    about = {"name": name, "desc": desc, "group": "item", "type": kind, "tags": []}
    # A dark band, because bending cannot be seen on a plain square.
    raw = bytearray(base64.b64decode(_unique(name, "yellow")["rgb"]) * 9)
    raw[600:1000] = bytes(400)
    thumb = {"w": 24, "h": 24, "pixel_aspect": 1, "rgb": base64.b64encode(raw).decode()}
    return library.add(thumb, {**about, "key": name.lower(), "world": world})


def test_a_picture_from_a_clashing_setting_is_never_borrowed(tmp_path: Path) -> None:
    library = PictureLibrary(tmp_path)
    for name, desc in (
        ("Reactor Boots", "Lead boots from an irradiated reactor"),
        ("Hazmat Gloves", "Thick gloves against radiation"),
    ):
        _described(library, "run_coast", name, desc, "other")
    hat = _described(
        library, "run_coast", "Dockyard Hardhat", "A scratched safety helmet", "headgear"
    )
    plain = _described(library, "run_coast", "Worn Cap", "A faded cap", "headgear")
    bread = _described(library, "run_coast", "Oat Bread", "A dry loaf", "food")
    want = {
        "name": "Fur Helm", "group": "item", "type": "headgear",
        "tags": [], "color": "yellow", "desc": "",
    }  # fmt: skip

    def _found(world: str, setting: str, *, loose: bool) -> str:
        again = PictureLibrary(tmp_path)
        again.enter(world, setting)
        found = again.find("Fur Helm", want, loose=loose)
        return found.id if found is not None else ""

    # The plain cap says nothing itself, but the rest of its world does.
    assert _found("run_new", "fantasy", loose=False) == ""
    assert _found("run_new", "fantasy", loose=True) == bread
    assert _found("run_new", "nuclear", loose=False) == plain
    assert _found("run_coast", "fantasy", loose=False) in (hat, plain)
    assert _found("run_new", "", loose=False) in (hat, plain)


def test_an_old_loan_that_clashes_is_replaced(tmp_path: Path) -> None:
    state = _state()
    state.world_concept = {"name": "Vale", "tech_era": "medieval"}
    library = PictureLibrary(tmp_path)
    hat = _described(library, "run_coast", "Welder Hardhat", "A safety helmet", "headgear")
    cap = _described(library, "run_vale", "Knight Hood", "A squire's hood", "headgear")
    rdef = {**RDEF, "item_templates": [
        {"id": "fur", "name": "Fur Helm", "category": "armor", "slot": "head", "color": "yellow"}
    ]}  # fmt: skip
    (tmp_path / f"{state.run_id}.json").write_text(
        json.dumps(
            {
                "seed": state.seed,
                "pictures": {},
                "borrowed": {"fur helm": [hat, "Welder Hardhat", True]},
            }
        ),
        encoding="utf-8",
    )
    art = Illustrator(_Provider(), gallery_dir=tmp_path)
    art.request(state, rdef, "Fur Helm")
    assert _last(state) == "Illustration: Fur Helm (library: Knight Hood)"
    shown = state.gm_chat_history[-1]["art"]
    assert art_id(shown) != cap  # Bent, but the library still has the original.
    assert art_id(PictureLibrary(tmp_path).thumb(cap)) == cap


def test_bending_changes_shape_and_main_color_only() -> None:
    size = 40
    rows = [
        RGB["blue"] if 4 <= x < 9 and 18 <= y < 23 else RGB["yellow"] if 3 < y < 36 else (0, 0, 0)
        for y in range(size)
        for x in range(size)
    ]
    frame = base64.b64encode(bytes(c for p in rows for c in p)).decode()
    thumb = {"w": size, "h": size, "pixel_aspect": 1, "rgb": frame, "frames": [frame]}
    bent = bend_art(thumb, "fur helm", "brown")
    assert bent == bend_art(thumb, "fur helm", "brown") != bend_art(thumb, "iron helm", "brown")
    assert (bent["w"], bent["h"], bent["steps"]) == (size, size, 2)
    assert dominant_colors(bent) == ["brown"]
    pixels = base64.b64decode(_pixels(bent)[1])
    assert bytes(RGB["blue"]) in pixels and bytes(RGB["yellow"]) not in pixels
    broken = {**thumb, "rgb": "AAAA"}
    assert bend_art(broken, "x") is broken


@pytest.mark.parametrize(
    ("concept", "setting"),
    [
        ({"tech_era": "medieval", "premise": "Brass gears hum in Dwemer halls."}, "fantasy"),
        ({"tech_era": "modern", "premise": "A vault in the irradiated wasteland."}, "nuclear"),
        ({"premise": "The great mainspring of the clockwork abbey is broken."}, "clockwork"),
        ({}, "fantasy"),  # The stock game has goblins and wizards.
    ],
)
def test_the_setting_of_a_world(concept: dict[str, Any], setting: str) -> None:
    assert illustrator_mod._world_setting(concept, RDEF) == setting


def test_a_book_never_borrows_a_picture_of_another_thing(tmp_path: Path) -> None:
    state = _state(offline=True)
    book = state.entities.create(
        "item", "Fargoth's Secrets of Dexterity", "?", "magenta", tags={"consumable", "book"}
    )
    art = Illustrator(None, gallery_dir=tmp_path)
    ring = {"group": "item", "type": "ring", "name": "Fargoth's Lost Signet", "key": "signet"}
    art._library.add(_unique("r", "magenta"), ring)
    scroll = {"group": "item", "type": "scroll", "name": "Secrets of Dexterity", "key": "scroll"}
    art._library.add(_unique("s", "magenta"), scroll)
    assert art.picture_for(state, RDEF, book) == (None, "No fitting picture yet")

    # A book that was drawn in this game serves other books, whatever its title says.
    art._rules_def = RDEF
    drawn = {subject_key(book.name): _unique("b", "magenta")}
    art._add_pictures(state, art._load_gallery(state), drawn, [])
    other = state.entities.create(
        "item", "Manual of the Iron Ring", "?", "yellow", tags={"consumable", "book"}
    )
    picture, note = art.picture_for(state, RDEF, other)
    assert picture is not None and book.name in note
