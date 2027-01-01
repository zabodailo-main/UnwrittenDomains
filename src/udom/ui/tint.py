"""Very dark tints for the background of the terminal, each fitting some of the color themes."""

from __future__ import annotations

from typing import Any

from udom.ui.themes import DEFAULT_THEME, known_theme
from udom.ui.world_theme import world_theme

AUTO, OFF = "auto", "off"
TINTS: dict[str, str] = {
    "moss": "#0a1a0f",
    "lagoon": "#07191d",
    "midnight": "#0b1028",
    "plum": "#1a0d24",
    "wine": "#220b14",
    "ember": "#20100a",
    "umber": "#1d1507",
    "slate": "#14171d",
}
TINT_CHOICES: tuple[str, ...] = (AUTO, *TINTS, OFF)

_FOR_THEME = {
    "pipboy_green": "moss",
    "vegas_amber": "umber",
    "vault_tec": "lagoon",
    "morrowind": "ember",
    "heroes_of_mm": "midnight",
    "classic": "slate",
}
_FOR_COLOR = {
    "green": "moss",
    "cyan": "lagoon",
    "blue": "midnight",
    "magenta": "plum",
    "red": "wine",
    "yellow": "umber",
}


def tint_name(choice: str, theme: str) -> str:
    """Return the tint to show. ``auto`` has none for the two themes made for contrast."""
    if choice != AUTO:
        return choice if choice in TINTS else OFF
    theme = known_theme(theme)
    world = world_theme(theme)
    if world is not None:
        return _FOR_COLOR.get(world.inner_color, "slate")
    return _FOR_THEME.get(theme, OFF)


def tint_label(settings: dict[str, Any]) -> str:
    choice = str(settings.get("background", AUTO))
    name = tint_name(choice, str(settings.get("theme", DEFAULT_THEME)))
    shown = "terminal's own" if name == OFF else name.capitalize()
    return f"{shown} (auto)" if choice == AUTO else shown


def apply_tint(screen: Any, settings: dict[str, Any]) -> None:
    """Give the terminal the background of the settings, if ``screen`` is a real one."""
    set_background = getattr(screen, "set_background", None)
    if callable(set_background):
        name = tint_name(
            str(settings.get("background", AUTO)), str(settings.get("theme", DEFAULT_THEME))
        )
        set_background(TINTS.get(name, ""))
