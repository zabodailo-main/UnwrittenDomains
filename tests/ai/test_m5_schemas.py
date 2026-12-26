"""Tests for M5 AI map, entity batch, and flavor schemas and prompts."""

from __future__ import annotations

import pytest

from udom.ai.prompts import render_prompt
from udom.ai.schemas import load_schema


@pytest.mark.parametrize("sid", ["overworld_chunk", "level", "entity_batch", "flavor"])
def test_m5_schemas_valid(sid: str) -> None:
    s = load_schema(sid)
    assert s["type"] == "object"
    assert s["additionalProperties"] is False


def test_m5_prompts_render() -> None:
    assert "64x32" in render_prompt(
        "overworld_chunk",
        width=64,
        height=32,
        cx=1,
        cy=0,
        danger=2,
        world_summary="Ashen",
        story_brief="Ruins",
        neighbor_edges="W:road",
        terrain_ids="grass,road",
    )
    assert "dungeon" in render_prompt(
        "level",
        kind="dungeon",
        width=80,
        height=21,
        danger=3,
        world_summary="Ashen",
        story_brief="Crypt",
        terrain_ids="floor,wall",
        template_ids="cave_rat",
    )
    assert "danger level `4`" in render_prompt(
        "entity_batch",
        danger=4,
        world_summary="Ashen",
        story_brief="Cult",
        rules_summary="hp/str",
    )
    assert "Old Crypt" in render_prompt(
        "flavor",
        kind="dungeon",
        world_summary="Ashen",
        story_brief="Echoes",
        current_name="Old Crypt",
    )
