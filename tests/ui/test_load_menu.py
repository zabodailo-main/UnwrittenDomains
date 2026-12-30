"""``udom --load`` lets the player choose which saved run to continue."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from udom import cli
from udom.engine.game import new_game
from udom.engine.save import list_saves, save_game
from udom.rules.client import InProcessRules
from udom.ui.screen import BufferScreen
from udom.ui.views.saves import pick_save


@pytest.fixture
def saves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Save three runs and return their ids, the latest first."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    for seed in (1, 2, 3):
        state = new_game(InProcessRules(), seed=seed, class_id="fighter", offline_mode=True)
        state.player().stats["level"] = 10.0 + seed
        os.utime(save_game(state) / "run.json", (1_000_000 * seed, 1_000_000 * seed))
    return ["run_3", "run_2", "run_1"]


def _loaded(monkeypatch: pytest.MonkeyPatch, *keys: str, flags: tuple[str, ...]) -> list[str]:
    """Run the game with these keys and return the run that it opened, if any."""
    opened: list[str] = []

    class _Engine:
        def __init__(self, state: Any, *_: Any, **__: Any) -> None:
            opened.append(state.run_id)

        def run(self) -> None:
            pass

    monkeypatch.setattr(cli, "GameEngine", _Engine)
    monkeypatch.setattr(cli, "CursesScreen", lambda _: BufferScreen(80, 25, keys=list(keys)))
    args = cli.build_parser().parse_args(["--offline", *flags])
    assert cli._curses_main(None, args) == 0  # type: ignore[arg-type]
    return opened


@pytest.mark.parametrize(
    ("keys", "run"), [(("ENTER",), 0), (("DOWN", "ENTER"), 1), (("c",), 2), (("ESC",), None)]
)
def test_the_chosen_save_opens_and_esc_opens_none(
    keys: tuple[str, ...], run: int | None, saves: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = [] if run is None else [saves[run]]
    assert _loaded(monkeypatch, *keys, flags=("--load",)) == expected


def test_without_load_the_latest_save_opens_without_a_question(
    saves: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _loaded(monkeypatch, flags=()) == saves[:1]


def test_the_list_tells_the_saves_apart_and_survives_a_damaged_one(saves: list[str]) -> None:
    metas = list_saves()
    (Path(metas[1]["path"]) / "state.json").write_text("{")
    screen = BufferScreen(80, 25, keys=["ESC"])
    assert pick_save(screen, metas) is None
    text = screen.render_text()
    assert "level 13 fighter" in text and "level 11 fighter" in text and "damaged" in text


def test_more_saves_than_letters_can_be_reached(saves: list[str]) -> None:
    metas = [dict(meta) for meta in list_saves() * 9]
    assert pick_save(BufferScreen(80, 25, keys=["DOWN"] * 26 + ["ENTER"]), metas) is metas[-1]


def test_load_says_so_without_saves_and_refuses_flags_for_a_new_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert cli.main(["--load"]) == 1
    assert "no saved run" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        cli.main(["--load", "--new"])
    assert exc.value.code == 2
