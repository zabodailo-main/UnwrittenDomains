"""JSON schema loader for structured AI outputs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMAS_DIR = Path(__file__).resolve().parent


def schema_path(schema_id: str) -> Path:
    """Return the path to ``<schema_id>.schema.json``."""
    clean = schema_id.removesuffix(".schema.json").removesuffix(".json")
    return SCHEMAS_DIR / f"{clean}.schema.json"


def load_schema(schema_id: str) -> dict[str, Any]:
    """Load and parse a JSON schema by ID."""
    path = schema_path(schema_id)
    return dict(json.loads(path.read_text(encoding="utf-8")))
