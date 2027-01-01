"""Animated ASCII-art and evolving story screen shown during Genesis AI generation."""

from __future__ import annotations

import asyncio
import re
import textwrap
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from udom.engine.rng import Rng
from udom.ui.deco import get_active_deco, is_visual_deco, resolve_world_deco
from udom.ui.keymap import menu_key
from udom.ui.screen import Screen
from udom.ui.views.frame import render_fairy_frame
from udom.ui.views.genesis import GenesisConfig
from udom.ui.views.loading_scene import LoadingScene, draw_scene
from udom.ui.views.quit import QUIT_HINT, LeaveGame, ask_to_leave

_SPINNER = "|/-\\"

_STAGE_LABELS: dict[str, tuple[int, str]] = {
    "concept": (1, "Dreaming the World"),
    "ruleset": (2, "Forging World Laws"),
    "pantheon": (3, "Naming the Pantheon"),
    "content": (4, "Filling the World"),
    "backstory": (5, "Weaving Your Origins"),
    "done": (4, "World Awakens"),
}

_ART_SCENES: dict[str, tuple[str, list[list[str]]]] = {
    "drowned": (
        "cyan",
        [
            [
                "             /\\       .  o  .         /\\              ",
                "    o       /  \\    ~~~~~~~~~~~      /  \\      o      ",
                "   ~~~     / [] \\  ~~~   |   ~~~    / [] \\    ~~~     ",
                "  ~~~~~   /______\\  o   /|\\   o    /______\\  ~~~~~    ",
                " ~~~~~~~~   ||||   ~~~ / | \\ ~~~     ||||   ~~~~~~~~  ",
                "  .  o  .   ||||   ~~~   |   ~~~     ||||   .  o  .   ",
                "  ~~~   ~~~~||||~~~~~~~ /|\\ ~~~~~~~~||||~~~~   ~~~    ",
                " ~~~~~~~~~~~||||~~~~~~~~~~~~~~~~~~~~||||~~~~~~~~~~~~  ",
            ],
            [
                "        o    /\\     .  ~  o  .        /\\     .        ",
                "   ~~~      /  \\   ~~~~~~~~~~~~      /  \\    ~~~      ",
                "  ~~~~~    / [] \\   ~~~  |  ~~~     / [] \\  ~~~~~     ",
                " ~~~~~~~  /______\\  ~~~ /|\\ ~~~    /______\\~~~~~~~    ",
                "  .  o  .   ||||   o   / | \\   o     ||||   .  o  .   ",
                " ~~~~~~~~   ||||   ~~~   |   ~~~     ||||   ~~~~~~~~  ",
                "   ~~~  ~~~~||||~~~~~~~ /|\\ ~~~~~~~~||||~~~~   ~~~    ",
                " ~~~~~~~~~~~||||~~~~~~~~~~~~~~~~~~~~||||~~~~~~~~~~~~  ",
            ],
        ],
    ),
    "clockwork": (
        "yellow",
        [
            [
                "        .--.          _..---.._          .--.         ",
                "      .' ++ '.     .-'  \\ | /  '-.     .' ++ '.       ",
                "     /  +() + \\   /    --(*)--    \\   /  +() + \\      ",
                "     |   ||   |   |  |  / | \\  |  |   |   ||   |      ",
                "     \\  +  + /    \\   '--===--'   /    \\  +  + /      ",
                "      '. ++ .'     '-.._  |  _..-'      '. ++ .'      ",
                "        '--'           _|===|_            '--'        ",
                "                 _____/_______\\_____                  ",
            ],
            [
                "        .--.          _..---.._          .--.         ",
                "      .' xx '.     .-'   \\|/   '-.     .' xx '.       ",
                "     /  x() x \\   /    --(+)--    \\   /  x() x \\      ",
                "     |   ==   |   |  |   /|\\   |  |   |   ==   |      ",
                "     \\  x  x /    \\   '--===--'   /    \\  x  x /      ",
                "      '. xx .'     '-.._  |  _..-'      '. xx .'      ",
                "        '--'           _|===|_            '--'        ",
                "                 _____/_______\\_____                  ",
            ],
        ],
    ),
    "ashen": (
        "red",
        [
            [
                "       .      *          ___          .      *        ",
                "    *     .             /   \\      *     .       .    ",
                "        .       _      |  X  |           _    *       ",
                "   ~~~ .      _/ \\     | / \\ |   .     _/ \\       ~~~ ",
                " ~~~~~~      /    \\____|_____|____    /    \\   ~~~~~~ ",
                "     .      /  /\\  \\   \\     /   /\\  /      \\    .    ",
                "  ~~~~~~~~~/__/  \\__\\___\\___/___/__\\/________\\~~~~~~  ",
                "  - - . - . - . - . - . - . - . - . - . - . - . - -   ",
            ],
            [
                "    .      *      .      ___      .      *      .     ",
                "       .       *        /   \\        .       *        ",
                "  *             _      |  |  |           _       .    ",
                "    ~~~       _/ \\     | / \\ |   *     _/ \\    ~~~    ",
                "  ~~~~~~     /    \\____|_____|____    /    \\ ~~~~~~   ",
                "       .    /  /\\  \\   \\     /   /\\  /      \\    *    ",
                "  ~~~~~~~~~/__/  \\__\\___\\___/___/__\\/________\\~~~~~~  ",
                "  . - . - . - . - . - . - . - . - . - . - . - . - .   ",
            ],
        ],
    ),
    "fungal": (
        "magenta",
        [
            [
                "        *        .----.          *       .            ",
                "     .         .'  o   '.              .---.     *    ",
                "        .---. /  o   o   \\    .      .'  o  '.        ",
                "      .' o   '|___________|  *       |_______|    .   ",
                "      |_______|    | |                  | |           ",
                "   *     | |       | |     .--.         | |    *      ",
                "         | |    ___| |____/  o \\________| |___        ",
                "  ..::.._| |_..::..| |..::\\____/..::..__| |__..::..   ",
            ],
            [
                "     .           .----.     *           .        *    ",
                "        *      .'  O   '.              .---.          ",
                "   .    .---. /  o   O   \\      *    .'  O  '.    .   ",
                "      .' O   '|___________|  .       |_______|        ",
                "      |_______|    | |                  | |     *     ",
                "         | |       | |     .--.         | |           ",
                "   *     | |    ___| |____/  O \\________| |___   .    ",
                "  ::..::_| |_::..::| |::..\\____/::..::__| |__::..::   ",
            ],
        ],
    ),
    "frozen": (
        "cyan",
        [
            [
                "     *       .      +     /\\     +      .       *     ",
                "        .        *       /  \\       *        .        ",
                "   .       ___          /____\\          ___       .   ",
                "          /   \\   ___   | ++ |   ___   /   \\          ",
                "    *    | RIP | /   \\  | || |  /   \\ |  +  |    *    ",
                "         |_____||  +  | | || | | RIP ||_____|         ",
                "  ~~~~~~/       \\_____/========\\_____/       \\~~~~~~  ",
                "  *  * /_____________________________________\\ *  *   ",
            ],
            [
                "        *       .   +     /\\     +   .       *        ",
                "   *        .        *   /  \\   *        .        *   ",
                "       .   ___          /____\\          ___   .       ",
                "          /   \\   ___   | ++ |   ___   /   \\          ",
                "    .    | RIP | /   \\  | || |  /   \\ |  +  |    .    ",
                "         |_____||  +  | | || | | RIP ||_____|         ",
                "  ~~~~~~/       \\_____/========\\_____/       \\~~~~~~  ",
                "   *  */_____________________________________\\*  *    ",
            ],
        ],
    ),
    "sky": (
        "cyan",
        [
            [
                "       .--.                      .--.      /          ",
                "    .-(    ).     ___         .-(    ).   /  ~~~      ",
                "   (___.__)__)   /   \\       (___.__)__)    ~~~~~     ",
                "                /_____\\   ===   ______                ",
                "   ______  ===  \\  v  /        \\  vv  /   ===   ___   ",
                "  \\  vv  /       '---'          '----'         /   \\  ",
                "   '----'     ~~~         *         ~~~        \\___/  ",
                "         ~  ~   ~  ~  ~  ~  ~  ~  ~  ~  ~             ",
            ],
            [
                "         .--.                      .--.        /      ",
                "      .-(    ).     ___         .-(    ).     / ~~~   ",
                "     (___.__)__)   /   \\       (___.__)__)     ~~~~~  ",
                "                  /_____\\   ===   ______              ",
                "   ______  ===    \\  v  /        \\  vv  /   ===  ___  ",
                "  \\  vv  /         '---'          '----'        /   \\ ",
                "   '----'     ~  ~         /         ~  ~       \\___/ ",
                "           ~  ~   ~  ~  ~  ~  ~  ~  ~  ~  ~           ",
            ],
        ],
    ),
    "dying_sun": (
        "yellow",
        [
            [
                "                 \\     |     /                        ",
                "              .    ' .---. '    .                     ",
                "           --    .-'  ###  '-.    --                  ",
                "                /   #######   \\                       ",
                "        _______|_______________|_______               ",
                "     .-'   ~  ~                 ~  ~   '-.            ",
                "   .'  /\\          ___    /\\          /\\  '.          ",
                "  /___/__\\________/___\\__/__\\________/__\\___\\         ",
            ],
            [
                "                   \\   |   /                          ",
                "               ' .   .---.   . '                      ",
                "            -    .-'  ###  '-.    -                   ",
                "                /   ##   ##   \\                       ",
                "        _______|_______________|_______               ",
                "     .-'    ~  ~               ~  ~    '-.            ",
                "   .'  /\\          ___    /\\          /\\  '.          ",
                "  /___/__\\________/___\\__/__\\________/__\\___\\         ",
            ],
        ],
    ),
    "feral": (
        "green",
        [
            [
                "     /\\   /\\            _____            /\\   /\\      ",
                "    /  \\ /  \\         .' (o) '.         /  \\ /  \\     ",
                "   /_  _\\_  _\\       /  / | \\  \\       /_  _\\_  _\\    ",
                "     ||   ||        |  |  =  |  |        ||   ||      ",
                "     ||   ||   (\\_/) \\  \\ | /  / (\\_/)   ||   ||      ",
                "   __||___||___(o.o)__'._____.'__(o.o)___||___||__    ",
                "   ==||===||===(> <)====|===|====(> <)===||===||==    ",
                "  '\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'   ",
            ],
            [
                "     /\\   /\\            _____            /\\   /\\      ",
                "    /  \\ /  \\         .' (*) '.         /  \\ /  \\     ",
                "   /_  _\\_  _\\       /  / | \\  \\       /_  _\\_  _\\    ",
                "     ||   ||        |  |  =  |  |        ||   ||      ",
                "     ||   ||   (\\_/) \\  \\ | /  / (\\_/)   ||   ||      ",
                "   __||___||___(O.O)__'._____.'__(O.O)___||___||__    ",
                "   ==||===||===(> <)====|===|====(> <)===||===||==    ",
                "  \"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"'\"   ",
            ],
        ],
    ),
    "default": (
        "white",
        [
            [
                "        .       ~     ___     ~       .               ",
                "     ~     .         /   \\         .     ~            ",
                "           ~    .   |  *  |   .    ~                  ",
                "      .             | / \\ |             .             ",
                "        ~    _______|_____|_______    ~               ",
                "            /_____________________\\                   ",
                "     ~  ~  |   ===  UNWRITTEN  === |  ~  ~            ",
                "   .  ~  ~ |_______________________| ~  ~  .          ",
            ],
            [
                "     ~       .     ~  ___  ~     .       ~            ",
                "        .     ~      /   \\      ~     .               ",
                "      .     ~   .   |  +  |   .   ~     .             ",
                "        ~           | / \\ |           ~               ",
                "     .       _______|_____|_______       .            ",
                "            /_____________________\\                   ",
                "   ~  ~    |   ===  UNWRITTEN  === |    ~  ~          ",
                "     . ~ ~ |_______________________| ~ ~ .            ",
            ],
        ],
    ),
}

_THEME_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("drown", "water", "sea", "ocean", "tide", "salt", "spire", "flood"), "drowned"),
    (("clock", "gear", "brass", "iron", "machine", "theocracy", "debt", "steam"), "clockwork"),
    (("ash", "cinder", "fire", "ember", "volcan", "steppe", "flame", "burn"), "ashen"),
    (("fung", "spore", "mushroom", "mycel", "underdark", "cave", "glow"), "fungal"),
    (("ice", "frost", "snow", "frozen", "necrop", "tomb", "dead", "bone", "grave"), "frozen"),
    (("sky", "cloud", "island", "archipel", "storm", "wind", "air", "float"), "sky"),
    (("sun", "sand", "desert", "amber", "dusk", "twilight", "dune", "dying"), "dying_sun"),
    (("feral", "forest", "beast", "wild", "god", "blood", "hunt", "jungle"), "feral"),
)


_CONTENT_NAMES = {
    "people": "Peoples and classes",
    "items": "Gear",
    "monsters": "Creatures",
    "places": "Places",
}
_PROBLEM_NAMES = {
    "timeout": "no answer in time",
    "subprocess_timeout": "no answer in time",
    "cancelled": "cancelled",
    "skipped_by_user": "Skipped, the rest uses The Old Law",
}
LOG_COLORS = {"start": "cyan", "done": "green", "problem": "red", "info": "white"}


@dataclass(frozen=True)
class LogEntry:
    """One line of the generation log, timed from the start of the generation."""

    at_s: float
    text: str
    kind: str = "info"


def describe_genesis_event(event: str, payload: dict[str, Any]) -> tuple[str, str] | None:
    """Return the ``(text, kind)`` log line for a generation event, or ``None``."""
    detail = str(payload.get("detail", "")).rstrip(".")
    if event in ("concept_start", "ruleset_start", "ruleset_repair", "pantheon_start"):
        return (detail, "start") if detail else None
    if event == "concept_done":
        concept = payload.get("world_concept") or {}
        return f"World concept ready: {concept.get('name', 'unnamed')}", "done"
    if event == "deco_checked":
        d_theme = str(payload.get("deco_theme", "glitter"))
        d_in = str(payload.get("inner_color", "?"))
        d_out = str(payload.get("outer_color", "?"))
        ok = bool(payload.get("ok", True))
        return (
            f"Frame deco ({d_theme}: {d_in}/{d_out}) "
            f"{'verified' if ok else 'repaired'}",
            "done" if ok else "problem",
        )
    if event == "visual_theme_done":
        made = "designed" if payload.get("designed") else "mixed from the world's palette"
        return f"Visual theme {made}: {payload.get('name', '?')}", "done"
    if event == "scene_done":
        how = "taken from an earlier game" if payload.get("reused") else "drawn"
        return f"Loading picture {how}", "done"
    if event == "law_done":
        return f"Law sealed: {payload.get('title', '?')}", "done"
    if event == "ruleset_done":
        if payload.get("used_fallback"):
            return "Laws: using The Old Law", "problem"
        return f"Laws validated: {len(payload.get('laws', ()))} in force", "done"
    if event == "pantheon_done":
        names = [str(g.get("name", "?")) for g in payload.get("pantheon", ())]
        return f"Gods named: {', '.join(names)}", "done"
    if event == "content_part":
        part = str(payload.get("part", ""))
        label = _CONTENT_NAMES.get(part, part.replace("_", " ").capitalize() or "Content")
        count = f"{payload.get('done')}/{payload.get('total')}"
        if not payload.get("named", 1):
            return f"{label}: kept the stock names ({count})", "problem"
        return f"{label} ready ({count})", "done"
    if event == "content_done":
        stock = payload.get("stock_parts") or ()
        if stock:
            return f"World filled, stock names remain in: {', '.join(stock)}", "problem"
        return "World filled", "done"
    if event == "problem":
        text = str(payload.get("text", "")).strip()
        head, sep, tail = text.rpartition(": ")
        return head + sep + _PROBLEM_NAMES.get(tail, tail), "problem"
    return None


@dataclass
class GenesisProgress:
    """Thread-safe progress snapshot shared between Genesis tasks and the UI loop."""

    stage: str = "concept"
    stage_num: int = 1
    total_stages: int = 3
    detail: str = "Listening to the first silence..."
    world_concept: dict[str, Any] | None = None
    pantheon: list[dict[str, Any]] = field(default_factory=list)
    used_fallback: bool = False
    skip_requested: bool = False
    scene: LoadingScene | None = None
    log: list[LogEntry] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def update(
        self,
        *,
        stage: str | None = None,
        stage_num: int | None = None,
        total_stages: int | None = None,
        detail: str | None = None,
        world_concept: dict[str, Any] | None = None,
        pantheon: list[dict[str, Any]] | None = None,
        used_fallback: bool | None = None,
        scene: LoadingScene | None = None,
    ) -> None:
        with self._lock:
            if stage is not None:
                self.stage = stage
            if stage_num is not None:
                self.stage_num = stage_num
            if total_stages is not None:
                self.total_stages = total_stages
            if detail is not None:
                self.detail = detail
            if world_concept is not None:
                self.world_concept = dict(world_concept)
            if pantheon is not None:
                self.pantheon = [dict(g) for g in pantheon]
            if used_fallback is not None:
                self.used_fallback = used_fallback
            if scene is not None:
                self.scene = scene

    def add_log(self, text: str, kind: str = "info") -> None:
        """Append a line to the generation log."""
        entry = LogEntry(time.monotonic() - self.started, " ".join(text.split()), kind)
        with self._lock:
            self.log.append(entry)

    def record(self, event: str, payload: dict[str, Any]) -> None:
        """Log a generation event, if it's worth a line."""
        line = describe_genesis_event(event, payload)
        if line is not None:
            self.add_log(*line)

    def request_skip(self) -> None:
        with self._lock:
            self.skip_requested = True
            self.detail = "Skipping to The Old Law..."

    def is_skip_requested(self) -> bool:
        with self._lock:
            return self.skip_requested

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "stage": self.stage,
                "stage_num": self.stage_num,
                "total_stages": self.total_stages,
                "detail": self.detail,
                "world_concept": dict(self.world_concept) if self.world_concept else None,
                "pantheon": [dict(g) for g in self.pantheon],
                "used_fallback": self.used_fallback,
                "skip_requested": self.skip_requested,
                "scene": self.scene,
                "log": list(self.log),
            }


def select_ascii_art(theme: str) -> tuple[str, list[list[str]]]:
    """Return ``(color, frames)`` for ``theme`` using exact/keyword matching."""
    low = theme.strip().lower()
    for keywords, key in _THEME_KEYWORDS:
        if any(kw in low for kw in keywords):
            return _ART_SCENES[key]
    return _ART_SCENES["default"]


def _split_into_slides(
    heading: str,
    text: str,
    max_chars: int = 240,
) -> list[tuple[str, str]]:
    """Split prose on sentence boundaries into readable slides of <= ``max_chars``."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    chunks: list[str] = []
    cur = ""
    for sent in sentences:
        if not cur:
            cur = sent
        elif len(cur) + 1 + len(sent) <= max_chars:
            cur = f"{cur} {sent}"
        else:
            chunks.append(cur)
            cur = sent
    if cur:
        chunks.append(cur)
    if len(chunks) <= 1:
        return [(heading, chunks[0])]
    total = len(chunks)
    return [(f"{heading} ({i + 1}/{total})", chunk) for i, chunk in enumerate(chunks)]


def compute_read_time_s(
    text: str,
    *,
    base_s: float = 5.0,
    wpm: float = 140.0,
) -> float:
    """Return a comfortable auto-advance reading duration clamped to ``[10.0, 28.0]`` s."""
    words = len(text.split())
    wps = max(0.5, wpm / 60.0)
    return max(10.0, min(28.0, base_s + (words / wps)))


def build_genesis_story(
    config: GenesisConfig,
    progress: GenesisProgress | None = None,
) -> list[tuple[str, str]]:
    """Build evolving ``(heading, paragraph)`` story pages from selections and live AI output."""
    rng = Rng(config.seed)
    openers = (
        "Before the first map is inked,",
        "In the quiet breath before names take root,",
        "Where parchment still waits for footprints,",
    )
    opener = rng.choice(openers)

    tone_lines = {
        "whimsical": (
            "Odd bargains, bright hazards, and clever ruins wait around every bend. "
            "Even the sternest altar may appreciate a daring jest."
        ),
        "heroic": (
            "Oaths still carry weight across this frontier. Great deeds will echo "
            "longer than shadows, and the brave rarely walk forgotten."
        ),
        "grim": (
            "Mercy is scarce and iron remembers every debt. What survives here "
            "does so by vigilance, grit, and hard bargains with the unseen."
        ),
    }
    length_lines = {
        "short": (
            "A focused chronicle lies ahead: brisk delves, sharp choices, "
            "and a swift reckoning beneath the unwritten sky."
        ),
        "standard": (
            "A full ballad stretches across the mist: towns to shelter in, "
            "deep vaults to unseal, and shifting laws to test your will."
        ),
        "long": (
            "An epic expanse unfolds beyond the first crossroads: distant reaches, "
            "layered rivalries, and gods who keep very long ledgers."
        ),
    }

    pages: list[tuple[str, str]] = []
    snap = progress.snapshot() if progress is not None else {}
    wc = snap.get("world_concept")
    pantheon = snap.get("pantheon") or []

    if isinstance(wc, dict) and wc.get("premise"):
        wname = str(wc.get("name") or config.theme)
        premise = str(wc.get("premise", "")).strip()
        cosmo = str(wc.get("cosmology", "")).strip()
        if premise:
            pages.extend(_split_into_slides(f"World Revealed: {wname}", premise, max_chars=240))
        if cosmo:
            pages.extend(_split_into_slides("How This World Works", cosmo, max_chars=240))
        conflicts = wc.get("seed_conflicts")
        if isinstance(conflicts, list) and conflicts:
            summary = " ".join(f"({i + 1}) {c}" for i, c in enumerate(conflicts[:3]))
            pages.extend(_split_into_slides("Whispered Conflicts", summary, max_chars=240))

    prologue = (
        f"{opener} a wholly unwritten world takes shape out of the void. "
        if config.surprise and not wc
        else f"{opener} a world takes shape from '{config.theme}'. "
    )
    pages.append(
        (
            "Prologue",
            prologue + "No lore existed until you asked for it; only what you live will endure.",
        )
    )
    pages.append(
        (
            f"Omen of a {config.tone.title()} Age",
            tone_lines.get(config.tone, tone_lines["grim"]),
        )
    )
    pages.append(
        (
            f"A {config.run_length.title()} Chronicle",
            length_lines.get(config.run_length, length_lines["standard"])
            + f" (World seed {config.seed}.)",
        )
    )
    pages.append(
        (
            "The Unwritten Pact",
            "The laws of reality are being forged now as declarative world edicts. "
            "Once set, only a prayer at an altar may ever ask the heavens to bend them.",
        )
    )

    if pantheon:
        gods_txt = ", ".join(
            f"{g.get('name', g.get('id', '?'))} ({g.get('domain', 'unknown')})"
            for g in pantheon[:5]
        )
        pages.append(("The Rising Pantheon", f"First voices stir above the stone: {gods_txt}."))

    return pages


def _log_line(entry: LogEntry) -> str:
    mark = {"start": "..", "done": "ok", "problem": "!!"}.get(entry.kind, "--")
    return f"{int(entry.at_s) // 60:02d}:{int(entry.at_s) % 60:02d} {mark} {entry.text}"


def _draw_full_log(screen: Screen, log: list[LogEntry], top: int, bottom: int, back: int) -> None:
    """Draw the wrapped log between two rows, ``back`` lines up from the newest."""
    lines: list[tuple[str, str]] = []
    for entry in log:
        wrapped = textwrap.wrap(
            _log_line(entry), width=max(20, screen.width - 6), subsequent_indent=" " * 9
        )
        lines.extend((line, LOG_COLORS.get(entry.kind, "white")) for line in wrapped)
    room = max(1, bottom - top)
    end = max(min(room, len(lines)), len(lines) - back)
    for y, (line, color) in enumerate(lines[max(0, end - room) : end]):
        screen.put(3, top + y, line, color)
    if not lines:
        screen.put(3, top, "Nothing logged yet.", "grey")


def _draw_story(
    screen: Screen,
    scene: LoadingScene | None,
    bundled: tuple[str, list[str]],
    page: tuple[str, str],
    log: list[LogEntry],
    elapsed_s: float,
    page_label: str,
    *,
    top: int = 2,
    left: int = 3,
    width: int | None = None,
    bottom: int | None = None,
) -> None:
    """Draw the scene, the story page, and the newest log lines inside the frame box."""
    inner_w = max(20, width if width is not None else screen.width - 6)
    limit_y = bottom if bottom is not None else screen.height - 3
    if scene is not None:
        # Timed by the clock, so key presses don't speed up the animation.
        # The log gets its room from two rows of sky.
        rows = max(4, limit_y - top - 4 - (2 if log else 0))
        story_top = top + 1 + draw_scene(screen, scene, int(elapsed_s * 4), top, rows)
    else:
        # Bundled scene until the AI has drawn one for this theme.
        color, art = bundled
        max_art = max(1, min(9, limit_y - top - 5))
        for i, line in enumerate(art[:max_art]):
            row_y = top + i
            if row_y >= limit_y:
                break
            clipped = line[:inner_w]
            start_x = left + max(0, (inner_w - len(clipped)) // 2)
            screen.put(start_x, row_y, clipped, color, bold=(i < 2))
        story_top = min(top + max_art + 1, max(top, limit_y - 5))

    # Story heading & wrapped text (capped at 84 columns for comfortable reading).
    heading, body = page
    wrap_w = min(inner_w, 84)
    text_x = left + max(0, (inner_w - wrap_w) // 2)
    head_line = f"--- {heading} ({page_label}) ---"
    screen.put(text_x, story_top, head_line[:wrap_w], "yellow", bold=True)
    lines = textwrap.wrap(body, width=wrap_w)[: max(1, limit_y - (story_top + 1))]
    for idx, line in enumerate(lines):
        if story_top + 1 + idx < limit_y:
            screen.put(text_x, story_top + 1 + idx, line, "white")

    free = limit_y - (story_top + 1 + len(lines))
    tail = log[-min(4, free) :] if free > 0 else []
    for idx, entry in enumerate(tail):
        screen.put(
            text_x,
            limit_y - len(tail) + idx,
            _log_line(entry)[:wrap_w],
            LOG_COLORS.get(entry.kind, "white"),
            dim=idx < len(tail) - 1,
        )


def render_genesis_screen(
    screen: Screen,
    config: GenesisConfig,
    progress: GenesisProgress,
    elapsed_s: float,
    frame_idx: int = 0,
    page_idx: int = 0,
    *,
    manual_mode: bool = False,
    show_log: bool = False,
    log_back: int = 0,
) -> int:
    """Draw the animated art, the story and the newest log lines inside a themed frame."""
    snap = progress.snapshot()
    wc = snap.get("world_concept")
    title_name = (
        str(wc["name"])
        if isinstance(wc, dict) and wc.get("name")
        else ("An Unwritten World" if config.surprise else config.theme)
    )
    deco = resolve_world_deco(
        wc if isinstance(wc, dict) else None,
        setting="auto",
        theme_text=title_name,
        seed=config.seed,
    )
    chosen = get_active_deco()
    if chosen is not None and is_visual_deco(chosen.theme):
        deco = chosen
    color, frames = select_ascii_art(title_name if wc else config.theme)
    art = frames[frame_idx % len(frames)]
    pages = build_genesis_story(config, progress)
    total_pages = max(1, len(pages))
    heading, body = pages[page_idx % total_pages]

    mode_tag = " (manual)" if manual_mode else ""
    footer = (
        f"[<-/->] page  [SPACE] next  [l] log  [s] skip to The Old Law  {QUIT_HINT}{mode_tag}"
    )
    if show_log:
        footer = f"[UP/DN] scroll  [l/ESC] back  [s] skip to The Old Law  {QUIT_HINT}"

    box = render_fairy_frame(
        screen,
        f"Genesis: {title_name}",
        tick=frame_idx,
        motif="portal",
        deco_theme=deco.theme,
        inner_color=deco.inner_color,
        outer_color=deco.outer_color,
        bottom_margin=2,
        footer=footer,
    )
    meta = f"[{config.tone} · {config.run_length}]"
    meta_y = box.top - 1 if box.top >= 3 else box.top
    if box.width > len(meta) + 2:
        screen.put(box.left + box.width - len(meta), meta_y, meta, deco.outer_color)

    log = snap["log"]
    if show_log:
        screen.put(box.left, box.top, "--- Generation Log ---", "yellow", bold=True)
        _draw_full_log(screen, log, box.top + 1, box.top + box.height, log_back)
    else:
        _draw_story(
            screen,
            snap["scene"],
            (color, art),
            (heading, body),
            log,
            elapsed_s,
            f"{(page_idx % total_pages) + 1}/{total_pages}",
            top=box.top,
            left=box.left,
            width=box.width,
            bottom=box.top + box.height,
        )

    # Status bar on row h - 2 (just above footer).
    spin = _SPINNER[frame_idx % len(_SPINNER)]
    stage_num, default_label = _STAGE_LABELS.get(str(snap["stage"]), (1, "Shaping World"))
    stage_num = int(snap.get("stage_num") or stage_num)
    total_stages = int(snap.get("total_stages") or 3)
    mins = int(elapsed_s) // 60
    secs = int(elapsed_s) % 60
    status = (
        f" {spin} [{stage_num}/{total_stages}] {default_label}  "
        f"({mins:02d}:{secs:02d})  {snap['detail']}"
    )
    screen.put(0, screen.height - 2, status[: screen.width], "green" if wc else "yellow")
    screen.refresh()
    return total_pages


def run_with_genesis_screen[T](
    screen: Screen,
    config: GenesisConfig,
    coro_factory: Callable[[GenesisProgress], Awaitable[T]],
    *,
    progress: GenesisProgress | None = None,
    on_skip: Callable[[], None] | None = None,
    tick_s: float = 0.25,
    auto_advance_s: float | None = None,
    loss: str = "This world isn't finished and will be lost.",
) -> T:
    """Run ``coro_factory(progress)`` in a background thread while animating the screen.

    Q leaves the game, and the question before that warns about the ``loss``.
    """
    prog = progress or GenesisProgress()
    box: dict[str, Any] = {"result": None, "error": None}

    def _trigger_skip() -> None:
        prog.request_skip()
        if on_skip is not None:
            on_skip()

    def _worker() -> None:
        try:
            box["result"] = asyncio.run(coro_factory(prog))
        except BaseException as exc:  # Propagate back to main thread after exit.
            box["error"] = exc

    thread = threading.Thread(target=_worker, name="udom-genesis", daemon=True)
    thread.start()

    poll_fn = getattr(screen, "poll_key", None)
    t0 = time.monotonic()
    last_advance = t0
    frame_idx = 0
    page_idx = 0
    manual_mode = False
    show_log = False
    log_back = 0
    saw_concept = bool(prog.snapshot().get("world_concept"))

    try:
        while thread.is_alive():
            now = time.monotonic()
            elapsed = now - t0
            snap = prog.snapshot()
            if not saw_concept and snap.get("world_concept"):
                saw_concept = True
                if not manual_mode:
                    page_idx = 0  # Jump to newly revealed AI world page unless reader took over.
                    last_advance = now

            pages = build_genesis_story(config, prog)
            total_pages = render_genesis_screen(
                screen,
                config,
                prog,
                elapsed,
                frame_idx=frame_idx,
                page_idx=page_idx,
                manual_mode=manual_mode,
                show_log=show_log,
                log_back=log_back,
            )
            frame_idx += 1

            key: str | None = None
            if callable(poll_fn):
                key = poll_fn(int(max(10, tick_s * 1000)))
                key = menu_key(key) if key else None
            else:
                time.sleep(tick_s)

            if key == "Q":
                ask_to_leave(screen, loss)
                last_advance = time.monotonic()
            elif key == "l" or (show_log and key == "ESC"):
                show_log = not show_log
                log_back = 0
                last_advance = now
            elif show_log and key in ("UP", "SCROLL_UP"):
                log_back = min(log_back + 1, 4 * len(snap["log"]))
            elif show_log and key in ("DOWN", "SCROLL_DOWN"):
                log_back = max(0, log_back - 1)
            elif key in (" ", "n", "RIGHT", "ENTER"):
                page_idx = (page_idx + 1) % total_pages
                manual_mode = True
                last_advance = now
            elif key in ("p", "LEFT"):
                page_idx = (page_idx - 1) % total_pages
                manual_mode = True
                last_advance = now
            elif key in ("s", "ESC"):
                _trigger_skip()
            elif not manual_mode and not show_log:
                current_body = pages[page_idx % total_pages][1] if pages else ""
                dwell = (
                    auto_advance_s
                    if auto_advance_s is not None and auto_advance_s > 0
                    else compute_read_time_s(current_body)
                )
                if (now - last_advance) >= dwell:
                    page_idx = (page_idx + 1) % total_pages
                    last_advance = now
    except (KeyboardInterrupt, LeaveGame):
        _trigger_skip()
        thread.join(timeout=1.0)
        raise

    thread.join()
    if box["error"] is not None:
        raise box["error"]
    return box["result"]
