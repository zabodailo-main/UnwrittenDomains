"""Tests for the AI-drawn, game-animated world-creation scene."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from udom.ai.budget import BudgetManager
from udom.ai.provider import AIRequest, AIResponse
from udom.gen.pipeline import run_genesis
from udom.ui.screen import BufferScreen
from udom.ui.views.genesis import GenesisConfig
from udom.ui.views.genesis_loader import GenesisProgress, render_genesis_screen
from udom.ui.views.loading_scene import parse_scene, scene_frame, scene_size

REPLY: dict[str, Any] = {
    "scene": [
        "",
        "",
        "          ____                    /\\",
        "         |    |                  /  \\",
        "         |    |        *        /    \\",
        "_________|____|________|_______/______\\____________",
        "~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~",
        "..  ..  \u2588..\t..  ..  ..  ..  ..  ..  ..  .." + "." * 90,
    ],
    "color": "green",
    "drifters": [{"art": ["<=>"], "row": 1, "dir": "left", "speed": "fast", "color": "cyan"}],
    "shimmer": [
        {"char": "~", "cycle": "~-", "color": "blue"},
        {"char": "|", "cycle": "|!", "color": "red"},
    ],
    "particles": {"glyphs": "'", "dir": "down", "amount": "many", "color": "white"},
}


def test_only_the_listed_things_move() -> None:
    scene = parse_scene(REPLY, 78, 13)
    assert scene is not None
    assert {len(r) for r in scene.rows} == {78}
    assert all(" " <= c <= "~" for r in scene.rows for c in r)

    frames = [scene_frame(scene, t) for t in range(0, 200)]
    for y, row in enumerate(scene.rows):
        for x, ch in enumerate(row):
            if ch not in " ~":
                assert all(f[y][x][0] == ch for f in frames), "landmarks must stay still"
    water = {f[6][20][0] for f in frames}
    assert water == {"~", "-"}
    ship = {"".join(c for c, _ in f[1]).find("<=>") for f in frames}
    assert len(ship) > 50
    inside = [f[y][x][0] for f in frames for y in (3, 4) for x in range(10, 14)]
    assert scene.rows[3][9] == "|" and set(inside) == {" "}, "nothing flies inside buildings"


def test_unusable_replies_are_rejected() -> None:
    for bad in (None, {}, {"scene": ["x"]}, {"scene": [" "] * 14}, {"scene": 5}):
        assert parse_scene(bad, 78, 13) is None
    odd = {**REPLY, "drifters": "none", "shimmer": [{"char": ""}], "particles": None}
    assert parse_scene(odd, 78, 13) is not None


def test_scene_and_story_fit_the_smallest_screen() -> None:
    scr = BufferScreen(80, 25)
    width, height = scene_size(scr)
    tall = {**REPLY, "scene": ["#" * 78] * 40}
    prog = GenesisProgress(
        scene=parse_scene(tall, width, height),
        world_concept={"name": "Rust", "premise": "word " * 60 + "END."},
    )
    render_genesis_screen(scr, GenesisConfig(theme="x"), prog, elapsed_s=3.0)
    text = scr.render_text()
    assert text.count("#" * 78) == height
    assert "END." in text and "skip to The Old Law" in scr.row_text(24)


def test_genesis_requests_the_scene_first_and_survives_a_bad_one(tmp_path: Path) -> None:
    # A theme played before reuses its saved scene and does not ask again.
    for case, (theme, reply, calls, drawn) in enumerate(
        (("Rusty Wastes", REPLY, 1, True), ("rusty wastes", None, 0, True), ("Tar", None, 1, False))
    ):
        kinds: list[str] = []

        class _Provider:
            def __init__(self, scene: Any, kinds: list[str]) -> None:
                self.scene = scene
                self.kinds = kinds

            async def generate(self, req: AIRequest) -> AIResponse:
                self.kinds.append(req.kind)
                await asyncio.sleep(0)
                ok = req.kind == "loading_scene" and self.scene is not None
                return AIResponse(
                    data=self.scene if ok else None,
                    raw=json.dumps(self.scene),
                    model="fake",
                    latency_s=0.0,
                    error=None if ok else "bad_json",
                )

        events: dict[str, dict[str, Any]] = {}
        gen = asyncio.run(
            run_genesis(
                _Provider(reply, kinds),
                BudgetManager(),
                GenesisConfig(theme=theme),
                tmp_path / str(case) / "v1",
                mode="stock",
                on_progress=lambda event, payload, seen=events: seen.update({event: payload}),
                scene_size=(78, 13),
            )
        )
        assert gen.rules_dir.is_dir()
        assert kinds.count("loading_scene") == calls
        assert ("scene_done" in events) == drawn
