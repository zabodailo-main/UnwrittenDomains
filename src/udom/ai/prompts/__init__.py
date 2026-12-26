"""Markdown prompt template loader for AI generation roles."""

from __future__ import annotations

from pathlib import Path
from typing import Any

PROMPTS_DIR = Path(__file__).resolve().parent


def load_prompt(prompt_id: str) -> str:
    """Read raw markdown prompt template by ID."""
    clean = prompt_id.removesuffix(".md")
    return (PROMPTS_DIR / f"{clean}.md").read_text(encoding="utf-8")


def render_prompt(prompt_id: str, **kwargs: Any) -> str:
    """Render a prompt template using safe ``{{key}}`` substitution."""
    text = load_prompt(prompt_id)
    for key, value in kwargs.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text
