"""Fuzz and malformed-map tests for parse_ai_map, edge continuity, and repair_level."""

from __future__ import annotations

from udom.engine.actions import terrain_map
from udom.gen.repair import repair_level
from udom.gen.validators.map import parse_ai_map
from udom.rules.client import InProcessRules


def test_parse_and_repair_disconnected_map() -> None:
    tdefs = terrain_map(InProcessRules().define())
    rows = [
        "##########",
        "#...##...#",
        "#...##...#",
        "#...##...#",
        "#...##...#",
        "#...##...#",
        "#...##...#",
        "#...##...#",
        "##########",
        "##########",
    ]
    payload = {
        "rows": rows,
        "legend": {"#": "wall", ".": "floor"},
        "exits": [{"pos": [2, 2], "kind": "up"}, {"pos": [7, 2], "kind": "down"}],
        "placements": [{"pos": [0, 0], "kind": "actor", "template_id": "cave_rat"}],
        "feeling": "Split stone.",
    }
    lvl, placements, errs = parse_ai_map(
        payload, level_id="ai:1", kind="dungeon", name="Split", danger=1, terrain_defs=tdefs
    )
    assert lvl is not None
    assert any("unreachable" in e for e in errs)

    repaired = repair_level(lvl, tdefs, placements=placements)
    assert repaired.ok
    assert repaired.level.origin == "repaired"
    assert repaired.changed_tiles > 0
    assert not repaired.needs_rerequest  # minimal corridor < 15%
    px, py = repaired.placements[0]["pos"]
    assert repaired.level.is_passable(px, py, tdefs)


def test_edge_continuity_check_and_repair() -> None:
    tdefs = terrain_map(InProcessRules().define())
    rows = ["#" * 10 for _ in range(10)]
    for y in range(1, 9):
        rows[y] = "#" + "." * 8 + "#"
    edges = {
        "west": ["wall", "wall", "wall", "wall", "road", "wall", "wall", "wall", "wall", "wall"]
    }
    payload = {
        "rows": rows,
        "legend": {"#": "wall", ".": "floor"},
        "exits": [{"pos": [2, 2], "kind": "enter"}],
    }
    lvl, _, errs = parse_ai_map(
        payload,
        level_id="ow:1,0",
        kind="overworld_chunk",
        name="Edge",
        danger=2,
        terrain_defs=tdefs,
        neighbor_edges=edges,
    )
    assert lvl is not None
    assert any("west edge" in e for e in errs)
    repaired = repair_level(lvl, tdefs, neighbor_edges=edges)
    assert repaired.level.tile_at(0, 4) == "road"


def test_malformed_map_payloads_rejected_safely() -> None:
    tdefs = terrain_map(InProcessRules().define())
    lvl, _, errs = parse_ai_map(
        {}, level_id="x", kind="dungeon", name="X", danger=1, terrain_defs=tdefs
    )
    assert lvl is None and errs
    lvl2, _, errs2 = parse_ai_map(
        {"rows": ["...", ".."], "legend": {".": "floor"}},
        level_id="x",
        kind="dungeon",
        name="X",
        danger=1,
        terrain_defs=tdefs,
    )
    assert lvl2 is None and any("inconsistent" in e for e in errs2)
