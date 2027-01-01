"""The language of AI-written content. The interface and the player's input stay English."""

from __future__ import annotations

from typing import Any

LANGUAGES: dict[str, str] = {"en": "English", "ru": "Russian"}
DEFAULT_LANGUAGE = "en"

# Prompts whose answers hold text for the player. All others give orders, pictures, sounds,
# code or theme ideas, which the game or another model reads in English.
_TEXT_PROMPTS = frozenset(
    {
        "character_backstory",
        "dialogue_local",
        "dialogue_turn",
        "director_brief",
        "entity_batch",
        "epilogue",
        "flavor",
        "genesis_content",
        "genesis_law",
        "gm_chat",
        "gm_chat_local",
        "gm_commentary",
        "gm_outcome",
        "gm_self_play",
        "law_patch",
        "level",
        "level_growth",
        "luck_tricks",
        "overworld_chunk",
        "pantheon",
        "world_concept",
    }
)
# Fields that the rules of the game match with English words.
_ENGLISH_FIELDS: dict[str, str] = {
    "pantheon": "`domain` and `alignment`",
    "world_concept": "`tone`, `tech_era`, `deco_theme`, `land`, `aesthetic` and `cursor_glitter`",
    "gm_chat": "descriptions of pictures to draw",
    "gm_chat_local": "descriptions of pictures to draw",
}
_RUSSIAN = (
    "Language: write everything that the player will read in natural, fluent, correct Russian "
    "(на русском языке), although these instructions, the examples and the context are in "
    "English, and even if the player writes in English. This goes for names, titles, "
    "descriptions, replies and dialogue that you invent. Keep unchanged: JSON keys, ids and "
    "codes, values that must come from a given list, keys to press, placeholders such as {name}, "
    "numbers, and names that already stand in the context."
)
_LATIN = dict(
    zip(
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        "a b v g d e e zh z i y k l m n o p r s t u f kh ts ch sh shch  y  e yu ya".split(" "),
        strict=True,
    )
)

_current = DEFAULT_LANGUAGE


def set_content_language(code: Any) -> None:
    global _current
    _current = code if code in LANGUAGES else DEFAULT_LANGUAGE


def content_language() -> str:
    return _current


def language_note(prompt_id: str) -> str:
    """Return what to add to a prompt, so that its answer comes in the chosen language."""
    if _current == DEFAULT_LANGUAGE or prompt_id not in _TEXT_PROMPTS:
        return ""
    fields = _ENGLISH_FIELDS.get(prompt_id)
    return _RUSSIAN + (f" Write in English: {fields}." if fields else "")


def longer_answer(tokens: int) -> int:
    """Return the token limit for an answer. Russian needs up to twice as many as English."""
    return tokens if _current == DEFAULT_LANGUAGE else tokens * 2


def latin(text: str) -> str:
    """Return lowercase ``text`` with Russian letters spelled in Latin ones, for file names."""
    return "".join(_LATIN.get(ch, ch) for ch in text.lower())
