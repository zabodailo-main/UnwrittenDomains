"""Tests for versioned ruleset manifests and tamper detection."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from udom.rules.client import RulesClient
from udom.rules.manifest import build_manifest, verify_manifest, write_manifest

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"


def _copy_stock(tmp_path: Path) -> Path:
    dest = tmp_path / "v1"
    shutil.copytree(STOCK_DIR, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def test_manifest_build_and_verify_clean(tmp_path: Path) -> None:
    rdir = _copy_stock(tmp_path)
    manifest = build_manifest(rdir, version=1, parent=None, created_by="stock")
    assert manifest.api_version == 1
    assert "core.py" in manifest.files
    assert len(manifest.laws) == 6
    write_manifest(rdir, manifest)
    assert verify_manifest(rdir).ok


def test_manifest_detects_tampering_and_extra_files(tmp_path: Path) -> None:
    rdir = _copy_stock(tmp_path)
    write_manifest(rdir, build_manifest(rdir, version=1))

    # 1-byte tamper in core.py
    core = rdir / "core.py"
    orig = core.read_text(encoding="utf-8")
    core.write_text(orig + "\n", encoding="utf-8")
    res = verify_manifest(rdir)
    assert not res.ok
    assert any("hash mismatch" in e and "core.py" in e for e in res.errors)

    # RulesClient refuses tampered ruleset before launch.
    with pytest.raises(PermissionError, match="manifest"):
        RulesClient(rdir, require_manifest=True)

    # Restore core, tamper law file, add extra .py file.
    core.write_text(orig, encoding="utf-8")
    law_file = next((rdir / "laws").glob("law_*.py"))
    law_file.write_text(law_file.read_text(encoding="utf-8") + " ", encoding="utf-8")
    (rdir / "laws" / "law_sneaky.py").write_text("LAW = {'id': 'sneaky'}\n", encoding="utf-8")
    res2 = verify_manifest(rdir)
    assert not res2.ok
    joined = "\n".join(res2.errors)
    assert "hash mismatch" in joined
    assert "unlisted extra python file" in joined
    assert "laws mismatch" in joined


def test_manifest_missing_file_rejected(tmp_path: Path) -> None:
    rdir = _copy_stock(tmp_path)
    assert not verify_manifest(rdir).ok
    with pytest.raises(PermissionError, match="manifest"):
        RulesClient(rdir, require_manifest=True)
