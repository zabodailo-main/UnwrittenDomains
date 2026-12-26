"""Tests for StoryState schema, append-only pinned facts, and v0->v1 migration."""

from __future__ import annotations

from pathlib import Path

from udom.story.state import STORY_SCHEMA_VERSION, StoryState, migrate_story_state


def test_pinned_facts_append_only_and_save_roundtrip(tmp_path: Path) -> None:
    st = StoryState(premise="Salt and ash.", world_name="Drowned Kingdom")
    assert st.add_pinned_fact("f1", "King drowned at dawn.", 1) is True
    assert st.add_pinned_fact("f1", "King survived.", 5) is False  # cannot overwrite!
    assert st.pinned_facts[0]["text"] == "King drowned at dawn."

    st.threads.append({"id": "t1", "title": "Tide", "status": "active", "tension": 0.4})
    assert st.touch_thread("t1", tension_delta=0.3, turn=10)
    assert abs(st.threads[0]["tension"] - 0.7) < 1e-6

    out = tmp_path / "story_state.json"
    st.save(out)
    loaded = StoryState.load(out)
    assert loaded.to_dict() == st.to_dict()
    assert loaded.schema_version == STORY_SCHEMA_VERSION


def test_legacy_v0_migration() -> None:
    migrated = migrate_story_state({"premise": "Old world", "threads": []})
    assert migrated["schema_version"] == 1
    assert "pinned_facts" in migrated
    assert migrated["arc"]["phase"] == "awakening"
