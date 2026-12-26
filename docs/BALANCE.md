# Balance through simulation

The ruleset itself is generated, so no fixed power formula can exist. **Power is whatever wins fights and keeps characters alive.** We measure it by simulation.

## 1. Headless simulation

- `udom.balance.headless` runs the engine without a UI, using the scheduler, ops and monster AI.
- A simulation batch runs **entirely inside one sandboxed worker**, with the engine and rules in the same process. This avoids per-call IPC, and the untrusted rules are still contained.
- The input is a job spec: rules version, scenario, bot, seeds and sample size. The output is a metrics JSON.

## 2. Bots

| Bot | Behavior | Purpose |
|---|---|---|
| Brute | Advance, melee, quaff a healing item below 30% life | Baseline melee power |
| Caster | Uses abilities by expected value, keeps distance | Ability and resource balance |
| Skirmisher | Ranged attacks, kiting | Speed and range balance |
| Survivor | Retreats, uses items, avoids unwinnable fights | Measures the *recoverable* difficulty |
| Explorer | Full-run bot: explores levels, fights, descends, levels up | Survival curves over danger levels |

Bots use only the public action interface and read only information the player could see. They work for any ruleset because they reason through `define()` metadata (life stat, abilities, costs, targeting) and simple expected-value probing.

## 3. Metrics

| Metric | Definition |
|---|---|
| `win_rate(entity, bot@level)` | Share of duels won by the bot character at an equal danger level |
| `ttk` | Mean turns to kill, in both directions |
| `dpt` | Damage per turn dealt and taken, normalised by the life stat |
| `survival_curve` | Explorer bot: P(alive) when reaching danger level d |
| `sensitivity` | Change in win rate when each base stat is raised by +10%. Detects dominant or useless stats |
| `class_spread` | Max − min survival at danger level 5 across race/class pairs |

## 4. Bands (defaults in `udom/balance/bands.json`, tunable)

- **Monster at danger level d vs. the Survivor bot at character level ≈ d:** bot win rate 55–85%. For unique or boss monsters: 25–55% vs. the Survivor bot, and 40–70% vs. the best of all bots.
- **Item of tier t:** improves bot win rate against danger-t monsters by 3–15 percentage points, artifacts by 10–30.
- **Ruleset at genesis:**
  - Explorer bot survival to danger level 5 is 35–80% for every race/class pair.
  - `class_spread` ≤ 30 percentage points.
  - No stat has sensitivity above 3× the median.
  - Every class wins ≥ 1 scenario where it is the best class.
- **Law patch:** the change in Explorer survival to danger level 5 must stay within ±20 percentage points, and no single class may change by more than 25 percentage points. Gods *may* grant big boons, but the cost proposal must offset them. Sims run on the patched ruleset with the cost applied.

## 5. Tuner

- Every stat marked `scales_with_power` in `define()` is multiplied by a factor `f`. Integer stats are rounded, and min/max limits are respected.
- Binary search on `f` in [0.25, 4.0] until the metric lands inside its band, with at most 8 iterations and adaptive sample sizes (stop early when the confidence interval is clearly inside or outside the band).
- If `f` would leave [0.5, 2.0], the entity counts as mechanically broken. It goes back to the AI with a repair prompt, or is rejected.

## 6. Performance budget (Steam Deck)

- Start with N = 200 duels per check, and adapt with sequential testing (Wilson interval).
- Background CPU limit: at most 1 core by default (`nice` 10). Pause while the player is in the middle of a turn input burst.
- Cache results by `(rules_version, entity_hash, bot, band)`. A law patch invalidates only caches for entities affected by the changed hooks. This is approximate, so v1 invalidates everything for simplicity.

## 7. Self-balancing over time (optional, after M10)

The plan has **no rubber-banding**. Telemetry from the player's own runs (deaths per danger level, kill times) may be used to *recalibrate the bands between runs*. This is opt-in, stored locally only, and never changes a run in progress.
