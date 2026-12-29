"""Ask ``agy`` how the full-screen views look. Uses online quota, so tests never run it."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.ui.gallery import gallery, snapshot  # noqa: E402

from udom.ai.cli_backend import CliBackend  # noqa: E402
from udom.ai.provider import AIRequest  # noqa: E402

SCHEMA = {
    "type": "object",
    "properties": {
        "screens": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "score": {"type": "integer"},
                    "problem": {"type": "string"},
                    "suggestion": {"type": "string"},
                },
                "required": ["name", "score", "problem", "suggestion"],
            },
        },
        "overall": {"type": "string"},
    },
    "required": ["screens", "overall"],
}
PROMPT = """You review the look of a terminal game. Below are {count} full-screen views, drawn \
in a terminal of {width} columns by {height} rows. Every row starts with its row number and "|".

Judge only the layout: is the content balanced inside its frame or stuck to one side, is the \
empty space well used, is text easy to read, are columns aligned, is anything cut off? The data \
is sample data, so ignore how much of it there is. The frame around the edge is animated \
decoration. Colors are not shown.

For every view give its name, a score from 1 (ugly) to 5 (good), the main problem in one short \
sentence (empty if there is none), and one concrete suggestion in one short sentence (empty if \
none). Then sum up in at most two sentences. Do not invent problems.

{views}"""


def main(argv: list[str] | None = None) -> int:
    views = gallery()
    parser = argparse.ArgumentParser(prog="review_ui.py", description=__doc__)
    parser.add_argument("views", nargs="*", help=f"Default: all. Known: {', '.join(views)}")
    parser.add_argument("--size", default="154x41", help="Terminal size, for example 80x25.")
    parser.add_argument("--model", default="gemini-4-neon-medium")
    parser.add_argument("--show", action="store_true", help="Only print the views, no AI.")
    ns = parser.parse_args(argv)
    width, height = (int(n) for n in ns.size.split("x"))
    if unknown := set(ns.views) - set(views):
        parser.error(f"unknown view: {', '.join(sorted(unknown))}")

    parts = []
    for name in ns.views or views:
        rows = snapshot(views[name], width, height)
        body = "\n".join(f"{y:>2}|{row}" for y, row in enumerate(rows))
        parts.append(f"=== {name} ===\n{body}")
    text = "\n\n".join(parts)
    if ns.show:
        print(text)
        return 0

    with tempfile.TemporaryDirectory() as tmp:
        schema = Path(tmp) / "review.schema.json"
        schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
        reply = CliBackend(schema_resolver=lambda _id: schema, max_retries=0)._invoke_sync(
            AIRequest(
                role="gm",
                kind="ui_review",
                schema_id="ui_review",
                prompt=PROMPT.format(count=len(parts), width=width, height=height, views=text),
                max_latency_s=180.0,
                model=ns.model,
            )
        )
    if reply.error or not reply.data:
        print(f"agy gave no review: {reply.error}", file=sys.stderr)
        return 1
    for view in reply.data["screens"]:
        print(f"{view['score']}/5  {view['name']}")
        for key in ("problem", "suggestion"):
            if view[key]:
                print(f"     {key}: {view[key]}")
    print(f"\n{reply.data['overall']}\n({reply.model}, {reply.latency_s:.0f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
