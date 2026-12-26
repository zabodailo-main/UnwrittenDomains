"""Command-line entry point for Unwritten Domains."""

from __future__ import annotations

import argparse
import curses
import os
from collections.abc import Sequence
from pathlib import Path

from udom import __version__
from udom.engine.game import GameEngine, new_game, run_character_creation
from udom.engine.save import archive_dead_run, list_saves, load_game, save_game
from udom.rules.client import load_rules
from udom.ui.curses_screen import CursesScreen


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
    rules, warning = load_rules(is_stock=True)
    try:
        screen = CursesScreen(stdscr)
        saves = list_saves()

        state = None
        if not args.new and (args.continue_run or (saves and args.seed is None)):
            if saves:
                state = load_game(Path(saves[0]["path"]))

        if state is None:
            seed = args.seed if args.seed is not None else int.from_bytes(os.urandom(4), "big")
            race_id, class_id, name = run_character_creation(screen, rules.define())
            state = new_game(
                rules, seed=seed, race_id=race_id, class_id=class_id, player_name=name
            )

        if warning:
            state.add_message(warning, "important")

        engine = GameEngine(
            state,
            rules,
            screen,
            on_save=save_game,
            on_death=archive_dead_run,
        )
        engine.run()
        return 0
    finally:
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
    return curses.wrapper(_curses_main, args)
