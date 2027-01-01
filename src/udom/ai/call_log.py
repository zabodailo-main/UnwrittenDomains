"""Keep what the game asked the AI, and what came back, in the run's folder.

Every finished call is one line of ``ai_calls.jsonl``. The Settings screen shows them. The file
stays on this computer, and trouble with it never reaches the game.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from udom.ai.sessions import SESSIONS_DIR

CALLS_FILE = "ai_calls.jsonl"
_MAX_BYTES = 8_000_000
_MAX_TEXT = 60_000

# What each kind of request is for, in the words of the player, and the task it belongs to.
JOBS: dict[str, tuple[str, str]] = {
    "gm_chat": ("Chat answer", "gm"),
    "gm_order": ("Order to the hero", "gm"),
    "dialogue_turn": ("Talk with a person", "gm"),
    "gm_outcome": ("Outcome of a deed", "gm"),
    "gm_commentary": ("Comment", "flavor"),
    "luck_tricks": ("Tricks of luck", "flavor"),
    "epilogue": ("Epilogue", "flavor"),
    "world_concept": ("Idea of the world", "genesis"),
    "genesis_law": ("Law of the world", "genesis"),
    "ruleset_code": ("Rules of the world", "genesis"),
    "pantheon": ("Gods", "genesis"),
    "genesis_content": ("People and things", "genesis"),
    "loading_scene": ("Loading scene", "genesis"),
    "visual_theme": ("Look of the world", "genesis"),
    "level_growth": ("Monsters and items", "content"),
    "creature_voices": ("Voices of creatures", "sound"),
    "place_sounds": ("Sounds of a place", "sound"),
    "world_music": ("Music of the world", "sound"),
    "law_patch": ("Answered prayer", "law_patch"),
    "flavor": ("Names of places", "minor"),
    "theme_ideas": ("Theme ideas", "minor"),
    "cursor_glitter": ("Cursor glitter", "minor"),
    "character_backstory": ("Backstory", "minor"),
    "weapon_hands": ("Weapon grips", "minor"),
    "picture_check": ("Check of a picture", "minor"),
    "picture": ("Drawing", "illustration"),
}


@dataclass(slots=True)
class Call:
    """One request to the AI with its answer."""

    at: float  # When it started, in seconds since the epoch.
    role: str
    kind: str
    model: str
    seconds: float = 0.0
    prompt: str = ""
    answer: str = ""
    error: str = ""
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def job(self) -> str:
        """What the call was for, in plain words."""
        if self.role == "autopilot":
            return "Autopilot decision"
        known = JOBS.get(self.kind)
        return known[0] if known else self.kind.replace("_", " ").capitalize()


class CallLog:
    """The calls of one run, in ``root``."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lock = threading.Lock()

    def add(self, call: Call) -> None:
        """Append ``call``. The oldest half goes when the file gets too large."""
        row = asdict(call)
        row["prompt"], row["answer"] = _shorten(call.prompt), _shorten(call.answer)
        try:
            data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8", "replace")
            with self._lock:
                path = self.root / CALLS_FILE
                self.root.mkdir(parents=True, exist_ok=True)
                if path.is_file() and path.stat().st_size + len(data) > _MAX_BYTES:
                    kept = path.read_bytes()[-(_MAX_BYTES // 2) :].partition(b"\n")[2]
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(kept)
                    os.replace(tmp, path)
                with path.open("ab") as out:
                    out.write(data)
        except (OSError, TypeError, ValueError):
            pass

    def read(self) -> list[Call]:
        """Return all calls, the newest first.

        Online calls from before this log existed come from the transcripts of ``agy``.
        """
        try:
            with self._lock:
                text = (self.root / CALLS_FILE).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        calls = [call for line in text.split("\n") if (call := _call_from(_json(line)))]
        first = min((c.at for c in calls), default=float("inf"))
        try:
            transcripts = sorted((self.root / SESSIONS_DIR).glob("*.jsonl"))
        except OSError:
            transcripts = []
        for path in transcripts:
            # Their times are whole seconds, so the first logged call can seem a little older.
            calls.extend(c for c in _transcript_calls(path) if c.at < first - 1.0)
        return sorted(calls, key=lambda c: c.at, reverse=True)


def make_call(
    role: str,
    kind: str,
    prompt: str,
    started: float,
    *,
    model: str = "",
    seconds: float = 0.0,
    data: object = None,
    raw: str = "",
    usage: Mapping[str, Any] | None = None,
    error: str | None = None,
) -> Call:
    """Build the record of a finished call. The answer is ``data``, or ``raw`` without any."""
    answer = raw if data is None else json.dumps(data, ensure_ascii=False, indent=2, default=str)
    return Call(
        at=started,
        role=role,
        kind=kind,
        model=model,
        seconds=round(seconds, 2),
        prompt=prompt,
        answer=answer,
        error=error or "",
        usage=_numbers(usage),
    )


def _shorten(text: str) -> str:
    if len(text) <= _MAX_TEXT:
        return text
    return f"{text[:_MAX_TEXT]}\n[... {len(text) - _MAX_TEXT} more characters]"


def _json(line: str) -> object:
    try:
        return json.loads(line)
    except (ValueError, RecursionError):
        return None


def _numbers(usage: object) -> dict[str, int]:
    if not isinstance(usage, Mapping):
        return {}
    return {str(k): int(v) for k, v in usage.items() if isinstance(v, int | float) and v > 0}


def _call_from(row: object) -> Call | None:
    if not isinstance(row, dict):
        return None
    try:
        return Call(
            at=float(row["at"]),
            role=str(row["role"]),
            kind=str(row["kind"]),
            model=str(row.get("model") or ""),
            seconds=float(row.get("seconds") or 0.0),
            prompt=str(row.get("prompt") or ""),
            answer=str(row.get("answer") or ""),
            error=str(row.get("error") or ""),
            usage=_numbers(row.get("usage")),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _transcript_calls(path: Path) -> list[Call]:
    """Return the calls in a transcript of ``agy``. A chat has one for each question."""
    kind = path.stem.partition("_")[2].rpartition("_")[0] or "call"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return []
    calls: list[Call] = []
    for line in lines:
        step = _json(line)
        if not isinstance(step, dict):
            continue
        at = _seconds(step.get("created_at"))
        content = str(step.get("content") or "")
        if step.get("type") == "USER_INPUT":
            _, mark, rest = content.partition("<USER_REQUEST>")
            prompt = rest.partition("</USER_REQUEST>")[0] if mark else content
            role = JOBS.get(kind, ("", "minor"))[1]
            calls.append(Call(at or 0.0, role, kind, "", prompt=prompt.strip()))
        elif step.get("source") == "MODEL" and calls:
            _add_step(calls[-1], step, at, content)
    return calls


def _add_step(call: Call, step: dict[str, Any], at: float | None, content: str) -> None:
    if at is not None:
        call.seconds = max(call.seconds, at - call.at)
    if step.get("type") != "PLANNER_RESPONSE":
        return
    call.model = str(step.get("model") or call.model)
    counts = _numbers(
        {name: step.get(name) for name in ("input_tokens", "output_tokens", "cache_read_tokens")}
    )
    for name, count in counts.items():
        call.usage[name] = call.usage.get(name, 0) + count
    tools = step.get("tool_calls")
    for tool in tools if isinstance(tools, list) else ():
        if isinstance(tool, dict) and tool.get("name") == "finish":
            call.answer = json.dumps(tool.get("args"), ensure_ascii=False, indent=2)
            return
    if content and not call.answer:
        call.answer = content


def _seconds(stamp: object) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except ValueError:
        return None
