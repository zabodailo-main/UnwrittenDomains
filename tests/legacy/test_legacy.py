"""Tests for M9: legends export/load, bones weaving, Hall of Legends UI, and CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.cli import main as cli_main
from udom.engine.game import GameEngine, new_game
from udom.engine.rng import Rng
from udom.engine.save import archive_dead_run
from udom.legacy.bones import select_legends_for_world, weave_legend_into_level
from udom.legacy.legends import LegendEntry, export_legend, load_legends
from udom.rules.client import InProcessRules
from udom.ui.keymap import DEFAULT_KEYMAP, Keymap
from udom.ui.views.legends import format_legends_text, render_legends


class _FakeScreen:
    def __init__(self, keys: list[str] | None = None) -> None:
        self.width = 80
        self.height = 25
        self._keys = list(keys or ())
        self.lines: list[str] = []

    def clear(self) -> None:
        self.lines.clear()

    def put(
        self,
        x: int,
        y: int,
        text: str,
        color: str = "white",
        bold: bool = False,
        dim: bool = False,
    ) -> None:
        _ = dim
        self.lines.append(text)

    def refresh(self) -> None:
        pass

    def get_key(self) -> str:
        return self._keys.pop(0) if self._keys else "ESC"


def test_export_and_load_legends_roundtrip(tmp_path: Path) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=42, player_name="Alden", race_id="human", class_id="fighter")
    state.turn = 77
    state.cause_of_death = "Fell to an ash goblin"
    lp = tmp_path / "legends.jsonl"
    exported = export_legend(state, path=lp)
    loaded = load_legends(path=lp)
    assert len(loaded) == 1
    assert loaded[0].run_id == exported.run_id
    assert loaded[0].player_name == "Alden"
    assert loaded[0].turn == 77
    assert loaded[0].cause_of_death == "Fell to an ash goblin"


def test_archive_dead_run_exports_legend_locally(tmp_path: Path) -> None:
    rules = InProcessRules()
    state = new_game(rules, seed=55, player_name="Lyra")
    state.cause_of_death = "Swallowed by darkness"
    saves = tmp_path / "saves"
    gy = tmp_path / "graveyard"
    archive_dead_run(state, saves_dir=saves, graveyard_dir=gy)
    lp = tmp_path / "legends.jsonl"
    assert lp.is_file()
    legends = load_legends(path=lp)
    assert len(legends) == 1
    assert legends[0].player_name == "Lyra"


def test_select_legends_deterministic_and_unique() -> None:
    entries = [
        LegendEntry("r1", 1, "A", "human", "fighter", "W", 10),
        LegendEntry("r1", 1, "A", "human", "fighter", "W", 10),  # duplicate
        LegendEntry("r2", 2, "B", "elf", "wizard", "W", 20),
        LegendEntry("r3", 3, "C", "dwarf", "priest", "W", 30),
        LegendEntry("r4", 4, "D", "orc", "archer", "W", 40),
    ]
    pick1 = select_legends_for_world(entries, Rng(99), count=3)
    pick2 = select_legends_for_world(entries, Rng(99), count=3)
    assert [e.run_id for e in pick1] == [e.run_id for e in pick2]
    assert len({e.run_id for e in pick1}) == 3


def test_weave_legend_ghost_grave_and_rumor() -> None:
    rules = InProcessRules()
    rdef = rules.define()
    state = new_game(rules, seed=71)
    level = state.current_level()
    legend = LegendEntry(
        run_id="old_1",
        seed=1,
        player_name="Kael",
        player_race="dwarf",
        player_class="fighter",
        world_name="Old Ash",
        turn=120,
        cause_of_death="Buried in flame",
        notable_items=[
            {"name": "Kael's Axe", "template_id": "", "glyph": "/", "color": "yellow", "stats": {}}
        ],
    )
    terrain_defs = {str(t["id"]): t for t in rdef.get("terrain", ())}

    ghost = weave_legend_into_level(state, level, legend, rdef, kind="ghost")
    assert ghost["kind"] == "ghost"
    gx, gy = ghost["pos"]
    assert level.is_passable(gx, gy, terrain_defs)

    grave = weave_legend_into_level(state, level, legend, rdef, kind="grave")
    assert grave["kind"] == "grave"
    rx, ry = grave["pos"]
    assert level.is_passable(rx, ry, terrain_defs)

    rumor = weave_legend_into_level(state, level, legend, rdef, kind="rumor")
    assert rumor["kind"] == "rumor"
    assert "Kael" in rumor["message"]


def test_hall_of_legends_view_keymap_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    rules = InProcessRules()
    state = new_game(rules, seed=88, player_name="Vesper")
    state.cause_of_death = "Old age"
    export_legend(state, path=tmp_path / "udom" / "legends.jsonl")

    km = Keymap(DEFAULT_KEYMAP)
    assert km.resolve("H") == "legends"

    screen = _FakeScreen(["H", "ESC"])
    render_legends(screen, load_legends(path=tmp_path / "udom" / "legends.jsonl"))
    assert any("Vesper" in line for line in screen.lines)

    engine = GameEngine(state, rules, screen, keymap=km)
    assert engine.handle_player_key("H") == 0

    assert cli_main(["--legends"]) == 0
    out = capsys.readouterr().out
    assert "Vesper" in out
    assert "Old age" in format_legends_text(load_legends(path=tmp_path / "udom" / "legends.jsonl"))
