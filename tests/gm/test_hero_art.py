"""Tests for the turning picture of the hero on the character screen."""

from __future__ import annotations

import base64
import io
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw
from tests.gm.hero_sheet import hero_sheet

from udom.ai.cli_backend import ImageResult
from udom.engine.game import GameEngine, GameState, new_game
from udom.gm import illustrator as illustrator_mod
from udom.gm.hero_art import hero_outfit, hero_prompt, hero_stance
from udom.gm.illustrator import Illustrator
from udom.rules.client import InProcessRules
from udom.ui.art import _pixels
from udom.ui.screen import BufferScreen
from udom.ui.turning import dress, slice_turns
from udom.ui.views.levelup import render_character_sheet, run_character_sheet

RULES = InProcessRules()
RDEF = RULES.define()


class _Provider:
    def __init__(self, result: ImageResult) -> None:
        self.result = result
        self.prompts: list[str] = []

    def generate_image(self, prompt: str, *, cancel_event: Any) -> ImageResult:
        self.prompts.append(prompt)
        return self.result


@pytest.fixture
def state() -> GameState:
    return new_game(RULES, seed=3, class_id="fighter", offline_mode=False)


@pytest.fixture
def downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "Downloads"
    folder.mkdir()
    monkeypatch.setattr("udom.gm.picture_web.downloads_dir", lambda: folder)
    monkeypatch.setattr(illustrator_mod, "copy_text", lambda text: True)
    return folder


def _finish(art: Illustrator, state: GameState) -> None:
    deadline = time.monotonic() + 20
    while art.pending and time.monotonic() < deadline:
        art.collect(state)
        time.sleep(0.01)


def _said(state: GameState) -> list[str]:
    return [str(m["text"]) for m in state.gm_chat_history]


def _frames(thumb: Any) -> list[Any]:
    size = (thumb["w"], thumb["h"])
    return [Image.frombytes("RGB", size, base64.b64decode(p)) for p in _pixels(thumb)]


def _equip(state: GameState, template: str, slot: str) -> None:
    player = state.player()
    for hand in ("main_hand", "ranged", "missile"):
        player.equipment.pop(hand, None)
    tpl = next(t for t in RDEF["item_templates"] if t["id"] == template)
    item = state.entities.create(
        "item",
        tpl["name"],
        tpl["glyph"],
        tpl["color"],
        template_id=tpl["id"],
        tags=set(tpl.get("tags", ())),
        stats=dict(tpl.get("stats", {})),
    )
    player.equipment[slot] = item.id


def test_views_stand_on_one_spot_and_a_missing_one_is_mirrored() -> None:
    rows = slice_turns(hero_sheet(wobble=9, skip=(8 + 3, 16, *range(25, 30))))
    assert [i for i, r in enumerate(rows) if r is None] == [2, 3]  # No front, too few views.
    for row in rows[:2]:
        frames = _frames(row)
        assert len(frames) == 8
        for frame in frames:
            left, _, right, bottom = frame.crop((0, frame.height - 8, *frame.size)).getbbox()
            assert abs((left + right) / 2 - frame.width / 2) <= 2
            assert bottom == 8


def test_tall_figures_are_not_taken_for_grid_lines() -> None:
    sheet = Image.new("RGB", (1024, 1024))
    draw = ImageDraw.Draw(sheet)
    for at in range(64):
        x, y = at % 8 * 128, at // 8 * 128
        draw.rectangle((x + 40, y + 8, x + 88, y + 118), "#00a000")
        draw.rectangle((x + 60, y + 3, x + 64, y + 124), "#00ff00")  # Lit along 95% of the sheet.
    data = io.BytesIO()
    sheet.save(data, "PNG")
    for row in slice_turns(data.getvalue()):
        assert row is not None
        for frame in _frames(row):
            middle = frame.crop((0, frame.height // 2, frame.width, frame.height // 2 + 1))
            lit = [max(c) > 60 for c in middle.get_flattened_data()]
            assert lit == sorted(lit[: len(lit) // 2]) + sorted(lit[len(lit) // 2 :], reverse=True)


def test_only_the_key_colors_are_replaced() -> None:
    thumb = slice_turns(hero_sheet())[2]
    assert thumb is not None
    worn = {part: ("grey", "leather") for part in ("head", "body", "feet", "weapon", "off_hand")}
    before, after = _frames(thumb)[0], _frames(dress(thumb, worn))[0]
    skin = (before.width // 2, 15)
    assert before.getpixel(skin) == after.getpixel(skin)
    main = [c for c, _ in Counter(after.get_flattened_data()).most_common(12)]
    assert all(max(c) - min(c) < 20 for c in main if c != before.getpixel(skin))


@pytest.mark.parametrize(
    ("template", "slot", "stance"),
    [
        ("short_sword", "main_hand", "shield"),
        ("battle_axe", "main_hand", "heavy"),
        ("oak_staff", "main_hand", "pole"),
        ("short_bow", "ranged", "aim"),
        ("heavy_crossbow", "ranged", "big_gun"),
        ("throwing_knife", "missile", "throw"),
    ],
)
def test_the_held_weapon_picks_the_stance(
    state: GameState, template: str, slot: str, stance: str
) -> None:
    _equip(state, template, slot)
    assert hero_stance(state, RDEF) == stance


def test_the_request_describes_this_hero_and_their_gear(state: GameState) -> None:
    state.player_race, state.player_class = "Shelterborn", "Coastwarden"
    state.backstory = "A scar runs across her left cheek."
    _equip(state, "mace", "main_hand")
    prompt = hero_prompt("illustration", state, RDEF)
    assert "{{" not in prompt and "{}" not in prompt
    for text in ("Shelterborn Coastwarden", "left cheek", "Iron Mace", "Wooden Shield"):
        assert text in prompt
    assert hero_outfit(state, RDEF)["weapon"] == ("grey", "metal")


def test_the_hero_is_drawn_once_and_follows_the_outfit(tmp_path: Path, state: GameState) -> None:
    provider = _Provider(ImageResult(hero_sheet(), usage={"total_tokens": 5}))
    art = Illustrator(provider, gallery_dir=tmp_path)
    assert art.hero_picture(state, RDEF, draw=False)[0] is None and not provider.prompts
    assert "Drawing you" in art.hero_picture(state, RDEF)[1]
    _finish(art, state)
    armed, note = art.hero_picture(state, RDEF)
    assert armed is not None and not note
    assert not list(tmp_path.glob("library/**/*.webp"))  # Other games must not borrow it.

    again = Illustrator(provider, gallery_dir=tmp_path)
    assert again.hero_picture(state, RDEF)[0] == armed
    state.player().equipment.clear()
    assert again.hero_picture(state, RDEF)[0] != armed
    assert len(provider.prompts) == 1


def test_the_gm_offers_a_web_prompt_once_while_drawing_is_paused(
    tmp_path: Path, state: GameState, downloads: Path
) -> None:
    art = Illustrator(_Provider(ImageResult(None)), gallery_dir=tmp_path)
    art.collect(state)
    assert not _said(state)
    art._pause(9000)
    art.collect(state)
    Illustrator(_Provider(ImageResult(None)), gallery_dir=tmp_path).collect(state)
    assert [("/web hero" in t) for t in _said(state)] == [True]

    art.make_web_prompt(state, RDEF, "hero")
    assert "turning picture" in _said(state)[-1]
    assert "exact 8x8 grid" in art._web_sheets(state).prompt_path.read_text(encoding="utf-8")
    assert "Waiting" in art.hero_picture(state, RDEF)[1]
    (downloads / "hero.png").write_bytes(hero_sheet())
    art.import_web_sheet(state, RDEF, "")
    _finish(art, state)
    assert "ready" in _said(state)[-1]
    assert art.hero_picture(state, RDEF)[0] is not None
    assert not (downloads / "hero.png").exists()


def test_a_refused_drawing_pauses_and_offers_the_web(tmp_path: Path, state: GameState) -> None:
    art = Illustrator(
        _Provider(ImageResult(None, "no", quota_reset_s=9000.0)), gallery_dir=tmp_path
    )
    art.hero_picture(state, RDEF)
    _finish(art, state)
    art.collect(state)
    offers = [t for t in _said(state) if "/web hero" in t]
    assert len(offers) == 1 and "paused until" in offers[0]
    assert art.unavailable_reason(state)


def test_the_character_screen_shows_the_picture_beside_the_text(state: GameState) -> None:
    thumb = slice_turns(hero_sheet())[0]
    for width, wide in ((168, True), (110, True), (80, False)):
        plain, screen = BufferScreen(width, 40), BufferScreen(width, 40)
        render_character_sheet(plain, state, RULES)
        render_character_sheet(screen, state, RULES, picture=thumb, note="[p] draw")
        text = screen.render_text()
        assert ("▀" in text) == wide and "Skills (" in text
        assert ("[p] draw" in text) == wide

    asked: list[int] = []
    screen = BufferScreen(110, 40, keys=["p", "v", "ESC", "ESC"])
    run_character_sheet(
        screen,
        state,
        RULES,
        picture_for=lambda: (thumb, ""),
        renew=lambda: asked.append(1) or "Copied",  # type: ignore[func-returns-value]
    )
    assert asked == [1]


def test_a_large_window_shows_the_whole_picture(state: GameState) -> None:
    thumb = {"w": 80, "h": 60, "pixel_aspect": 1, "rgb": base64.b64encode(b"\xc8" * 14400).decode()}
    plain, screen = BufferScreen(220, 60), BufferScreen(220, 60)
    render_character_sheet(plain, state, RULES)
    render_character_sheet(screen, state, RULES, picture=thumb)
    skill = next(y for y in range(60) if "Melee" in plain.row_text(y))
    assert plain.row_text(skill).strip(" .:|") .split("  ")[-1] in screen.row_text(skill)
    blocks = [sum(screen.row_text(y).count(c) for c in "█▀▄") for y in range(8, 60)]
    drawn = [n for n in blocks if n >= 80]
    assert len(drawn) >= 23, "80 pixels wide and 30 rows tall, some of them above row 8"


def test_the_engine_opens_the_screen_with_a_picture(tmp_path: Path, state: GameState) -> None:
    provider = _Provider(ImageResult(hero_sheet()))
    art = Illustrator(provider, gallery_dir=tmp_path)
    engine = GameEngine(state, RULES, BufferScreen(120, 40, keys=["ESC"]), illustrator=art)
    assert engine.handle_player_key("@") == 0
    assert len(provider.prompts) == 1
    _finish(art, state)
