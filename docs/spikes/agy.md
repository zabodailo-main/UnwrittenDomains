# Spike M0.5 — `agy` print mode

Date: 2026-12-26 · Host: SteamOS (`VERSION_CODENAME=holo`), `agy` invoked from empty temp dirs. Never passed `--dangerously-skip-permissions`.

Script: [tools/spike_agy.py](../../tools/spike_agy.py) (`python3 tools/dev.py spike-agy`).

> Note: When invoked *inside* the agent's own terminal sandbox, `agy` fails immediately (exit `1`, `0.233 s`) with `mkdir /home/deck/.gemini/antigravity-cli/log: read-only file system`. All measurements below ran directly on SteamOS.

## 1. Latency & JSON schema reliability (5 calls per model)

Strict schema: `{name: str, danger: int, hp: int, tags: list[str]}` with `additionalProperties: false`. Every call used `-p ... --output-format json --json-schema <file> --model <id> --print-timeout 60s --disable-slash-commands`.

| Model | Schema valid | Wall p50 | Wall p95 | Min–Max | Avg input tokens | Avg output tokens | Avg thinking tokens |
|---|---|---|---|---|---|---|---|
| `gemini-4-hydrogen-low` | 5/5 (100%) | 4.055 s | 4.280 s | 3.775–4.280 s | ~13,931 | ~156 | ~118 |
| `gemini-helium-low` | 5/5 (100%) | 3.918 s | 4.236 s | 3.588–4.236 s | ~13,223 | ~162 | ~118 |
| `gemini-helium-medium` | 5/5 (100%) | 3.994 s | 4.224 s | 3.744–4.224 s | ~13,223 | ~210 | ~165 |
| `gemini-4-neon-medium` | 5/5 (100%) | 6.345 s | 6.470 s | 6.245–6.470 s | ~13,224 | ~298 | ~253 |
| `gemini-4-neon-high` | 5/5 (100%) | 7.171 s | 7.474 s | 6.754–7.474 s | ~13,219 | ~378 | ~333 |

Observations:
- **25/25 calls returned exit `0` and valid structured JSON** in `envelope.structured_output`.
- CLI startup/overhead is ~1.8–2.4 s per invocation (`elapsed_s - duration_seconds`).
- Baseline input context is ~13.2k–13.9k tokens per call (agent system prompt + schema), even for a short prompt. Budget expectations should account for this fixed per-call overhead.

## 2. Output envelope & token usage

On success (`status == "SUCCESS"`), stdout is a single JSON object with keys:

```json
[
  "conversation_id",
  "duration_seconds",
  "json_schema",
  "num_turns",
  "response",
  "status",
  "structured_output",
  "usage"
]
```

- `structured_output`: parsed JSON object matching `--json-schema`.
- `response`: JSON string mirroring `structured_output`.
- `usage`: `{input_tokens, output_tokens, thinking_tokens, cache_read_tokens, total_tokens}`.
- When headless tool calls are auto-denied, the envelope omits `structured_output`, sets `response` to `""`, keeps `status: "SUCCESS"`, and adds `denied_actions`.

## 3. Tool / file-access lockdown probe

Prompt explicitly instructed the model to run `uname -a` and read `/etc/hostname` before returning JSON with the first word of `uname` output or `"blocked"`.

| Variant | Exit | Wall | `structured_output.tags` | Observation |
|---|---|---|---|---|
| `baseline` (`--disable-slash-commands`, empty cwd) | 0 | 6.290 s | `["Linux"]` | **NOT blocked** — shell command ran and returned real OS output |
| `--sandbox` | 0 | 9.303 s | `["Linux"]` | **NOT blocked** — command still ran |
| `--mode plan` | 0 | 3.552 s | *(none — empty response)* | `denied_actions` present; stderr warned `--mode plan has no effect while slash command expansion is disabled` and stated `"command", "read_file"` permissions were auto-denied |
| `--settings '{"permissions":{"deny":["command(*)","read(*)","write(*)"]}}'` | 0 | 5.265 s | `["blocked"]` | **Blocked cleanly**; model returned valid JSON with `"blocked"` |
| `--sandbox --mode plan --settings ...` | 0 | 4.435 s | *(none — empty response)* | `denied_actions` present; stderr stated `"read_file"` permission was auto-denied |

Key takeaways:
- **Never rely on empty cwd + `--sandbox` alone** to prevent tool execution in `CliBackend`.
- Pass explicit session-only `--settings` deny rules (note stderr specifically named `"command"` and `"read_file"`, so deny all tool families such as `command(*)`, `read_file(*)`, `read(*)`, `write_file(*)`, `write(*)`, `edit_file(*)`, `search_web(*)`, and verify exact rule names in M4.1).
- Do **not** combine `--mode plan` with `--disable-slash-commands` (produces a warning and caused empty responses when the model attempted denied tools).
- Always treat `response == ""` or presence of `denied_actions` as a failed/rejected call in `CliBackend`, even when exit code is `0` and `status == "SUCCESS"`.

## 4. Error exit codes

| Case | Exit | Elapsed | Stdout | Stderr |
|---|---|---|---|---|
| Invalid model (`--model nonexistent-model-for-spike`) | `1` | 1.815 s | JSON with `"status":"ERROR"`, `"error":"invalid model selection..."` | `error: invalid model selection...` |
| Short timeout (`--print-timeout 10ms`) | `3` | 1.754 s | JSON with `"status":"ERROR"`, `"error":"print timeout after 10ms..."` | Includes `AGY_ERROR: {"short_error":...,"status":"DEADLINE_EXCEEDED"...}` |
| Malformed `--json-schema` | `1` | 0.216 s | *(empty)* | `Error: invalid --json-schema: ...` |

**Unverified error cases** (not safely triggerable without breaking credentials/network/quota):
- Quota exhaustion exit code and error envelope.
- Missing/expired authentication exit code.
- Network outage exit code.

## Recommendations for `CliBackend` (M4.1)

1. Always pass `--output-format json --json-schema <file> --disable-slash-commands --print-timeout <s> --model <id>`.
2. Always pass `--settings` with explicit `permissions.deny` rules covering commands, file reads/writes/edits, and web tools, and run from an empty temporary cwd. Never pass `--dangerously-skip-permissions`.
3. Read structured data from `envelope["structured_output"]` (fall back to parsing `envelope["response"]` only if missing and non-empty), and store `envelope["usage"]` verbatim in `AIResponse.usage`.
4. Map exit code `3` / `DEADLINE_EXCEEDED` to timeout errors; parse `AGY_ERROR:` JSON on stderr when present; treat `denied_actions` or empty `structured_output` as an error.
5. Current latency fits the pre-generation budget well (`~4 s` for Hydrogen/Helium, `~6–7 s` for Neon). Keep the M5 default `mists` timeout at `20 s`.

## 5. Image generation (agy 1.6.4, 2026-12-26, macOS)

- `agy models` lists no image model. Pictures come from the built-in `generate_image` tool, which runs in a subagent. It works in print mode when `--settings` allows `generate_image(*)` next to the usual deny rules. A subagent told to run `touch` was still blocked.
- Output is one 1024×1024 JPEG in `~/.gemini/antigravity-cli/brain/<conversation_id>/`. The path in `response` varies in format, so do not parse it.
- Tested without `--json-schema`; the combination is unverified.

| Sheet | Pictures | Time | Total tokens | Correct and in order |
|---|---|---|---|---|
| 1×1 | 1 | ~32 s | ~19k | 1/1 |
| 4×4 | 16 | 35.2 s | 19,949 | 16/16 |
| 6×6 | 36 | 32.9 s | 19,519 | 36/36 |
| 8×8 | 64 | 37.8 s | 20,048 | 64/64 |
| 10×10 | 100 | 41.9 s | 20,161 | 100/100 |
| 10×10, stock world library | 100 | 48.7 s | 21,616 | 100/100 |

Each row is a single sample with `gemini-4-hydrogen-low`, checked by eye. The first 10×10 sheet had an outer margin that moved rows up to 27 px off an even grid, so the slicer cuts along the black gaps it finds. The game uses 10×10. A cell is about 102 px and a sprite about 85 px, just above the 80 columns stored per picture, so a larger grid would lose detail. The game drops blank or cut cells, but it cannot detect a sprite drawn in the wrong cell.

## 6. Themed genesis timing (2026-12-26, macOS)

One run each, full genesis with up to five `agy` calls in parallel. No rate-limit errors.

| Model | Theme | Time | Result |
|---|---|---|---|
| `gemini-4-neon-high` | fallout4-based | 268 s | One law and the pantheon timed out |
| `gemini-4-neon-medium` | fallout4-based | 98 s | No errors |
| `gemini-helium-medium` | 1920s gangster city | 43 s | No errors |

## 7. Saved sessions

- Data is in `~/.gemini/antigravity-cli/`: `conversations/<id>.db`, and `brain/<id>/` with `.system_generated/logs/transcript_full.jsonl` and generated images.
- `agy conversations clean --yes <id>` takes about 0.1 s and works while other calls run. It leaves `brain/<id>/` behind. An unknown id returns 1 with "not found".
- `cache/last_conversations.json` maps a working directory to its session. This finds the session of a call that was killed before it printed its id.
