"""Tests for running the contract test suite against declarative JSON laws."""

from __future__ import annotations

from pathlib import Path

from udom.rules.contract import run_contract_on_dir

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"


def test_contract_on_dir_rejects_bad_json_law(tmp_path: Path) -> None:
    bad = tmp_path / "bad_law"
    (bad / "laws").mkdir(parents=True)
    (bad / "laws" / "law_bad.json").write_text(
        '{"id": "bad", "title": "Bad", "text": "x", "mechanics": "y", '
        '"rules": [{"hook": "bogus", "effect": {"type": "message", "text": "hi"}}]}',
        encoding="utf-8",
    )
    report = run_contract_on_dir(bad, fuzz_iters=5)
    assert not report.ok
    assert any("law_schema" in f for f in report.failures)


def test_stock_passes_contract_in_process() -> None:
    report = run_contract_on_dir(STOCK_DIR, fuzz_iters=50)
    assert report.ok, "\n".join(report.failures)
