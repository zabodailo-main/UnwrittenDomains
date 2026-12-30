# AGENTS.md — instructions for coding agents

You are building **Unwritten Domains** (package and command `udom`), a terminal roguelike in the spirit of ADOM. AI writes the world, its laws and its plot during play.

## Read first
1. `docs/DEVELOPMENT_PLAN.md`: milestones, tasks, acceptance criteria, Definition of Done.
2. `docs/PROGRESS.md`: where we are. Continue the first unfinished task of the current milestone.
3. The docs specific to that milestone: `ARCHITECTURE.md`, `RULES_API.md`, `AI_PIPELINE.md`, `BALANCE.md`, `STORY_AND_GODS.md`, `DECISIONS.md`.

## Working rules
- **Milestone gates are hard stops.** When all tasks of a milestone are done:
  - write `docs/demos/Mx.md`
  - update `PROGRESS.md`
  - tag `mX-done`
  - **stop and ask the human for review**

  Do not start the next milestone without approval.
- Work task by task, with one focused commit per task (`M1.3: ops applier with validation`). Do not push unless the human asks.
- Python ≥ 3.12, src layout, type hints everywhere, `ruff` clean, tests green. Use the project venv (`.venv`). SteamOS has no system pip and a read-only root, so never try to install system packages.
- Runtime dependencies are **stdlib only** unless DECISIONS.md says otherwise. Dev dependencies: pytest, hypothesis, ruff.
- Tests must **not** need network or a live `agy`. Use `ReplayBackend` with fixtures in `tests/fixtures/ai_responses/`.
- **Test only what you changed.** After a local change, run `python3 tools/dev.py lint` and `python3 tools/dev.py test-changed`. The second runs the tests that use the changed code or the code that directly calls it. Do this before you commit; after a commit, add `--since HEAD~1`.
  - If it says `No test reaches: ...`, run the closest existing test by name, or add one if the behavior is new.
  - **The latest saves are a mandatory check.** `test-changed` always runs `tests/test_latest_saves.py` too. It plays copies of the five latest saves on this computer, each with its own world's rules. Never skip it or commit while it fails. If your change affects play and this test doesn't use it yet, extend the test. Never commit a save or copy data from one into the repo.
  - Do **not** run the full suite (`dev.py test`, or `pytest` without a test's name) after a local change, a commit or a pull.
- **The full suite runs only on a push.** When the human asks for a push, use `python3 tools/dev.py push`, never plain `git push`. It pushes to `main` only if lint and all tests pass. If a test fails, fix it, check the fix with `test-changed`, commit, and push again.
- Determinism: all randomness goes through `udom.engine.rng`. No `random`, no `time` in game logic.
- **UI changes:** render touched screens across `80x25`, `106x30`, and wide sizes (e.g. `149x39`) to inspect layout/aesthetics, and keep `tests/ui/test_aesthetics.py` green. Add new full-screen views to `tests/ui/gallery.py`, so that the balance test covers them. After larger layout changes, `python3 tools/dev.py review-ui` asks `agy` for scores and suggestions (it uses quota; `--show` only prints the views).

## Security rules (non-negotiable)
- **Never execute AI-generated Python code.** World Laws and prayer patches are strictly **declarative JSON** interpreted in-process over the trusted bundled `udom/rules/stock/core.py` (`udom/rules/laws.py`).
- Validate every law JSON file against `validate_law_dict` and verify SHA-256 manifests (`udom/rules/manifest.py`); disallow `.py` files in generated rules directories.
- Never pass `--dangerously-skip-permissions` to `agy`. Run agy generation calls from an empty scratch directory.

## When unsure
- Don't guess facts about tools, flags or APIs. Check them with `--help`, read the source, or write a spike, and record the findings in `docs/spikes/`.
- If the plan is ambiguous or conflicts with reality, pick the simplest option that fits the pillars, record it in `DECISIONS.md`, and mention it at the next gate.
