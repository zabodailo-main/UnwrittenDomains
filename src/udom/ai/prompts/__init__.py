"""Markdown prompt template loader for AI generation roles."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from udom.ai.language import language_note

PROMPTS_DIR = Path(__file__).resolve().parent


def load_prompt(prompt_id: str) -> str:
    """Read raw markdown prompt template by ID."""
    clean = prompt_id.removesuffix(".md")
    return (PROMPTS_DIR / f"{clean}.md").read_text(encoding="utf-8")


def render_prompt(prompt_id: str, **kwargs: Any) -> str:
    """Fill in the ``{{key}}`` fields of a prompt and ask for the language of the content."""
    text = load_prompt(prompt_id)
    for key, value in kwargs.items():
        text = text.replace("{{" + key + "}}", str(value))
    note = language_note(prompt_id)
    return f"{text.rstrip()}\n\n{note}\n" if note else text
