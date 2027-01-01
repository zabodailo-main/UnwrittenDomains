"""Atomic save/load, deterministic state hashing, and permadeath archival."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from udom import __version__
from udom.ai.call_log import CALLS_FILE
from udom.ai.sessions import SESSIONS_DIR
from udom.config import graveyard_dir as default_graveyard_dir
from udom.config import saves_dir as default_saves_dir
from udom.engine.entities import EntityStore
from udom.engine.game import GameMessage, GameState
from udom.engine.level import Level, Overworld
from udom.engine.rng import RngManager
from udom.engine.skills import drop_invented_skills
from udom.gm.chat_subjects import place_old_messages
from udom.legacy.legends import export_legend
from udom.rules.api import API_VERSION
from udom.story.chronicle import to_jsonl as chronicle_to_jsonl


class PermadeathError(RuntimeError):
    """Raised when attempting to load a dead or archived permadeath run."""


def serialize_state(state: GameState) -> dict[str, Any]:
    """Convert ``GameState`` into a deterministic JSON-compatible dict."""
    return {
        "run_id": state.run_id,
        "seed": state.seed,
        "turn": state.turn,
        "player_id": state.player_id,
        "current_level_id": state.current_level_id,
        "entities": state.entities.to_dict(),
        "levels": {lid: lvl.to_dict() for lid, lvl in sorted(state.levels.items())},
        "overworld": state.overworld.to_dict() if state.overworld is not None else None,
        "rng": state.rng.to_dict(),
        "messages": [m.to_dict() for m in state.messages],
        "chronicle": [dict(ev) for ev in state.chronicle],
        "piety": {k: int(v) for k, v in sorted(state.piety.items())},
        "patron_god_id": state.patron_god_id,
        "altar_overrides": {
            str(k): str(v) for k, v in sorted(state.altar_overrides.items())
        },
        "alive": state.alive,
        "won": state.won,
        "cause_of_death": state.cause_of_death,
        "rules_version": state.rules_version,
        "world_name": state.world_name,
        "player_race": state.player_race,
        "player_class": state.player_class,
        "unread_messages": list(state.unread_messages),
        "next_dungeon_id": state.next_dungeon_id,
        "next_town_id": state.next_town_id,
        "near_death_warned": state.near_death_warned,
        "past_limit": state.past_limit,
        "budget": dict(state.budget),
        "offline_mode": state.offline_mode,
        "world_concept": dict(state.world_concept),
        "pantheon": list(state.pantheon),
        "story_threads": list(state.story_threads),
        "quests": [dict(q) for q in state.quests],
        "backstory": state.backstory,
        "codex_history": list(state.codex_history),
        "rules_dir": state.rules_dir,
        "god_mode": bool(state.god_mode),
        "gm_conversation_id": state.gm_conversation_id,
        "gm_chat_history": list(state.gm_chat_history),
        "gm_lore": list(state.gm_lore),
        "gm_last_usage": dict(state.gm_last_usage),
        "gm_commentary": state.gm_commentary,
    }


def deserialize_state(data: dict[str, Any]) -> GameState:
    """Restore ``GameState`` from ``serialize_state()`` output."""
    levels = {lid: Level.from_dict(ld) for lid, ld in data.get("levels", {}).items()}
    ow_raw = data.get("overworld")
    overworld = Overworld.from_dict(ow_raw) if ow_raw is not None else None
    state = GameState(
        run_id=str(data["run_id"]),
        seed=int(data["seed"]),
        turn=int(data.get("turn", 0)),
        player_id=int(data.get("player_id", 1)),
        current_level_id=str(data.get("current_level_id", "")),
        entities=EntityStore.from_dict(data.get("entities", {})),
        levels=levels,
        overworld=overworld,
        rng=RngManager.from_dict(data.get("rng", {"seed": data["seed"], "streams": {}})),
        messages=[GameMessage.from_dict(m) for m in data.get("messages", ())],
        chronicle=[dict(ev) for ev in data.get("chronicle", ())],
        piety={str(k): int(v) for k, v in data.get("piety", {}).items()},
        patron_god_id=(
            str(data["patron_god_id"]) if data.get("patron_god_id") is not None else None
        ),
        altar_overrides={
            str(k): str(v) for k, v in (data.get("altar_overrides") or {}).items()
        },
        alive=bool(data.get("alive", True)),
        won=bool(data.get("won", False)),
        cause_of_death=str(data.get("cause_of_death", "")),
        rules_version=int(data.get("rules_version", 0)),
        world_name=str(data.get("world_name", "The Old Law")),
        player_race=str(data.get("player_race", "")),
        player_class=str(data.get("player_class", "")),
        unread_messages=[str(m) for m in data.get("unread_messages", ())],
        next_dungeon_id=int(data.get("next_dungeon_id", 1)),
        next_town_id=int(data.get("next_town_id", 1)),
        near_death_warned=bool(data.get("near_death_warned", False)),
        past_limit=bool(data.get("past_limit", False)),
        budget=dict(data.get("budget", {})),
        offline_mode=bool(data.get("offline_mode", True)),
        world_concept=drop_invented_skills(dict(data.get("world_concept", {}))),
        pantheon=list(data.get("pantheon", ())),
        story_threads=list(data.get("story_threads", ())),
        quests=[dict(q) for q in data.get("quests", ())],
        backstory=str(data.get("backstory", "")),
        codex_history=list(data.get("codex_history", ())),
        rules_dir=data.get("rules_dir"),
        god_mode=bool(data.get("god_mode", False)),
        gm_conversation_id=data.get("gm_conversation_id"),
        gm_chat_history=[dict(m) for m in data.get("gm_chat_history", ())],
        gm_lore=[dict(l_item) for l_item in data.get("gm_lore", ())],
        gm_last_usage={str(k): int(v) for k, v in data.get("gm_last_usage", {}).items()},
        gm_commentary=str(data.get("gm_commentary", "")),
    )
    place_old_messages(state)
    return state


def state_hash(state: GameState) -> str:
    """Compute a deterministic SHA-256 hash of ``state``."""
    canonical = json.dumps(
        serialize_state(state), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _write_run_dir(run_dir: Path, state: GameState) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    player = state.entities.get(state.player_id)
    run_meta = {
        "run_id": state.run_id,
        "seed": state.seed,
        "engine_version": __version__,
        "api_version": API_VERSION,
        "rules_version": state.rules_version,
        "turn": state.turn,
        "player_name": player.name if player is not None else "Wanderer",
        "player_race": state.player_race,
        "player_class": state.player_class,
        "world_name": state.world_name,
        "alive": state.alive,
        "won": state.won,
        "cause_of_death": state.cause_of_death,
    }
    _atomic_write(run_dir / "run.json", json.dumps(run_meta, indent=2, sort_keys=True) + "\n")
    _atomic_write(
        run_dir / "state.json",
        json.dumps(serialize_state(state), sort_keys=True, ensure_ascii=False) + "\n",
    )
    _atomic_write(run_dir / "chronicle.jsonl", chronicle_to_jsonl(state.chronicle))
    return run_dir


def save_game(state: GameState, saves_dir: Path | None = None) -> Path:
    """Save ``state`` atomically into ``<saves_dir>/<run_id>/``."""
    base = default_saves_dir() if saves_dir is None else Path(saves_dir)
    return _write_run_dir(base / state.run_id, state)


def load_game(run_dir: Path | str, *, graveyard_root: Path | None = None) -> GameState:
    """Load a live saved run, refusing graveyard or dead permadeath runs."""
    target = Path(run_dir).resolve()
    gy = (default_graveyard_dir() if graveyard_root is None else Path(graveyard_root)).resolve()
    if target == gy or gy in target.parents or target.parent.name == "graveyard":
        raise PermadeathError(f"Cannot load archived graveyard run: {target}")
    run_file = target / "run.json"
    if run_file.is_file():
        meta = json.loads(run_file.read_text(encoding="utf-8"))
        if not meta.get("alive", True):
            raise PermadeathError(f"Run {meta.get('run_id', target.name)} is already over.")
    state_file = target / "state.json"
    data = json.loads(state_file.read_text(encoding="utf-8"))
    state = deserialize_state(data)
    if not state.alive:
        raise PermadeathError(f"Run {state.run_id} is already over.")
    return state


def list_saves(saves_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return metadata dicts for all live saved runs, most recently saved first."""
    base = default_saves_dir() if saves_dir is None else Path(saves_dir)
    if not base.is_dir():
        return []
    found: list[tuple[int, dict[str, Any]]] = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir():
            continue
        run_file = entry / "run.json"
        if not run_file.is_file():
            continue
        try:
            meta = json.loads(run_file.read_text(encoding="utf-8"))
            saved_ns = run_file.stat().st_mtime_ns
        except (OSError, ValueError):
            continue
        if not meta.get("alive", True):
            continue
        meta["path"] = str(entry)
        found.append((saved_ns, meta))
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [meta for _, meta in found]


def saved_gm_session(run_id: str, saves_dir: Path | None = None) -> str | None:
    """Return the ``agy`` session that the saved run's GM chat continues, if any."""
    base = default_saves_dir() if saves_dir is None else Path(saves_dir)
    path = base / run_id / "state.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("gm_conversation_id") if isinstance(data, dict) else None


def archive_dead_run(
    state: GameState,
    *,
    saves_dir: Path | None = None,
    graveyard_dir: Path | None = None,
    legends_file: Path | None = None,
) -> Path:
    """Persist final dead state to ``graveyard/``, export a legend, and delete active save."""
    s_base = default_saves_dir() if saves_dir is None else Path(saves_dir)
    g_base = default_graveyard_dir() if graveyard_dir is None else Path(graveyard_dir)
    state.alive = False
    dest = _write_run_dir(g_base / state.run_id, state)
    target_legends = (
        Path(legends_file)
        if legends_file is not None
        else (g_base.parent / "legends.jsonl" if graveyard_dir is not None else None)
    )
    export_legend(state, path=target_legends)
    active = s_base / state.run_id
    sessions = active / SESSIONS_DIR
    if sessions.is_dir():
        shutil.copytree(sessions, dest / SESSIONS_DIR, dirs_exist_ok=True)
    if (active / CALLS_FILE).is_file():
        shutil.copyfile(active / CALLS_FILE, dest / CALLS_FILE)
    if active.is_dir():
        shutil.rmtree(active)
    return dest
