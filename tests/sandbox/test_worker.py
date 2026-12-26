"""Unit tests for sandbox NDJSON protocol and RulesWorker dispatch."""

from __future__ import annotations

import ast
from pathlib import Path

from udom.rules import api as udom_api
from udom.rules.client import InProcessRules
from udom.sandbox.protocol import (
    RPCRequest,
    RPCResponse,
    decode_request,
    decode_response,
    encode_request,
    encode_response,
)
from udom.sandbox.worker import RulesWorker

STOCK_DIR = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"


def test_worker_has_zero_udom_imports() -> None:
    path = Path(__file__).resolve().parents[2] / "src" / "udom" / "sandbox" / "worker.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("udom.")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith("udom")


def test_protocol_roundtrip() -> None:
    req = RPCRequest(id=7, fn="melee", args={"ctx": {"turn": 3}}, seed=99)
    assert decode_request(encode_request(req)) == req

    ok_resp = RPCResponse(id=7, ok=True, result=[{"op": "noop"}])
    assert decode_response(encode_response(ok_resp)) == ok_resp

    err_resp = RPCResponse(id=8, ok=False, error="boom", trace="line 1")
    assert decode_response(encode_response(err_resp)) == err_resp


def test_worker_parity_and_batch_with_stock_ruleset() -> None:
    worker = RulesWorker(STOCK_DIR, udom_api)
    inproc = InProcessRules()

    assert worker.dispatch("ping", {}, 0) == "pong"
    assert worker.dispatch("define", {}, 0) == inproc.define()
    assert worker.dispatch("laws_metadata", {}, 0) == inproc.laws_metadata()

    ch_w = worker.dispatch("create_character", {"race_id": "dwarf", "class_id": "fighter"}, 42)
    ch_i = inproc.create_character("dwarf", "fighter", udom_api.Rng(42))
    assert ch_w == ch_i

    snap = udom_api.Snapshot(id=1, kind="actor", name="Hero", tags=("player",), stats=ch_w["stats"])
    foe = udom_api.Snapshot(
        id=2,
        kind="actor",
        name="Rat",
        tags=("hostile",),
        stats={"hp": 8.0, "hp_max": 8.0, "str": 5.0, "dex": 9.0},
    )
    ctx = udom_api.Ctx(rng=udom_api.Rng(123), actor=snap, target=foe)
    assert worker.dispatch("melee", {"ctx": ctx.to_dict()}, 123) == inproc.melee(ctx)

    batched = worker.dispatch(
        "batch",
        {
            "calls": [
                {"fn": "speed", "args": {"entity": snap.to_dict()}, "seed": 0},
                {"fn": "is_dead", "args": {"entity": foe.to_dict()}, "seed": 0},
            ]
        },
        0,
    )
    assert batched == [inproc.speed(snap), inproc.is_dead(foe)]
