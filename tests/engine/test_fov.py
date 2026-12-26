"""Unit tests for Level/Overworld model and symmetric shadowcasting FOV."""

from __future__ import annotations

from udom.engine.fov import compute_fov, has_line_of_sight
from udom.engine.level import Level, Overworld

TERRAIN = {
    "floor": {"id": "floor", "passable": True, "transparent": True},
    "wall": {"id": "wall", "passable": False, "transparent": False},
}


def _from_ascii(rows: list[str]) -> Level:
    h = len(rows)
    w = len(rows[0])
    terrain = ["wall" if ch == "#" else "floor" for row in rows for ch in row]
    return Level(
        id="test", kind="dungeon", name="Test", danger=1, width=w, height=h, terrain=terrain
    )


def test_open_room_radius() -> None:
    lvl = _from_ascii(["." * 15 for _ in range(15)])
    fov = compute_fov(lvl, (7, 7), 4, TERRAIN)
    assert (7, 7) in fov
    assert (11, 7) in fov
    assert (12, 7) not in fov
    assert (11, 11) not in fov  # sqrt(32) > 4


def test_pillar_casts_shadow() -> None:
    rows = ["." * 11 for _ in range(11)]
    rows[5] = rows[5][:7] + "#" + rows[5][8:]
    lvl = _from_ascii(rows)
    fov = compute_fov(lvl, (5, 5), 6, TERRAIN)
    assert (7, 5) in fov  # pillar itself is seen
    assert (8, 5) not in fov  # behind pillar is shadowed
    assert (9, 5) not in fov


def test_diagonal_wall_pinch_no_light_leak() -> None:
    rows = [
        ".....",
        ".#...",
        "..#..",
        ".....",
        ".....",
    ]
    lvl = _from_ascii(rows)
    # Origin (2, 1) has opaque walls at (1, 1) and (2, 2); diagonal (1, 2) must not leak!
    fov = compute_fov(lvl, (2, 1), 5, TERRAIN)
    assert (1, 1) in fov
    assert (2, 2) in fov
    assert (1, 2) not in fov
    assert not has_line_of_sight(lvl, (2, 1), (1, 2), TERRAIN)

    # Reverse direction must also stay blocked (symmetric).
    fov_rev = compute_fov(lvl, (1, 2), 5, TERRAIN)
    assert (2, 1) not in fov_rev
    assert not has_line_of_sight(lvl, (1, 2), (2, 1), TERRAIN)


def test_fov_symmetry_on_fixture() -> None:
    rows = [
        "###########",
        "#...#.....#",
        "#.#.#.###.#",
        "#.#...#...#",
        "#.###.#.#.#",
        "#.......#.#",
        "###########",
    ]
    lvl = _from_ascii(rows)
    floors = [
        (x, y) for y in range(lvl.height) for x in range(lvl.width) if lvl.tile_at(x, y) == "floor"
    ]
    fovs = {p: compute_fov(lvl, p, 8, TERRAIN) for p in floors}
    for a in floors:
        for b in floors:
            assert (b in fovs[a]) == (a in fovs[b]), f"asymmetry between {a} and {b}"


def test_memory_and_overworld_roundtrip() -> None:
    lvl = _from_ascii([".....", "..#..", "....."])
    lvl.mark_visible(compute_fov(lvl, (0, 0), 2, TERRAIN))
    assert lvl.is_remembered(0, 0)
    assert lvl.is_remembered(1, 1)
    lvl.mark_visible([(4, 2)])
    assert lvl.is_remembered(0, 0)  # memory persists
    assert (0, 0) not in lvl.visible  # transient visible replaced

    restored = Level.from_dict(lvl.to_dict())
    assert restored.memory == lvl.memory
    assert restored.visible == set()

    ow = Overworld(chunk_size=(64, 32))
    ow.register_chunk(0, 0, "ow:0,0")
    assert (1, 0) in ow.frontier
    assert (0, 0) not in ow.frontier
    ow_back = Overworld.from_dict(ow.to_dict())
    assert ow_back.chunks == ow.chunks
    assert ow_back.frontier == ow.frontier
