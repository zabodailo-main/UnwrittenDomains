"""Unit tests for agy usage/models parsers and block bar helpers."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from udom.ai.agy_info import (
    fetch_agy_credits,
    format_reset_countdown,
    model_context_window,
    model_display_name,
    model_quota_group,
    parse_agy_models_text,
    parse_agy_usage_json,
    render_block_bar,
)


def test_parse_agy_usage_json_matches_real_envelope() -> None:
    payload = {
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "window": "weekly",
                                "remaining_fraction": 0.7527,
                                "reset_time": "2026-12-30T13:50:00Z",
                                "description": "Weekly",
                            },
                            {
                                "id": "gemini-5h",
                                "window": "5h",
                                "remaining_fraction": 0.1485,
                                "reset_time": "2026-12-26T17:41:12Z",
                                "description": "5h",
                            },
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "buckets": [
                            {
                                "id": "3p-5h",
                                "window": "5h",
                                "remaining_fraction": 0.5674,
                                "reset_time": "2026-12-26T18:27:26Z",
                                "description": "5h",
                            }
                        ],
                    },
                ]
            },
        },
    }
    buckets = parse_agy_usage_json(json.dumps(payload))
    assert round(buckets["gemini-5h"]["remaining_fraction"], 2) == 0.15
    assert round(buckets["gemini-weekly"]["remaining_fraction"], 2) == 0.75
    assert round(buckets["3p-5h"]["remaining_fraction"], 2) == 0.57


def test_parse_agy_models_strips_spinner_lines() -> None:
    raw = (
        "\r⠋ Fetching available models...\r⠙ Fetching available models...\n"
        "gemini-4-neon-high            Gemini Neon (High)\n"
        "gemini-pro-orchestrator-neon  Orchestrator (Neon)\n"
        "claude-sonnet-5-5-medium      Claude Sonnet 5.5 (Medium)\n"
    )
    models = parse_agy_models_text(raw)
    assert models == [
        ("gemini-4-neon-high", "Gemini Neon (High)"),
        ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)"),
        ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ]


def test_windows_groups_countdown_and_block_bars() -> None:
    assert model_context_window("gemini-helium-low") == 1_000_000
    assert model_context_window("claude-sonnet-5-5-medium") == 200_000
    assert model_quota_group("gemini-4-neon-high") == ("gemini-5h", "Gemini")
    assert model_quota_group("claude-opus-5-5-high") == ("3p-5h", "Claude")
    assert model_display_name("gemini-pro-orchestrator-neon") == "Orchestrator (Neon)"

    now = datetime(2026, 12, 26, 16, 44, 0, tzinfo=UTC)
    assert format_reset_countdown("2026-12-26T18:27:26Z", now_utc=now) == "1h43m"
    assert format_reset_countdown("2026-12-26T17:41:12Z", now_utc=now) == "57m"
    assert format_reset_countdown("2026-12-30T13:50:00Z", now_utc=now) == "3d21h"

    filled, empty = render_block_bar(0.09, width=8)
    assert filled == "█" and empty == "░░░░░░░"
    filled2, empty2 = render_block_bar(0.57, width=8)
    assert filled2 == "█████" and empty2 == "░░░"


def test_credits_report_balance_and_the_users_agy_setting(tmp_path: Path) -> None:
    settings = tmp_path / "settings.json"
    out = json.dumps({"command": {"name": "credits", "data": {"remaining_credits": 255}}})

    def fetch(stdout: str = out, code: int = 0) -> dict:
        return fetch_agy_credits(
            runner=lambda cmd, **_: subprocess.CompletedProcess(cmd, code, stdout, ""),
            settings_path=settings,
        )

    assert fetch() == {"remaining": 255, "enabled": False}
    settings.write_text('{"useG1Credits": true}', encoding="utf-8")
    assert fetch() == {"remaining": 255, "enabled": True}
    # Unknown must never look like a balance of zero.
    assert fetch("{}") == fetch("oops") == fetch(code=2) == {}
