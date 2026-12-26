"""Command-line entry point for Unwritten Domains."""

from __future__ import annotations

import argparse
import asyncio
import curses
import os
from collections.abc import Sequence
from pathlib import Path

from udom import __version__
from udom.ai.budget import BudgetManager
from udom.ai.cache import CachedAIProvider
from udom.ai.cli_backend import CliBackend, is_agy_available
from udom.config import load_settings, saves_dir
from udom.engine.game import GameEngine, new_game, run_character_creation
from udom.engine.save import archive_dead_run, list_saves, load_game, save_game
from udom.gen.pipeline import DEFAULT_PANTHEON, generate_backstory, run_genesis
from udom.rules.client import load_rules
from udom.sandbox.bwrap import is_bwrap_available
from udom.ui.curses_screen import CursesScreen
from udom.ui.keymap import DECK_KEYMAP, Keymap
from udom.ui.views.genesis import run_genesis_wizard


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
    return parser


def _curses_main(stdscr: curses.window, args: argparse.Namespace) -> int:
    screen = CursesScreen(stdscr)
    saves = list_saves()
    rules = None
    warning: str | None = None

    try:
        state = None
        if not args.new and (args.continue_run or (saves and args.seed is None)):
            if saves:
                state = load_game(Path(saves[0]["path"]))
                rdir = Path(state.rules_dir) if state.rules_dir else None
                rules, warning = load_rules(
                    rdir, is_stock=(rdir is None), require_manifest=(rdir is not None)
                )

        if state is None:
            seed = args.seed if args.seed is not None else int.from_bytes(os.urandom(4), "big")
            bwrap_ok, _ = is_bwrap_available()
            use_live_ai = not args.offline and bwrap_ok and is_agy_available()
            run_id = f"run_{seed}"

            if use_live_ai:
                settings = load_settings()
                caps = {r: int(c["cap"]) for r, c in settings["roles"].items()}
                budget = BudgetManager(caps=caps, offline=False)
                provider = CachedAIProvider(
                    CliBackend(role_config=settings["roles"]),
                    saves_dir() / run_id / "ai_cache",
                )
                gcfg = run_genesis_wizard(screen, default_seed=seed)
                screen.clear()
                screen.put(2, 2, "Forging World Laws... (may take 30-90 s)", "yellow", bold=True)
                screen.refresh()
                rules_v1 = saves_dir() / run_id / "rules" / "v1"
                gen = asyncio.run(run_genesis(provider, budget, gcfg, rules_v1))
                rules, warning = load_rules(
                    gen.rules_dir, is_stock=gen.used_fallback, require_manifest=True
                )
                race_id, class_id, name = run_character_creation(screen, rules.define())
                rdef = rules.define()
                r_entry = next((r for r in rdef["races"] if r["id"] == race_id), {})
                c_entry = next((c for c in rdef["classes"] if c["id"] == class_id), {})
                backstory_data = asyncio.run(
                    generate_backstory(
                        provider, budget, gen.world_concept, r_entry, c_entry, name
                    )
                )
                state = new_game(
                    rules,
                    seed=seed,
                    race_id=race_id,
                    class_id=class_id,
                    player_name=name,
                    run_id=run_id,
                    world_concept=gen.world_concept,
                    pantheon=gen.pantheon,
                    backstory_data=backstory_data,
                    offline_mode=False,
                    budget=budget.to_dict(),
                    rules_dir=str(gen.rules_dir),
                )
                if gen.used_fallback:
                    state.add_message(
                        "Genesis fell back to The Old Law (see Chronicle/Codex).", "important"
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
        if warning:
            state.add_message(warning, "important")
        if state.backstory:
            screen.clear()
            screen.put(2, 1, f"=== {state.world_name} ===", "yellow", bold=True)
            screen.put(2, 3, state.backstory[: screen.width - 4], "white")
            screen.put(2, screen.height - 2, "Press any key to begin.", "cyan")
            screen.refresh()
            screen.get_key()

        settings = load_settings()
        keymap = Keymap(DECK_KEYMAP) if args.deck else Keymap.load()
        screen.set_theme(str(settings.get("theme", "default")))
        engine = GameEngine(
            state,
            rules,
            screen,
            keymap=keymap,
            settings=settings,
            on_save=save_game,
            on_death=archive_dead_run,
        )
        engine.run()
        return 0
    finally:
        if rules is not None:
            close_fn = getattr(rules, "close", None)
            if callable(close_fn):
                close_fn()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the udom CLI."""
    args = build_parser().parse_args(argv)
    if args.sim:
        from udom.balance.metrics import format_report_text, run_stock_sim_summary

        print(format_report_text(run_stock_sim_summary()))
        return 0
    if args.legends:
        from udom.legacy.legends import load_legends
        from udom.ui.views.legends import format_legends_text

        print(format_legends_text(load_legends()))
        return 0
    return curses.wrapper(_curses_main, args)
