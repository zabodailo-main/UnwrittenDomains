"""Tests for versioned declarative ruleset manifests and tamper detection."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from udom.rules.client import RulesClient
from udom.rules.manifest import build_manifest, verify_manifest, write_manifest

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"


def _copy_stock_laws(tmp_path: Path) -> Path:
    dest = tmp_path / "v1"
    (dest / "laws").mkdir(parents=True)
    for jf in (STOCK_DIR / "laws").glob("law_*.json"):
        shutil.copy2(jf, dest / "laws" / jf.name)
    return dest


def test_manifest_build_and_verify_clean(tmp_path: Path) -> None:
    rdir = _copy_stock_laws(tmp_path)
    manifest = build_manifest(rdir, version=1, parent=None, created_by="stock")
    assert manifest.api_version == 1
    assert len(manifest.laws) == 6
    assert "laws/law_iron_momentum.json" in manifest.files
    write_manifest(rdir, manifest)
    assert verify_manifest(rdir).ok


def test_manifest_detects_tampering_extra_json_and_disallowed_py(tmp_path: Path) -> None:
    rdir = _copy_stock_laws(tmp_path)
    write_manifest(rdir, build_manifest(rdir, version=1))

    law_file = next((rdir / "laws").glob("law_*.json"))
    orig = law_file.read_text(encoding="utf-8")
    law_file.write_text(orig + " ", encoding="utf-8")
    res = verify_manifest(rdir)
    assert not res.ok
    assert any("hash mismatch" in e for e in res.errors)

    with pytest.raises(PermissionError, match="manifest"):
        RulesClient(rdir, require_manifest=True)

    # Restore law, add unlisted JSON law and disallowed .py file.
    law_file.write_text(orig, encoding="utf-8")
    (rdir / "laws" / "law_sneaky.json").write_text('{"id": "sneaky"}\n', encoding="utf-8")
    (rdir / "laws" / "law_evil.py").write_text("import os\n", encoding="utf-8")
    res2 = verify_manifest(rdir)
    assert not res2.ok
    joined = "\n".join(res2.errors)
    assert "unlisted extra law file" in joined
    assert "disallowed python file" in joined
    assert "laws mismatch" in joined


def test_manifest_missing_file_rejected(tmp_path: Path) -> None:
    rdir = _copy_stock_laws(tmp_path)
    assert not verify_manifest(rdir).ok
    with pytest.raises(PermissionError, match="manifest"):
        RulesClient(rdir, require_manifest=True)
