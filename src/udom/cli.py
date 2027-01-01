"""Command-line entry point for Unwritten Domains."""

from __future__ import annotations

import argparse
import curses
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from udom import __version__
from udom.ai.budget import BudgetManager
from udom.ai.cache import CachedAIProvider
from udom.ai.call_log import CallLog
from udom.ai.cli_backend import CliBackend, is_agy_available
from udom.ai.language import set_content_language
from udom.ai.ollama_backend import (
    OllamaBackend,
    RoutingAIProvider,
    ensure_local_ollama_running,
    format_local_model_id,
)
from udom.ai.presets import LOCAL_ONLY, PRESET_IDS, apply_model_preset
from udom.ai.sessions import SESSIONS_DIR, SessionArchive
from udom.config import (
    DEFAULT_LOCAL_MODEL,
    SMART_LOCAL_ROLES,
    apply_hybrid_local_defaults,
    load_settings,
    load_user_pinned_roles,
    saves_dir,
)
from udom.engine.difficulty import concept_with
from udom.engine.game import (
    HERO_LOSS,
    GameEngine,
    GameState,
    new_game,
    run_character_creation,
)
from udom.engine.save import (
    archive_dead_run,
    list_saves,
    load_game,
    save_game,
    saved_gm_session,
)
from udom.engine.universe import (
    apply_universe_maps,
    autosave_universe,
    find_universe,
    format_universes_text,
    list_universes,
    prepare_universe_run,
    refresh_world_themes,
    remake_universe_maps,
)
from udom.engine.universe_sync import UniverseSync
from udom.gen.pipeline import DEFAULT_PANTHEON, generate_backstory, run_genesis
from udom.gm.chat import reveal_entire_level
from udom.gm.illustrator import Illustrator
from udom.gm.picture_sync import PictureSync
from udom.legacy.legends import load_legends
from udom.rules.client import load_rules
from udom.sound.board import SoundBoard, system_player
from udom.sound.deck import system_streamer
from udom.sound.kokoro import Kokoro
from udom.sound.speech import system_voice
from udom.sound.sync import SoundSync
from udom.ui.curses_screen import CursesScreen
from udom.ui.deco import resolve_world_deco, set_active_deco
from udom.ui.keymap import DECK_KEYMAP, Keymap
from udom.ui.terminal_check import check_terminal_size, format_terminal_too_small_error
from udom.ui.themes import DEFAULT_THEME
from udom.ui.tint import apply_tint
from udom.ui.views.genesis import pick_tone, pick_universe, run_genesis_wizard
from udom.ui.views.genesis_loader import GenesisProgress, run_with_genesis_screen
from udom.ui.views.loading_scene import scene_size
from udom.ui.views.local_setup import run_local_setup_wizard
from udom.ui.views.quit import LeaveGame
from udom.ui.views.saves import pick_save
from udom.ui.views.story import show_story


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="udom",
        description="Unwritten Domains — AI-authored terminal roguelike.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"udom {__version__}",
    )
    parser.add_argument(
        "--sim",
        action="store_true",
        help="Run the headless balance simulator (implemented in M3).",
    )
    parser.add_argument(
        "--legends",
        action="store_true",
        help="Print the Hall of Legends and exit.",
    )
    parser.add_argument(
        "--universes",
        action="store_true",
        help="List saved reusable universes and exit.",
    )
    parser.add_argument(
        "--universe",
        type=str,
        default=None,
        help="Start a new run in a saved universe (by ID or name).",
    )
    parser.add_argument(
        "--new-maps",
        type=str,
        default=None,
        metavar="UNIVERSE",
        help="Replace the maps of a saved universe (by ID or name) with new ones and exit.",
    )
    parser.add_argument(
        "--deck",
        action="store_true",
        help="Use the Steam Deck controller-friendly keymap preset.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Play offline using The Old Law stock ruleset.",
    )
    parser.add_argument(
        "--local-gm",
        nargs="?",
        const=DEFAULT_LOCAL_MODEL,
        default=None,
        metavar="MODEL",
        help=f"Use a local Ollama model for GM chat and narrator (default: {DEFAULT_LOCAL_MODEL}).",
    )
    parser.add_argument(
        "--ollama-host",
        type=str,
        default=None,
        metavar="URL",
        help="Override the Ollama server URL (default: http://localhost:11434).",
    )
    parser.add_argument(
        "--no-local-ai",
        action="store_true",
        help="Disable local Ollama discovery/routing for this run.",
    )
    parser.add_argument(
        "--god-mode",
        action="store_true",
        help="Start with God Mode enabled (omniscient map & GM chat editing).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="World generation seed for a new run.",
    )
    parser.add_argument(
        "--new",
        action="store_true",
        help="Start a new run even if a save exists.",
    )
    parser.add_argument(
        "--continue",
        dest="continue_run",
        action="store_true",
        help="Continue the most recent saved run if present.",
    )
    parser.add_argument(
        "--load",
        action="store_true",
        help="Choose which saved run to continue.",
    )
    return parser


def _prepare_live_backend(
    settings: dict[str, Any],
    args: argparse.Namespace,
    sessions: SessionArchive | None,
) -> tuple[RoutingAIProvider | None, str | None]:
    """Build ``RoutingAIProvider`` combining ``agy`` and local Ollama when available."""
    lai = settings.get("local_ai") if isinstance(settings.get("local_ai"), dict) else {}
    host = str(lai.get("host") or "http://localhost:11434")
    pref_model = str(lai.get("model") or DEFAULT_LOCAL_MODEL)
    timeout_s = float(lai.get("timeout_s") or 15.0)
    num_ctx = int(lai.get("num_ctx") or 8192)
    note: str | None = None

    ollama_backend: OllamaBackend | None = None
    if bool(lai.get("enabled", True)) or args.local_gm is not None:
        ok, pulled, _ = ensure_local_ollama_running(host, wait_s=2.0)
        if ok or args.local_gm is not None:
            ollama_backend = OllamaBackend(
                host=host,
                default_model=(args.local_gm or pref_model),
                role_config=settings["roles"],
                timeout_s=timeout_s,
                num_ctx=num_ctx,
            )
            if args.local_gm is not None:
                local_id = format_local_model_id(args.local_gm)
                lai["model"] = args.local_gm
                for rname in SMART_LOCAL_ROLES:
                    rcfg = settings["roles"].get(rname)
                    if isinstance(rcfg, dict):
                        rcfg["model"] = local_id
                if not ok:
                    note = (
                        f"Ollama unreachable at {host}; start it or run "
                        f"`ollama pull {args.local_gm}`."
                    )
            elif pulled:
                pinned = load_user_pinned_roles()
                if pinned or settings["model_preset"] not in PRESET_IDS:
                    apply_hybrid_local_defaults(settings, pulled, user_pinned_roles=pinned)
                else:
                    apply_model_preset(settings, settings["model_preset"], pulled)
            else:
                note = f"Ollama is running with no models pulled. Run: ollama pull {pref_model}"

    agy_backend: CliBackend | None = None
    if is_agy_available():
        agy_backend = CliBackend(
            role_config=settings["roles"], max_retries=1, sessions=sessions
        )
    if agy_backend is None and ollama_backend is None:
        return None, note
    return (
        RoutingAIProvider(
            agy_backend=agy_backend,
            ollama_backend=ollama_backend,
            role_config=settings["roles"],
            local_settings=lai,
            calls=CallLog(sessions.root.parent) if sessions is not None else None,
        ),
        note,
    )


def _curses_main(stdscr: curses.window, args: argparse.Namespace) -> int:
    screen = CursesScreen(stdscr)
    try:
        return _play(screen, args)
    finally:
        screen.close()


def _play(screen: CursesScreen, args: argparse.Namespace) -> int:
    too_small_fn = getattr(screen, "is_too_small", None)
    if callable(too_small_fn) and too_small_fn():
        raise SystemExit(format_terminal_too_small_error(screen.width, screen.height))
    saves = list_saves()
    rules = None
    warning: str | None = None
    live_backend: RoutingAIProvider | None = None
    sessions: SessionArchive | None = None
    run_id = ""
    illustrator: Illustrator | None = None
    sync: PictureSync | None = None
    universe_sync: UniverseSync | None = None
    sound_sync: SoundSync | None = None
    live_budget: BudgetManager | None = None
    settings = load_settings()
    set_content_language(settings["content_language"])
    if args.ollama_host:
        settings["local_ai"]["host"] = args.ollama_host.strip().rstrip("/")
    if args.no_local_ai:
        settings["local_ai"]["enabled"] = False
    if args.local_gm is not None:
        settings["local_ai"]["enabled"] = True
        settings["local_ai"]["model"] = args.local_gm
    refresh_world_themes()
    screen.clicks_on = settings["mouse_clicks"]
    set_theme = getattr(screen, "set_theme", None)
    if callable(set_theme):
        set_theme(str(settings.get("theme", DEFAULT_THEME)))
    apply_tint(screen, settings)

    def _match_world(world: Any, world_seed: int = 0) -> None:
        """Give the screens before the first turn the decoration of the world."""
        setting = str(settings.get("deco_theme", "auto"))
        set_active_deco(
            resolve_world_deco(
                world,
                setting=setting,
                color_theme=str(settings.get("theme", DEFAULT_THEME)),
                seed=world_seed,
            )
        )

    _match_world(None)

    if (
        not args.offline
        and bool(settings["local_ai"].get("enabled", True))
        and os.environ.get("UDOM_SKIP_LOCAL_AI") != "1"
    ):
        consult_backend = (
            CliBackend(role_config=settings["roles"], max_retries=0)
            if is_agy_available() and settings["model_preset"] != LOCAL_ONLY
            else None
        )
        try:
            setup_status, setup_note = run_local_setup_wizard(
                screen, settings, agy_backend=consult_backend
            )
        finally:
            if consult_backend is not None:
                consult_backend.cancel()
        if setup_status == "failed" and setup_note:
            warning = setup_note

    try:
        state = None
        selected_universe: dict[str, Any] | None = None
        if not args.offline:
            universe_sync = UniverseSync.for_this_install(
                share=bool(settings.get("share_universes", True))
            )
            if universe_sync is not None:
                universe_sync.start()
            sound_sync = SoundSync.for_this_install(
                share=bool(settings.get("share_universes", True))
            )
            if sound_sync is not None:
                sound_sync.start()
        if args.universe:
            selected_universe = find_universe(args.universe)
            if selected_universe is None and universe_sync is not None:
                universe_sync.wait(10.0)
                selected_universe = find_universe(args.universe)
            if selected_universe is None:
                raise SystemExit(
                    f"udom: unknown universe {args.universe!r}. "
                    "Run `udom --universes` to list saved universes."
                )
        if (
            not args.new
            and not args.universe
            and (args.continue_run or args.load or (saves and args.seed is None))
        ):
            if saves:
                chosen = pick_save(screen, saves) if args.load else saves[0]
                if chosen is None:
                    return 0
                save_path = Path(chosen["path"])
                try:
                    state = load_game(save_path)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    raise SystemExit(
                        f"udom: cannot load the save in {save_path} "
                        f"({type(exc).__name__}: {exc}).\n"
                        "Move that folder away, or run `udom --new` to start a new run."
                    ) from exc
                rdir = Path(state.rules_dir) if state.rules_dir else None
                if rdir is not None:
                    try:
                        rules, warning = load_rules(
                            rdir, is_stock=False, require_manifest=True
                        )
                    except (PermissionError, ValueError, OSError):
                        rules, _ = load_rules(is_stock=True)
                        state.rules_dir = None
                        warning = "Migrated legacy Python ruleset to declarative stock laws."
                else:
                    rules, warning = load_rules(is_stock=True)

        if not args.offline and not (state is not None and state.offline_mode):
            sync = PictureSync.for_this_install(share=bool(settings.get("share_pictures")))
            if sync is not None:
                sync.start()

        if state is None:
            seed = args.seed if args.seed is not None else int.from_bytes(os.urandom(4), "big")
            run_id = f"run_{seed}"
            if not args.offline:
                sessions = SessionArchive(saves_dir() / run_id / SESSIONS_DIR)
                live_backend, local_note = _prepare_live_backend(settings, args, sessions)
                if local_note and not warning:
                    warning = local_note
            use_live_ai = live_backend is not None
            if universe_sync is not None:
                universe_sync.wait(1.5)
            available_universes = list_universes()

            if use_live_ai and live_backend is not None:
                caps = {r: int(c["cap"]) for r, c in settings["roles"].items()}
                budget = BudgetManager(caps=caps, offline=False)
                backend = live_backend
                live_budget = budget
                provider = CachedAIProvider(
                    backend,
                    saves_dir() / run_id / "ai_cache",
                )
                if selected_universe is None:
                    past_names = [
                        str(s.get("world_name", "")) for s in saves if s.get("world_name")
                    ]
                    past_names.extend(e.world_name for e in load_legends() if e.world_name)
                    gcfg = run_genesis_wizard(
                        screen,
                        default_seed=seed,
                        provider=provider,
                        budget=budget,
                        avoid=past_names,
                        universes=available_universes,
                        refresh_universes=list_universes,
                        sync_status=(
                            (lambda: universe_sync.status)
                            if universe_sync is not None
                            else None
                        ),
                        on_sync=(universe_sync.start if universe_sync is not None else None),
                    )
                    if gcfg.universe_id:
                        selected_universe = find_universe(gcfg.universe_id)
                if selected_universe is not None:
                    u_meta, rules, state_rules_dir, warning = prepare_universe_run(
                        selected_universe["path"],
                        saves_dir() / run_id,
                        run_id=run_id,
                    )
                    illustrator = Illustrator(backend, budget)
                    _match_world(u_meta.get("world_concept"), int(u_meta.get("seed", seed)))
                    u_wc = dict(u_meta.get("world_concept") or {})
                    tone, _ = pick_tone(screen, str(u_wc.get("tone", "")))
                    u_wc = concept_with(u_wc, tone)
                    race_id, class_id, name = run_character_creation(screen, rules.define())
                    if u_meta.get("universe_id"):
                        u_wc["source_universe_id"] = str(u_meta["universe_id"])
                    state = new_game(
                        rules,
                        seed=int(u_meta.get("seed", seed)),
                        race_id=race_id,
                        class_id=class_id,
                        player_name=name,
                        run_id=run_id,
                        world_concept=u_wc,
                        pantheon=u_meta.get("pantheon"),
                        offline_mode=False,
                        budget=budget.to_dict(),
                        rules_dir=state_rules_dir,
                    )
                    apply_universe_maps(state, selected_universe["path"], rules.define())
                    state.add_message(
                        f"Loaded saved universe '{u_meta.get('name', state.world_name)}'.",
                        "important",
                    )
                else:
                    rules_v1 = saves_dir() / run_id / "rules" / "v1"
                    progress = GenesisProgress(stage="concept", stage_num=1, total_stages=4)

                    def _content_detail(payload: dict[str, Any]) -> str:
                        ready = f"{payload['done']}/{payload['total']} ready"
                        return f"Peoples, gear, creatures, places: {ready}"

                    def _on_genesis_progress(event: str, payload: dict[str, Any]) -> None:
                        progress.record(event, payload)
                        if event == "concept_start":
                            progress.update(
                                stage="concept",
                                stage_num=1,
                                detail=str(payload.get("detail", "Dreaming...")),
                            )
                        elif event == "scene_done":
                            progress.update(scene=payload.get("scene"))
                        elif event == "concept_done":
                            progress.update(
                                world_concept=payload.get("world_concept"),
                                detail="World concept revealed.",
                            )
                        elif event == "ruleset_start":
                            progress.update(
                                stage="ruleset",
                                stage_num=2,
                                detail=str(payload.get("detail", "Forging starting laws...")),
                            )
                        elif event == "ruleset_repair":
                            progress.update(
                                stage="ruleset",
                                stage_num=2,
                                detail=str(payload.get("detail", "Refining laws...")),
                            )
                        elif event == "ruleset_done":
                            used_fb = bool(payload.get("used_fallback", False))
                            progress.update(
                                used_fallback=used_fb,
                                detail=(
                                    "Falling back to The Old Law."
                                    if used_fb
                                    else "World laws sealed."
                                ),
                            )
                        elif event == "pantheon_start":
                            progress.update(
                                stage="pantheon",
                                stage_num=3,
                                detail=str(payload.get("detail", "Naming the gods...")),
                            )
                        elif event == "pantheon_done":
                            progress.update(
                                pantheon=list(payload.get("pantheon", ())),
                                detail="The pantheon stirs.",
                            )
                        elif event == "content_start":
                            progress.update(
                                stage="content",
                                stage_num=4,
                                detail=_content_detail(payload),
                            )
                        elif event == "content_part" and progress.snapshot()["stage"] == "content":
                            progress.update(detail=_content_detail(payload))
                        elif event == "content_done":
                            progress.update(stage="done", detail="The world awakens.")

                    gen = run_with_genesis_screen(
                        screen,
                        gcfg,
                        lambda prog: run_genesis(
                            provider,
                            budget,
                            gcfg,
                            rules_v1,
                            mode="layered",
                            on_progress=_on_genesis_progress,
                            should_skip=prog.is_skip_requested,
                            themed=True,
                            scene_size=scene_size(screen),
                        ),
                        progress=progress,
                        on_skip=backend.cancel,
                    )
                    rules, warning = load_rules(gen.rules_dir, require_manifest=True)
                    state_rules_dir = str(gen.rules_dir)
                    # Saved before the hero exists, so neither quitting nor dying loses the world.
                    new_universe = None
                    if not gen.is_stock:
                        world_def = rules.define()
                        untouched = new_game(
                            rules,
                            seed=seed,
                            race_id=str(world_def["races"][0]["id"]),
                            class_id=str(world_def["classes"][0]["id"]),
                            run_id=run_id,
                            world_concept=concept_with(gen.world_concept, gcfg.tone),
                            pantheon=gen.pantheon,
                            rules_dir=state_rules_dir,
                        )
                        new_universe = autosave_universe(untouched, world_def, gen.visual_theme)
                    # Drawn in the background while the player creates a character.
                    illustrator = Illustrator(backend, budget)
                    illustrator.start_library(rules.define(), gen.world_concept, gen.pantheon)
                    _match_world(gen.world_concept, seed)
                    race_id, class_id, name = run_character_creation(screen, rules.define())
                    rdef = rules.define()
                    r_entry = next((r for r in rdef["races"] if r["id"] == race_id), {})
                    c_entry = next((c for c in rdef["classes"] if c["id"] == class_id), {})
                    if progress.is_skip_requested():
                        import asyncio

                        backstory_data = asyncio.run(
                            generate_backstory(
                                None, None, gen.world_concept, r_entry, c_entry, name
                            )
                        )
                    else:
                        bs_progress = GenesisProgress(
                            stage="backstory",
                            stage_num=5,
                            total_stages=5,
                            detail=f"Inscribing the tale of {name}...",
                            world_concept=gen.world_concept,
                            pantheon=gen.pantheon,
                            used_fallback=gen.used_fallback,
                            scene=progress.scene,
                            log=progress.log,
                            started=progress.started,
                        )
                        bs_progress.add_log(f"Writing the backstory of {name}", "start")
                        backstory_data = run_with_genesis_screen(
                            screen,
                            gcfg,
                            lambda _prog: generate_backstory(
                                provider, budget, gen.world_concept, r_entry, c_entry, name
                            ),
                            progress=bs_progress,
                            on_skip=backend.cancel,
                            loss=HERO_LOSS,
                        )
                    state = new_game(
                        rules,
                        seed=seed,
                        race_id=race_id,
                        class_id=class_id,
                        player_name=name,
                        run_id=run_id,
                        world_concept=concept_with(gen.world_concept, gcfg.tone),
                        pantheon=gen.pantheon,
                        backstory_data=backstory_data,
                        offline_mode=False,
                        budget=budget.to_dict(),
                        rules_dir=state_rules_dir,
                    )
                    if new_universe is not None:
                        state.world_concept["source_universe_id"] = new_universe["universe_id"]
                        look = (new_universe.get("visual_theme") or {}).get("name", "")
                        state.add_message(
                            "This universe is saved, so you can play it again."
                            + (f" Its visual theme '{look}' is new in Settings." if look else ""),
                            "important",
                        )
                    elif not gen.is_stock:
                        state.add_message("This universe couldn't be saved.", "important")
                    if gen.stock_parts:
                        state.add_message(
                            "Not everything could be themed. Some stock names remain in: "
                            f"{', '.join(gen.stock_parts)}.",
                            "important",
                        )
                    if gen.used_fallback:
                        state.add_message(
                            "Genesis fell back to The Old Law (see Chronicle/Codex).", "important"
                        )
            else:
                if selected_universe is None and (
                    available_universes or universe_sync is not None
                ):
                    chosen_id, _ = pick_universe(
                        screen,
                        available_universes,
                        allow_stock=True,
                        refresh=list_universes,
                        sync_status=(
                            (lambda: universe_sync.status)
                            if universe_sync is not None
                            else None
                        ),
                        on_sync=(universe_sync.start if universe_sync is not None else None),
                    )
                    if chosen_id is not None:
                        selected_universe = find_universe(chosen_id)
                if selected_universe is not None:
                    u_meta, rules, state_rules_dir, warning = prepare_universe_run(
                        selected_universe["path"],
                        saves_dir() / run_id,
                        run_id=run_id,
                    )
                    _match_world(u_meta.get("world_concept"), int(u_meta.get("seed", seed)))
                    u_wc = dict(u_meta.get("world_concept") or {})
                    tone, _ = pick_tone(screen, str(u_wc.get("tone", "")))
                    u_wc = concept_with(u_wc, tone)
                    race_id, class_id, name = run_character_creation(screen, rules.define())
                    if u_meta.get("universe_id"):
                        u_wc["source_universe_id"] = str(u_meta["universe_id"])
                    state = new_game(
                        rules,
                        seed=int(u_meta.get("seed", seed)),
                        race_id=race_id,
                        class_id=class_id,
                        player_name=name,
                        run_id=run_id,
                        world_concept=u_wc,
                        pantheon=u_meta.get("pantheon"),
                        offline_mode=True,
                        rules_dir=state_rules_dir,
                    )
                    apply_universe_maps(state, selected_universe["path"], rules.define())
                    state.add_message(
                        f"Loaded saved universe '{u_meta.get('name', state.world_name)}'.",
                        "important",
                    )
                else:
                    rules, warning = load_rules(is_stock=True)
                    race_id, class_id, name = run_character_creation(screen, rules.define())
                    state = new_game(
                        rules,
                        seed=seed,
                        race_id=race_id,
                        class_id=class_id,
                        player_name=name,
                        run_id=run_id,
                        pantheon=list(DEFAULT_PANTHEON),
                        offline_mode=True,
                    )

        assert rules is not None
        if args.god_mode:
            state.god_mode = True
            reveal_entire_level(state)
        if not state.offline_mode and live_backend is None:
            run_id = state.run_id
            sessions = SessionArchive(saves_dir() / run_id / SESSIONS_DIR)
            live_backend, local_note = _prepare_live_backend(settings, args, sessions)
            if local_note and not warning:
                warning = local_note
        if not state.offline_mode and live_budget is None:
            if state.budget:
                live_budget = BudgetManager.from_dict(state.budget)
            else:
                caps = {r: int(c["cap"]) for r, c in settings["roles"].items()}
                live_budget = BudgetManager(caps=caps, offline=False)
        if warning:
            state.add_message(warning, "important")
        _match_world(state)
        if state.backstory:
            show_story(screen, state.world_name, state.backstory, loss=HERO_LOSS)

        keymap = Keymap(DECK_KEYMAP) if args.deck else Keymap.load()

        def _on_death(dead: GameState) -> None:
            dest = archive_dead_run(dead)
            if sessions is not None:
                sessions.root = dest / SESSIONS_DIR
            if live_backend is not None and live_backend.calls is not None:
                live_backend.calls.root = dest

        if live_backend is not None:
            live_backend.reset_cancel()
        engine = GameEngine(
            state,
            rules,
            screen,
            keymap=keymap,
            settings=settings,
            ai_provider=live_backend,
            budget=live_budget,
            on_ai_cancel=(live_backend.cancel if live_backend is not None else None),
            on_save=save_game,
            on_death=_on_death,
            illustrator=illustrator,
            universe_sync=universe_sync,
            sound=SoundBoard(
                settings,
                system_player(),
                streamer=system_streamer(),
                kokoro=Kokoro(),
                voice=system_voice(),
            ),
        )
        if sync is not None:
            engine.illustrator.sync = sync
        if sound_sync is not None:
            engine.scenery.on_new = sound_sync.start
        engine.run()
        return 0
    except LeaveGame:
        return 0
    except KeyboardInterrupt:
        if live_backend is not None:
            live_backend.cancel()
        raise
    finally:
        if illustrator is not None:
            illustrator.cancel()
        if live_backend is not None:
            live_backend.close()
            if sessions is not None:
                try:
                    sessions.close([saved_gm_session(run_id)])
                except (OSError, ValueError):
                    pass  # Unreadable save: leave the sessions alone.
        if rules is not None:
            close_fn = getattr(rules, "close", None)
            if callable(close_fn):
                close_fn()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the udom CLI."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.load:
        if args.new or args.universe or args.continue_run or args.seed is not None:
            parser.error("--load can't be combined with --new, --continue, --universe or --seed")
        if not list_saves():
            print("udom: there is no saved run to load. Start one with `udom`.", file=sys.stderr)
            return 1
    if args.sim:
        from udom.balance.metrics import format_report_text, run_stock_sim_summary

        print(format_report_text(run_stock_sim_summary()))
        return 0
    if args.legends:
        from udom.legacy.legends import load_legends
        from udom.ui.views.legends import format_legends_text

        print(format_legends_text(load_legends()))
        return 0
    if args.universes:
        if not args.offline:
            u_sync = UniverseSync.for_this_install(share=False)
            if u_sync is not None:
                u_sync.run()
        print(format_universes_text(list_universes()))
        return 0
    if args.new_maps is not None:
        seed = args.seed if args.seed is not None else int.from_bytes(os.urandom(4), "big")
        try:
            remade = remake_universe_maps(args.new_maps, seed)
        except (OSError, ValueError) as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"{remade['name']} has new maps (seed {seed}). Runs already started keep theirs.")
        return 0
    try:
        curses.setupterm()
    except curses.error as exc:
        term = os.environ.get("TERM", "")
        print(
            f"udom: cannot use terminal type {term!r} ({exc}). Try: TERM=xterm-256color udom",
            file=sys.stderr,
        )
        return 1
    ok, size_err = check_terminal_size()
    if not ok:
        print(size_err, file=sys.stderr)
        return 2
    try:
        return curses.wrapper(_curses_main, args)
    except SystemExit as exc:
        if isinstance(exc.code, str) and exc.code:
            print(exc.code, file=sys.stderr)
            return 2 if "terminal window is too small" in exc.code else 1
        raise
    except KeyboardInterrupt:
        print("udom: interrupted; progress since the last save was not kept.", file=sys.stderr)
        return 130
