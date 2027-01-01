"""The Sound screen of the settings: what is heard, and how loud."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from udom.config import (
    ALBUM,
    GM_VOICES,
    MIDI,
    MOST_WORDS,
    SOUND_DEFAULTS,
    clean_words,
    save_sound,
)
from udom.sound.music import AUTO, styles
from udom.sound.speech import SAMPLE
from udom.ui.keymap import menu_key
from udom.ui.mouse import click_row
from udom.ui.views.frame import render_fairy_frame, wait_animated_key
from udom.ui.views.genesis import prompt_line
from udom.ui.views.status import format_hint_bar

if TYPE_CHECKING:
    from udom.sound.board import SoundBoard
    from udom.sound.speech import Speech
    from udom.ui.screen import Screen

_BAR = 10
_HINTS = (
    "[ARROWS] row, change",
    "[ENTER] try",
    "[v/V] on/off",
    "[s] save",
    "[ESC] back",
)
_ROWS: tuple[tuple[str, str, str], ...] = (
    ("enabled", "Sound", "v switches it here. In the game, v opens this screen."),
    ("volume", "Volume", "How loud everything is."),
    ("events", "Events", "Blows, shots, spells, doors, coins, quests, meals, yawns."),
    ("creatures", "Creatures", "Their voices when they appear, get hurt and die."),
    ("places", "Places", "Quiet sounds of the land, towns and dungeons around you."),
    (
        "narrator",
        "Voice narrator",
        "Reads the GM's answers and stories aloud. ESC on the map stops it.",
    ),
    ("gm_voice", "Narrator's voice", "Left and right choose who speaks. ENTER plays a sample."),
    ("speech", "Narrator volume", "How loud it speaks. Music from YouTube gets quieter."),
    ("music_on", "Music", "V switches it here. In the game, V opens this screen."),
    ("music", "Music volume", "ENTER plays another tune, N deletes this one."),
    ("music_source", "Music source", ""),
    ("music_peace", "Peace music", "ENTER sets what to search on YouTube. Empty: the usual."),
    ("music_battle", "Battle music", "ENTER sets what to search on YouTube. Empty: the usual."),
    ("music_style", "Music style", "For Generated MIDI. AUTO lets the world decide."),
    ("pieces", "Written music", "ENTER asks the AI for seven more pieces, in the chosen style."),
    ("voices", "Creature voices", "ENTER asks the AI once for voices that suit this world."),
    ("new_sounds", "New sounds", "The AI writes place sounds (and MIDI music) as you play."),
)
_SOURCES = {
    ALBUM: (
        "YOUTUBE",
        "An Aphex Twin album, jungle in fights, or what you set below. No AI.",
    ),
    MIDI: ("GENERATED MIDI", "The game plays it, and the AI composes more."),
}
_VOICE_ROWS = ("narrator", "gm_voice")
_USUAL = {
    "music_peace": "usual (Aphex Twin)",
    "music_battle": "usual (jungle and techno)",
}
_SAMPLES = (
    *("critical", "door", "spell", "coins", "yawn"),
    *("quest_done", "unique", "stomach", "drink", "cough"),
)


@dataclass(frozen=True, slots=True)
class SoundMenu:
    """What the screen needs from a running game."""

    board: SoundBoard | None
    voices: Callable[[], str]  # Says where the voices of the world come from.
    ask: Callable[[], str]  # Asks the AI for voices and says what comes of it.
    new_sounds: Callable[[], str] = lambda: "OFF"  # Says what the AI made for the places.
    usage: Callable[[], str] = lambda: "no AI"  # Counts the calls and tokens of the sounds.
    music: Callable[[], str] = lambda: "built in"  # Says how much music the AI wrote.
    compose: Callable[[], str] = lambda: "Only in a running game."  # Asks the AI for more.
    delete: Callable[[], str] = lambda: "Only in a running game."  # Deletes the tune.


def _style_label(config: Mapping[str, Any], menu: SoundMenu | None) -> str:
    style = str(config.get("music_style", AUTO))
    if style in styles():
        return style.upper()
    scene = menu.board.scene if menu is not None and menu.board is not None else None
    return f"AUTO ({scene.style})" if scene is not None else "AUTO"


def choice_note(
    config: Mapping[str, Any], board: SoundBoard | None, when: str, words: str
) -> str:
    """Say what comes of new words for the music in ``"peace"`` or in ``"battle"``."""
    label = when.title()
    done = f'{label} music: "{words}".' if words else f"{label} music: the usual."
    if config.get("music_source", ALBUM) != ALBUM:
        return f"{done} It needs YouTube as the music source (V)."
    if board is not None and not board.tape.available:
        return f"{done} It needs the programs mpv and yt-dlp."
    return f"{done} It changes in a few seconds." if board is not None else done


def sound_label(settings: dict[str, Any]) -> str:
    """Return the state of the sound in a few words."""
    config = settings.get("sound") or SOUND_DEFAULTS
    return f"ON, volume {config['volume']}" if config["enabled"] else "OFF"


def render_sound(
    screen: Screen,
    settings: dict[str, Any],
    menu: SoundMenu | None,
    *,
    selected: int = 0,
    note: str = "",
    tick: int = 0,
) -> None:
    """Draw the switch, the levels and the origin of the voices."""
    config = settings.get("sound") or SOUND_DEFAULTS
    frame = render_fairy_frame(
        screen,
        "Sound",
        tick=tick,
        motif="lantern",
        footer=format_hint_bar(_HINTS, screen.width),
    )
    rows = []
    for idx, (key, label, _) in enumerate(_ROWS):
        if key == "enabled":
            value = "ON" if config["enabled"] else "OFF"
        elif key == "music_on":
            value = "ON" if config.get("music_on", True) else "OFF"
        elif key == "narrator":
            value = "ON" if config.get(key) else "OFF"
        elif key == "gm_voice":
            chosen = str(config.get(key, SOUND_DEFAULTS[key]))
            board = menu.board if menu is not None else None
            value = board.speech.label() if board is not None else GM_VOICES[chosen]
        elif key == "music_source":
            value = _SOURCES[str(config.get(key, ALBUM))][0]
        elif key in _USUAL:
            value = str(config.get(key) or _USUAL[key])
        elif key == "music_style":
            value = _style_label(config, menu)
        elif key == "pieces":
            value = menu.music() if menu is not None else "built in"
        elif key == "voices":
            value = menu.voices() if menu is not None else "built in"
        elif key == "new_sounds":
            on = config.get("new_sounds", True)
            value = menu.new_sounds() if menu is not None else "ON" if on else "OFF"
        else:
            level = int(config.get(key, 0))
            value = f"{'#' * level}{'.' * (_BAR - level)} {level}"
        rows.append(f"{'>' if idx == selected else ' '} {label:<16} {value}")
    spent = f"  {'AI used so far':<16} {menu.usage()}" if menu is not None else ""
    box = frame.centered(max(map(len, [*rows, spent])), len(rows) + 4)
    for idx, row in enumerate(rows):
        chosen = idx == selected
        click_row(screen, box.left, box.top + idx, box.width, idx - selected)
        screen.put(
            box.left,
            box.top + idx,
            row[: box.width],
            "yellow" if chosen else "white" if config["enabled"] else "grey",
            bold=chosen,
        )
    screen.put(box.left, box.top + len(rows), spent[: box.width], "grey")
    silent = menu is None or menu.board is None or not menu.board.available
    hint = "No player for sounds was found here." if silent else _ROWS[selected][2]
    if not silent and not note and _ROWS[selected][0] == "music_style":
        style = str(config.get("music_style", AUTO))
        hint = _first_words(styles()[style]["like"]) if style in styles() else hint
    if not silent and _ROWS[selected][0] == "music_source":
        hint = _SOURCES[str(config.get("music_source", ALBUM))][1]
    if not silent and _ROWS[selected][0] in _VOICE_ROWS and menu and menu.board:
        hint = _voice_hint(menu.board.speech, bool(config.get("narrator"))) or hint
    if not silent and _ROWS[selected][0] == "music" and menu and menu.board:
        name = menu.board.tune_name()
        hint += f" Now: {name}" if name else ""
    text = (note or hint)[: frame.width]
    line = frame.centered(len(text), 1)
    screen.put(line.left, box.top + len(rows) + 2, text, "green" if note else "grey")
    screen.refresh()


def _voice_hint(speech: Speech, is_on: bool) -> str:
    """Say what the voice of the GM still lacks, if anything."""
    if speech.kokoro is None or speech.kokoro.installing:
        return ""
    if speech.lacks_ai:
        now = "The system voice speaks for now." if speech.available else "No voice yet."
        now = now if is_on else "Not installed yet."
        return speech.kokoro.news or f"{now} i installs the AI voices (290 MB)."
    return "" if speech.available else "No voice was found here. The AI voices speak everywhere."


def _first_words(text: str) -> str:
    """Return the start of a description that fits into a line."""
    return text if len(text) <= 70 else text[:70].rpartition(" ")[0].rstrip(",;:") + " ..."


def run_sound_view(
    screen: Screen,
    settings: dict[str, Any],
    menu: SoundMenu | None,
    *,
    path: Path | None = None,
    start: str = "sound",
) -> None:
    """Change the sound settings. They count and are saved at once.

    The cursor starts on the switch of the ``"sound"`` or the ``"music"``.
    """
    config = settings.setdefault("sound", dict(SOUND_DEFAULTS))
    board = menu.board if menu is not None else None
    selected = [key for key, *_ in _ROWS].index("music_on" if start == "music" else "enabled")
    tick = tried = 0
    note = ""

    def _changed() -> None:
        save_sound(settings, path)
        if board is not None:
            board.settle()

    def _try(key: str) -> None:
        nonlocal tried
        if board is None:
            return
        tried += 1
        if key == "music":
            board.next_tune()
        elif key in (*_VOICE_ROWS, "speech"):
            board.speech.say(SAMPLE)
        elif key == "places":
            board.sound_of_place(board.place or "forest")
        elif key == "creatures":
            board.sample_voice(tried)
        else:
            board.event(_SAMPLES[tried % len(_SAMPLES)])

    while True:
        draw = partial(render_sound, screen, settings, menu, selected=selected, note=note)
        key, tick = wait_animated_key(screen, lambda t, _draw=draw: _draw(tick=t), start_tick=tick)
        key = menu_key(key)
        note = ""
        row = _ROWS[selected][0]
        if key in ("ESC", "q", "f"):
            return
        if key in ("UP", "SCROLL_UP", "DOWN", "SCROLL_DOWN"):
            selected = (selected + (1 if key.endswith("DOWN") else -1)) % len(_ROWS)
        elif key == "v" or (row == "enabled" and key in ("LEFT", "RIGHT", "ENTER", " ")):
            config["enabled"] = not config["enabled"]
            _changed()
            _try("events")
        elif key == "s":
            if save_sound(settings, path):
                note = "Saved. Changes on this screen are also saved at once, without s."
            else:
                note = "The settings file could not be written. This counts until you quit."
        elif key == "N":
            note = menu.delete() if menu is not None else "Only in a running game."
        elif key == "V" or (row == "music_on" and key in ("LEFT", "RIGHT", "ENTER", " ")):
            config["music_on"] = not config.get("music_on", True)
            _changed()
        elif key == "i" and row in _VOICE_ROWS:
            if board is not None and board.speech.kokoro is not None:
                done = board.speech.kokoro.installed
                board.speech.kokoro.start_install()
                note = "The AI voices are here already." if done else ""
        elif row == "narrator":
            if key in ("LEFT", "RIGHT", "ENTER", " "):
                config[row] = not config.get(row)
                _changed()
                _try(row)
        elif row in ("gm_voice", "speech") and key in ("ENTER", " ") and not config.get("narrator"):
            note = "The voice narrator is off."
        elif row == "gm_voice" and key in ("LEFT", "RIGHT"):
            voices = list(GM_VOICES)
            at = voices.index(str(config.get(row, SOUND_DEFAULTS[row])))
            config[row] = voices[(at + (-1 if key == "LEFT" else 1)) % len(voices)]
            _changed()
            _try(row)
        elif row == "music_source":
            if key in ("LEFT", "RIGHT", "ENTER", " "):
                config[row] = MIDI if config.get(row, ALBUM) == ALBUM else ALBUM
                _changed()
                if config[row] == ALBUM and board is not None and not board.tape.available:
                    note = "This needs the programs mpv and yt-dlp, which were not found here."
        elif row in _USUAL:
            if key in ("ENTER", " "):
                before = str(config.get(row) or "")
                words = clean_words(
                    prompt_line(
                        screen,
                        _ROWS[selected][1],
                        "An artist, a style or a mood, as you would search on YouTube:",
                        hint="Empty: the usual music.",
                        limit=MOST_WORDS,
                        text=before,
                        tick=tick,
                    )
                )
                if words != before:
                    config[row] = words
                    _changed()
                    note = choice_note(config, board, row.removeprefix("music_"), words)
        elif row == "music_style":
            if key in ("LEFT", "RIGHT", "ENTER", " "):
                names = [AUTO, *styles()]
                now = str(config.get(row, AUTO))
                at = names.index(now) if now in names else 0
                config[row] = names[(at + (-1 if key == "LEFT" else 1)) % len(names)]
                _changed()
        elif row == "pieces":
            if key == "ENTER":
                note = menu.compose() if menu is not None else "Only in a running game."
        elif row == "new_sounds":
            if key in ("LEFT", "RIGHT", "ENTER", " "):
                config[row] = not config.get(row, True)
                _changed()
        elif row == "voices":
            if key == "ENTER":
                note = menu.ask() if menu is not None else "Only in a running game."
        elif key in ("LEFT", "RIGHT"):
            config[row] = max(0, min(_BAR, config.get(row, 0) + (1 if key == "RIGHT" else -1)))
            _changed()
            if row != "music":  # The running tune already tells.
                _try(row)
        elif key in ("ENTER", " "):
            _try(row)
