"""Clicks become keys, and a click on the map does what the tile is for."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.gm.test_autopilot import RDEF, _add, _engine, _tile
from tests.ui.gallery import sample_world

from udom.config import load_settings
from udom.engine.game import GameEngine, update_fov
from udom.ui.mouse import CHAT_CLICK, CLICK, MapArea, click_row, keys_for_click
from udom.ui.screen import TILE_CURSOR, BufferScreen
from udom.ui.views.inventory import pack_ids, pick_item
from udom.ui.views.settings import run_settings_view

HALL = [
    "####################",
    "#..................#",
    "#...@..............#",
    "#..................#",
    "####################",
]


def _keys(row: str, at: str, *, screen: BufferScreen | None = None, y: int = 29) -> list[str]:
    return keys_for_click(screen or BufferScreen(100, 30), row, row.index(at), y, right=False)


@pytest.mark.parametrize(
    ("row", "at", "keys"),
    [
        ("[ENTER] select  [ESC] cancel", "select", ["ENTER"]),
        ("[ENTER] select  [ESC] cancel", "ESC", ["ESC"]),
        ("[UP/DN] scroll", "DN", ["DOWN"]),
        ("[UP/DN] scroll", "scroll", ["UP"]),
        ("[/] gm  [b] bag", "gm", ["/"]),
        ("[t] Color Theme   : amber   [v] Music", "amber", ["t"]),
        ("[move] aim  [2/10] rows", "aim", [CLICK]),
        ("[move] aim  [2/10] rows", "2", [CLICK]),
        ("Sure? [y/n] choose", "choose", [CLICK]),
        ("Sure? [y/n] choose", "n]", ["n"]),
        ("  a) Human   > b) Dwarf of the hills", "hills", ["b"]),
        ("  a) Human   > b) Dwarf of the hills", "Human", ["a"]),
        ("  press any key", "any", [CLICK]),
    ],
)
def test_click_presses_what_is_written_there(row: str, at: str, keys: list[str]) -> None:
    assert _keys(row, at) == keys


def test_first_click_selects_a_row_and_the_second_confirms() -> None:
    screen = BufferScreen(100, 30)
    for idx in range(4):
        click_row(screen, 2, 5 + idx, 20, idx - 1)
    row = "  c) spends a point"
    assert [_keys(row, "spends", screen=screen, y=y) for y in (5, 6, 8)] == [
        ["UP"],
        ["ENTER"],
        ["DOWN", "DOWN"],
    ]
    assert keys_for_click(screen, row, 5, 6, right=True) == ["ESC"]
    screen.clear()
    assert _keys(row, "spends", screen=screen, y=6) == ["c"]


def test_click_beside_the_map_while_playing_and_typing() -> None:
    screen = BufferScreen(100, 30)
    screen.clicks.map = MapArea(left=0, top=1, width=50, height=20, cam_x=7, cam_y=3)
    screen.clicks.chat = (52, 0, 48, 29)
    hints, chat = "[b] bag  [?] help", " " * 60 + "press [q] now"

    def click(row: str, x: int, y: int, *, right: bool = False) -> list[str]:
        return keys_for_click(screen, row, x, y, right=right)

    assert click("", 4, 2) == ["CLICK:11:4"]
    assert click("", 4, 2, right=True) == ["RCLICK:11:4"]
    assert click(hints, 1, 29) == ["b"]
    assert click(chat, 67, 9) == [CHAT_CLICK]  # A key quoted in the chat is no button.
    screen.clicks.typing = True
    assert click("", 4, 2) == ["\t"]
    assert click(hints, 1, 29) == ["\t", "b"]  # Not typed into the draft.
    assert click(chat, 67, 9) == [CLICK]


def _click(engine: GameEngine, x: int, y: int, *keys: str, right: bool = False) -> int:
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    update_fov(engine.state, RDEF)
    screen.push_keys(*keys)
    return engine.handle_player_key(f"{'R' * right}CLICK:{x}:{y}")


def test_click_walks_there_and_takes_what_lies_there() -> None:
    engine = _engine(HALL)
    _click(engine, 15, 2)
    assert _tile(engine) == (15, 2)
    item = _add(engine, "item", "healing_potion", 11, 4)
    _click(engine, 10, 4)  # One column beside it.
    assert item.id in engine.state.player().inventory


def test_click_on_floor_takes_one_step_while_an_enemy_is_in_sight() -> None:
    engine = _engine(HALL)
    _add(engine, "actor", "cave_rat", 11, 2)
    assert _click(engine, 5, 4) > 0
    assert _tile(engine) == (5, 4)
    _click(engine, 9, 4)
    assert _tile(engine) == (6, 4)


def test_click_on_an_enemy_strikes_it_and_right_click_asks() -> None:
    engine = _engine(HALL)
    rat = _add(engine, "actor", "cave_rat", 6, 3)
    assert _click(engine, 6, 3, "ESC", right=True) == 0
    assert "Talk to" in engine.screen.render_text()  # type: ignore[attr-defined]
    assert _click(engine, 6, 3) > 0
    assert _tile(engine) == (5, 3)
    assert rat.name in " ".join(m.text for m in engine.state.messages[-3:])


def test_click_on_an_enemy_shoots_with_a_launcher_at_once() -> None:
    engine = _engine(HALL)
    hero = engine.state.player()
    bow = _add(engine, "item", "short_bow", 5, 3)
    bow.pos = None
    hero.inventory.append(bow.id)
    hero.equipment = {"ranged": bow.id}
    arrows = _add(engine, "item", "iron_arrow", 5, 3)
    arrows.pos = None
    hero.inventory.append(arrows.id)
    _add(engine, "actor", "cave_rat", 10, 3)
    assert _click(engine, 10, 3) > 0
    assert _tile(engine) == (5, 3)


def test_second_click_on_the_looked_at_tile_acts() -> None:
    engine = _engine(HALL)
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    screen.push_keys("CLICK:9:2", "CLICK:9:2", "ESC")
    engine.handle_player_key("x")
    assert _tile(engine) == (9, 2)


def test_look_cursor_follows_the_mouse_and_the_map_stays_under_it() -> None:
    wide = ["#" * 79, *("#" + "." * 77 + "#" for _ in range(3)), "#" * 79]
    engine = _engine(wide, BufferScreen(120, 30))
    hero = engine.state.player()
    hero.pos = (hero.pos[0], 40, 2)  # type: ignore[index]
    update_fov(engine.state, RDEF)
    engine.render()
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    area = screen.clicks.map
    assert area is not None and area.cam_x > 0 and not screen.clicks.aiming
    screen.push_keys("HOVER:44:3", "ESC")
    engine.handle_player_key("x")
    after = screen.clicks.map
    assert after is not None and after.cam_x == area.cam_x and screen.clicks.aiming
    row = screen.row_text(after.top + 3 - after.cam_y)
    assert row[after.left + 44 - after.cam_x] == TILE_CURSOR
    screen.push_keys("HOVER:44:3", "CLICK:44:3", "ESC")
    engine.handle_player_key("x")
    assert _tile(engine) == (44, 3)


def test_look_line_tells_what_is_there_and_what_a_click_does() -> None:
    engine = _engine(HALL)
    item = _add(engine, "item", "healing_potion", 11, 4)
    update_fov(engine.state, RDEF)
    engine.render()
    look = engine.screen.look_at
    assert look is not None and engine.screen.clicks.look_row is not None
    assert item.name in look((11, 4), 200).split(" | Click: ")[0]
    assert look((11, 4), 200).endswith(f" | Click: Go and pick up the {item.name}")
    assert look((15, 2), 200).endswith(" | Click: Go there")
    assert look((15, 2), 40) == "Unseen darkness. | Click: Go there"
    assert look((15, 2), 30) == "Unseen dar.. | Click: Go there"
    _add(engine, "actor", "cave_rat", 12, 2)
    update_fov(engine.state, RDEF)
    assert look((15, 4), 200).endswith(" | Click: One step there")


def _with_pictures(engine: GameEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    art = {"w": 2, "h": 2, "px": "0000", "rgb": ""}
    monkeypatch.setattr(
        engine.illustrator,
        "glance",
        lambda *_args: {"role": "gm", "kind": "art", "text": "Illustration: Sly one", "art": art},
    )


@pytest.mark.parametrize("size", [(80, 25), (106, 30), (149, 39)])
def test_resting_mouse_shows_a_card_over_the_chat(
    size: tuple[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("udom.engine.game.CARD_DELAY_S", 0.0)
    engine = _engine(HALL)
    engine.screen = screen = BufferScreen(*size)
    engine.settings["gm_chat_pinned"] = True
    _add(engine, "actor", "cave_rat", 12, 2)
    update_fov(engine.state, RDEF)
    _with_pictures(engine, monkeypatch)
    engine.render()
    chat = list(engine.state.gm_chat_history)
    screen.pointer_tile = (12, 2)
    with pytest.raises(EOFError):
        engine._wait_for_key()
    shown = screen.render_text()
    assert "Cave Rat (7/7 HP)" in shown and "Sly one" in shown
    assert engine.state.gm_chat_history == chat
    screen.pointer_tile = (15, 2)  # Bare ground.
    with pytest.raises(EOFError):
        engine._wait_for_key()
    assert "Sly one" not in screen.render_text()


def test_card_waits_for_the_mouse_to_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("udom.engine.game.CARD_DELAY_S", 60.0)
    engine = _engine(HALL)
    _add(engine, "actor", "cave_rat", 12, 2)
    update_fov(engine.state, RDEF)
    engine.render()
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    frames = screen.refresh_count
    screen.pointer_tile = (12, 2)
    screen.push_keys("HOVER", "HOVER", "j")
    assert engine._wait_for_key() == "j"
    assert screen.refresh_count == frames and screen.hover_from is None


def test_card_in_look_mode_is_no_chat_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("udom.engine.game.CARD_DELAY_S", 0.0)
    engine = _engine(HALL)
    _add(engine, "actor", "cave_rat", 12, 2)
    update_fov(engine.state, RDEF)
    _with_pictures(engine, monkeypatch)
    engine.render()
    cards = []
    draw = engine._render_chat

    def _draw(**cursor: object) -> None:
        draw(**cursor)
        cards.append(engine._card_tile)

    monkeypatch.setattr(engine, "_render_chat", _draw)
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    screen.push_keys("HOVER:15:2", "HOVER:12:2")
    with pytest.raises(EOFError):
        engine._run_look()
    assert cards[-1] == (12, 2)


def test_aim_follows_the_mouse() -> None:
    engine = _engine(HALL)
    _add(engine, "actor", "cave_rat", 9, 2)
    update_fov(engine.state, RDEF)
    screen = engine.screen
    assert isinstance(screen, BufferScreen)
    screen.push_keys("HOVER:12:3", "CLICK:12:3")
    assert engine._pick_target("Throw", "stone", verb="throw", reach=12) == (12, 3)


def test_click_on_yourself_at_the_border_leaves_the_map(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _engine(HALL)
    level, left = engine.state.current_level(), []
    monkeypatch.setattr(
        "udom.engine.game.handle_overworld_edge",
        lambda _state, _hero, dx, dy, _rules: left.append((dx, dy)) or True,
    )
    _click(engine, 5, 3)
    assert not left
    level.set_tile(0, 3, "floor")
    engine.state.player().pos = (level.id, 0, 3)
    _click(engine, 0, 3)
    assert left == [(-1, 0)]


def test_clicks_can_be_turned_off_in_the_settings(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "none.json")
    assert settings["mouse_clicks"] is True
    screen = BufferScreen(80, 25)
    screen.push_keys("b", "ESC")
    run_settings_view(screen, settings, budget=sample_world()[2])
    assert screen.clicks_on is settings["mouse_clicks"] is False


class _LiveList(BufferScreen):
    """Plays keys at given times on a clock of its own and keeps what each frame showed."""

    supports_animation = True
    now = 0.0

    def play(self, *keys: tuple[float, str]) -> None:
        self.script = list(keys)
        self.frames: list[tuple[float, str]] = []
        self.rows: list[tuple[float, dict[int, int]]] = []

    def refresh(self) -> None:
        self.frames.append((self.now, self.render_text()))
        self.rows.append((self.now, {item: y for _, y, _, item in self.clicks.rows}))

    def poll_key(self, timeout_ms: int = 0) -> str | None:
        at, key = self.script[0]
        if at > self.now + timeout_ms / 1000:
            self.now += timeout_ms / 1000
            return None
        self.now = max(self.now, at)
        self.script.pop(0)
        return key


def _open_pack(
    monkeypatch: pytest.MonkeyPatch, count: int, *keys: tuple[float, str]
) -> tuple[_LiveList, int | None, list[int]]:
    engine = _engine(HALL)
    hero = engine.state.player()
    hero.inventory.clear()
    hero.equipment.clear()
    for n in range(count):
        item = engine.state.entities.create("item", f"Relic {n:02}", "*", "grey")
        item.state["desc"] = f"Told of in tale {n:02}."
        hero.inventory.append(item.id)
    screen = _LiveList(149, 39)
    screen.play(*keys)
    monkeypatch.setattr("time.monotonic", lambda: screen.now)
    chosen, _ = pick_item(screen, engine.state, RDEF, pane=engine._item_pane())
    return screen, chosen, pack_ids(engine.state, RDEF)


@pytest.mark.parametrize("move", ["DOWN", "SCROLL_DOWN", "HOVER_ROW:2"])
def test_pane_waits_for_the_cursor_to_rest(move: str, monkeypatch: pytest.MonkeyPatch) -> None:
    keys = [(1.0, move), (1.4, move), (3.0, "ENTER")]
    screen, chosen, ids = _open_pack(monkeypatch, 5, *keys)
    due = 1.9 if move != "HOVER_ROW:2" else 1.5  # The mouse moved on within the same row.
    assert chosen == ids[2]
    for at, text in screen.frames:
        assert ("tale 00" in text) == (at < due - 0.01), at
        assert ("tale 02" in text) == (at >= due - 0.01), at
        assert "tale 01" not in text
    assert any(abs(at - due) < 0.01 for at, _ in screen.frames)


def test_list_stays_under_the_mouse(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = [(1.0, "HOVER_ROW:25"), (2.0, "SCROLL_DOWN"), (3.0, "UP"), (4.0, "ESC")]
    screen, _, _ = _open_pack(monkeypatch, 90, *keys)
    opened, hovered, wheeled, by_key = (
        [rows for at, rows in screen.rows if at < end][-1] for end in (1, 2, 3, 4)
    )
    assert hovered == opened  # Centering would have moved the row away.
    assert wheeled[26] == hovered[25]
    assert by_key == wheeled
