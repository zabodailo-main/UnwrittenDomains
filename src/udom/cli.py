"""Command-line entry point for Unwritten Domains."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from udom import __version__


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the udom CLI."""
    args = build_parser().parse_args(argv)
    if args.sim:
        print("udom simulator is not implemented yet (scheduled for M3).")
        return 0
    print(f"Unwritten Domains {__version__} — game loop is not implemented yet (scheduled for M1).")
    return 0
