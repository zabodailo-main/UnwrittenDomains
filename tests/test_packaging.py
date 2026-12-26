"""Verify that a regular (non-editable) install ships every runtime data file."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_package_data_covers_all_data_files() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]["udom"]
    package = ROOT / "src" / "udom"
    packaged = {path for pattern in patterns for path in package.glob(pattern)}
    expected = {
        path
        for path in package.rglob("*")
        if path.is_file() and path.suffix not in {".py", ".pyc"}
    }
    assert expected
    assert expected <= packaged
