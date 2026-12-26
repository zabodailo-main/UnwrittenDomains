"""New-world Genesis wizard UI and D-20 content ceiling post-filter."""

from __future__ import annotations

import re
from dataclasses import dataclass

from udom.engine.rng import Rng
from udom.ui.screen import Screen

SEED_THEMES: tuple[tuple[str, str], ...] = (
    ("Drowned Kingdom", "Sunken spires, salt cults, and tide-bound oaths."),
    ("Clockwork Theocracy", "Brass saints, debt-ledgers, and winding moons."),
    ("Ashen Steppe", "Nomads riding cinder winds beneath cracked bells."),
    ("Fungal Underdark", "Luminous spores, silent mycelium, and blind kings."),
    ("Frozen Necropolis", "Frostbound tombs where names keep the dead warm."),
    ("Sky-Archipelago", "Chain-linked islands above an endless storm abyss."),
    ("Dying Sun", "Amber twilight where shadows bargain for warmth."),
    ("Feral Gods", "Overgrown shrines and beasts older than speech."),
)

TONES: tuple[str, ...] = ("whimsical", "heroic", "grim")
RUN_LENGTHS: tuple[str, ...] = ("short", "standard", "long")

_FLAGGED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(nsfw|explicit\s+sex|erotic|pornograph\w*)\b", re.IGNORECASE),
    re.compile(r"\b(sexual\s+assault|rape)\b", re.IGNORECASE),
)


@dataclass(frozen=True)
class GenesisConfig:
    """Player selections driving world genesis."""

    theme: str
    tone: str = "grim"
    run_length: str = "standard"
    seed: int = 1
    surprise: bool = False


def check_content_ceiling(text: str) -> tuple[bool, str | None]:
    """Lightweight D-20 post-filter rejecting disallowed explicit themes."""
    for pat in _FLAGGED_PATTERNS:
        m = pat.search(text)
        if m is not None:
            return False, f"content_filter_match:{m.group(0).lower()}"
    return True, None


def _prompt_line(screen: Screen, title: str, prompt: str) -> str:
    buf = ""
    while True:
        screen.clear()
        screen.put(2, 1, f"=== {title} ===", "yellow", bold=True)
        screen.put(2, 3, prompt, "white")
        screen.put(2, 5, f"> {buf}_", "cyan", bold=True)
        screen.put(2, screen.height - 2, "[ENTER] confirm  [BACKSPACE] delete", "grey")
        screen.refresh()
        key = screen.get_key()
        if key == "ENTER":
            return buf.strip()
        if key == "BACKSPACE":
            buf = buf[:-1]
        elif key == "ESC":
            return ""
        elif len(key) == 1 and key.isprintable() and len(buf) < 80:
            buf += key


def run_genesis_wizard(screen: Screen, default_seed: int = 1) -> GenesisConfig:
    """Keyboard-driven wizard selecting theme, tone, run length, and seed."""
    rng = Rng(default_seed)
    theme = SEED_THEMES[0][0]
    surprise = False

    while True:
        screen.clear()
        screen.put(2, 1, "=== Unwritten Domains — Genesis ===", "yellow", bold=True)
        screen.put(2, 2, "Choose the seed theme for your unwritten world:", "grey")
        for idx, (name, desc) in enumerate(SEED_THEMES):
            ch = chr(ord("a") + idx)
            screen.put(4, 4 + idx, f"{ch}) {name:<22} — {desc}", "white")
        screen.put(4, 4 + len(SEED_THEMES) + 1, "f) Custom free-text theme", "cyan")
        screen.put(4, 4 + len(SEED_THEMES) + 2, "r) Surprise me", "magenta")
        screen.put(2, screen.height - 2, "Select letter (ENTER for 'a'):", "cyan")
        screen.refresh()
        key = screen.get_key()
        if key in ("ENTER", " "):
            theme = SEED_THEMES[0][0]
            break
        if key == "r":
            theme = rng.choice(SEED_THEMES)[0]
            surprise = True
            break
        if key == "f":
            custom = _prompt_line(screen, "Custom World Theme", "Describe your world in a line:")
            if custom:
                ok, _ = check_content_ceiling(custom)
                theme = custom if ok else SEED_THEMES[0][0]
                break
            continue
        if len(key) == 1 and "a" <= key <= "h":
            theme = SEED_THEMES[ord(key) - ord("a")][0]
            break

    # Tone selection (D-20).
    screen.clear()
    screen.put(2, 1, "=== Tone (16+ dark-fantasy ceiling) ===", "yellow", bold=True)
    for idx, t in enumerate(TONES):
        screen.put(4, 3 + idx, f"{idx + 1}) {t.title()}", "white")
    screen.put(2, screen.height - 2, "Choose 1-3 (ENTER for Grim):", "cyan")
    screen.refresh()
    tkey = screen.get_key()
    tone = TONES[int(tkey) - 1] if tkey in ("1", "2", "3") else "grim"

    # Run length selection (D-21).
    screen.clear()
    screen.put(2, 1, "=== Target Run Length ===", "yellow", bold=True)
    labels = ("Short (3-5 h)", "Standard (6-10 h)", "Long (12+ h)")
    for idx, label in enumerate(labels):
        screen.put(4, 3 + idx, f"{idx + 1}) {label}", "white")
    screen.put(2, screen.height - 2, "Choose 1-3 (ENTER for Standard):", "cyan")
    screen.refresh()
    lkey = screen.get_key()
    run_length = RUN_LENGTHS[int(lkey) - 1] if lkey in ("1", "2", "3") else "standard"

    return GenesisConfig(
        theme=theme,
        tone=tone,
        run_length=run_length,
        seed=default_seed,
        surprise=surprise,
    )
