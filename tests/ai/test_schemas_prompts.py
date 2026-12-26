"""Tests for Genesis JSON schemas and markdown prompt template rendering."""

from __future__ import annotations

import pytest

from udom.ai.prompts import render_prompt
from udom.ai.schemas import load_schema, schema_path


@pytest.mark.parametrize(
    "schema_id",
    ["world_concept", "ruleset_code", "pantheon", "character_backstory"],
)
def test_schema_loads_validly(schema_id: str) -> None:
    assert schema_path(schema_id).is_file()
    schema = load_schema(schema_id)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert len(schema["required"]) >= 1


def test_prompts_render_placeholders() -> None:
    wc = render_prompt(
        "world_concept",
        theme="Drowned Kingdom",
        tone="grim",
        run_length="standard",
        seed=42,
    )
    assert "Drowned Kingdom" in wc
    assert "{{" not in wc

    rc = render_prompt("ruleset_code", world_concept_json='{"name": "Tidebound"}')
    assert "Tidebound" in rc
    assert "iron_momentum" in rc
    assert "declarative JSON" in rc
    assert "{{" not in rc

    rep = render_prompt(
        "ruleset_repair",
        stage="law_schema",
        errors="invalid hook",
        design_notes="initial",
    )
    assert "law_schema" in rep and "invalid hook" in rep
    assert "{{" not in rep

    pan = render_prompt("pantheon", world_concept_json="{}", law_ids="law_a, law_b", deeds="kill")
    assert "law_a" in pan and "{{" not in pan

    bs = render_prompt(
        "character_backstory",
        world_concept_json="{}",
        player_name="Mara",
        race_name="Elf",
        race_desc="Swift",
        class_name="Wizard",
        class_desc="Scholar",
    )
    assert "Mara" in bs and "{{" not in bs
