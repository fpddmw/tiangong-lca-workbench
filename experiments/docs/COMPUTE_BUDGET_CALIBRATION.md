# 4D Compute Budget Calibration & Latency Baseline (`P1-17`)

> **Scope & Hygiene**: Strictly aggregated read-only metrics from `workbench.sqlite` (`277` runs, `197` reviews, `94` units; zero `unit_id`/PII/log paths exported), real local APFS CoW + SQLite FTS5 timings on `d_full_20261130_readonly`, and exact stage-execution counts from [`active_benchmark_roster.json`](active_benchmark_roster.json) (`Set B`: `12` clusters, `22` stages, `71` targets, `10` post-S1 `RQ3` transitions).

## (a) Empirical Production Baseline vs. Offline Slimmed Expectations

### 1. Empirical `workbench.sqlite` Production Baseline (`277` Runs / `197` Reviews)

| Metric | Count / Sample | Median | Mean | P90 | Max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Author Run (`succeeded`) | 66 / 96 | 29.27 min | 53.73 min | 116.73 min | 307.46 min |
| Reviewer Run (`succeeded`) | 152 / 181 | 1.81 min | 1.94 min | 2.71 min | 9.75 min |
| Active `persisted_draft` Unit Total Wall-Clock | 18 units | 122.49 min | 205.57 min | 456.95 min | 669.22 min |
| Active `persisted_draft` Review Rounds / Unit | 18 units | 3.5 | 6.94 | 14.0 | 23.0 |
| Active `open` Unit Total Wall-Clock | 32 units | 65.34 min | 93.01 min | 155.83 min | 471.74 min |

- **Review Verdicts (`197` total)**: `needs_revision` = `136`, `pass` = `36`, `blocked` = `24`, `pending` = `1`.
- **Offline Slimming Factors**: Replaces ~3,000 ms HTTPS round-trips with local SQLite FTS5, pre-parses `[Page N]` Markdown (eliminating per-run PDF parsing), caps review iterations at `max_review_rounds = 2` (eliminating multi-round 6–23 review tails), and removes prose boilerplate warnings. **Expected offline range: `12–25 min/stage`**, subject to **mandatory live `Set A` (`6` stages / `19` targets) calibration** before locking final `Set B` tiers.

### 2. Measured Local Infrastructure Benchmarks (`d_full_20261130_readonly`, `5,881` Processes / `8,451` Versions)

| Operation | Trials | Median (ms) | Mean (ms) | Max (ms) |
| --- | ---: | ---: | ---: | ---: |
| APFS `cp -cR` CoW Clone (incremental, no re-hash) | 4 | 366.55 | 366.84 | 369.34 |
| APFS `cp -cR` CoW Clone + Full `ROOT_SHA256` Verify | 1 | 365.58 | 365.58 | 365.58 |
| `lci_store.sqlite` FTS5 `search_entities` | 12 | 3.35 | 15.13 | 95.88 |
| `lci_store.sqlite` O(1) `lookup_entity` | 25 | 0.7 | 0.76 | 1.42 |
| `delta_scanner.scan_delta_artifacts` (full 15k+ entities) | 3 | 596.94 | 609.6 | 634.93 |

## (b) Closed Stage-Execution Budget (`Tier 1`, `Tier 2`, `Tier 3`)

| Tier | Component | Stage-Executions (Compact / Subset) | Stage-Executions (Full) |
| --- | --- | ---: | ---: |
| **Tier 1** | 4 Main Methods (`DirectAutonomous`, `ModularRAG-LCA`, `RolePipeline-MAS`, `StateGatedWorkbench`) × 22 stages | 88 | 88 |
| **Tier 1** | Core 2 Methods (`DirectAutonomous`, `StateGatedWorkbench`) +2 Extra Repetitions (`R=3`) | 48 (6-cluster / 12-stage subset) | 88 (all 22 stages) |
| **Tier 1** | `RQ3` Arm A + Arm C × 10 post-S1 transitions × 2 Core Methods (Arm B in main matrix) | 40 | 40 |
| **Tier 1** | `RQ4` Deterministic / `NoOp` Baselines × 4 Maintenance stages | 4 | 4 |
| **Tier 1 Subtotal** | | **180** | **220** |
| **Tier 2** | 3 Single-Factor Ablations (`NoClosureGate`, `NoReview`, `SingleAuthor-Gated`) | 36 (12-stage subset) | 66 (all 22 stages) |
| **Tier 2** | `Oracle-Assisted` vs `Corpus-Retrieval` (2 Core Methods × 22 stages) | 44 | 44 |
| **Tier 2** | `D+/D-` Paired Controlled Error Injection (3 multi-stage × 2 arms × 2 core) | 12 | 12 |
| **Tier 2** | 2nd Model Family + Budget Gradients (6-cluster / 12-stage stratified subset) | 48 | 48 |
| **Tier 2 Subtotal** | | **140** | **170** |
| **Tier 3** | `Frozen-rule transfer` (`Set A -> Set B` `2×2`, Static arms reuse Tier 1) | **+44** | **+44** |
| **Grand Total** | **`Tier 1 + Tier 2` / `Tier 1–3`** | **320 / 364** | **390 / 434** |

## (c) Sequential Critical-Path Wall-Clock (`2×` vs. `4×` Episode Concurrency)

- `Set B` DAG stage lengths across `12` episodes: `[2, 2, 3, 2, 2, 2, 2, 1, 1, 3, 1, 1]` (`K_max = 3` sequential floor).
- Exact LPT makespan per full 22-stage sweep: `22` waves (`1×`), **`11` waves (`2×`)**, **`6` waves (`4×`)**.

| Latency Regime | Stage Latency | 1 Sweep (22 stg, `2×` / `4×`) | Tier 1 (180 stg, `2×` / `4×`) | Tier 1 (220 stg, `2×` / `4×`) | Tier 1+2 (320 stg, `4×`) | All Tiers w/ T3 (`4×`) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `optimistic_slim_12m` | 12.0 min | 2.2h / 1.2h | 17.6h / 10.4h | 21.6h / 12.0h | 19.6h | 22.0h |
| `nominal_slim_18m` | 18.0 min | 3.3h / 1.8h | 26.4h / 15.6h | 32.4h / 18.0h | 29.4h | 33.0h |
| `conservative_25m` | 25.0 min | 4.58h / 2.5h | 36.67h / 21.67h | 45.0h / 25.0h | 40.83h | 45.83h |
| `empirical_prod_p50_31m` | 31.1 min | 5.7h / 3.11h | 45.61h / 26.95h | 55.98h / 31.1h | 50.8h | 57.02h |

## (d) Multi-Role Token & API-Equivalent Cost Scenarios

> Independent `Q-C-E` deterministic evaluation uses zero LLM tokens and is accounted separately.

| Token Profile | Tokens / Stage (Lead+Author+Rev) | Tier 1 (180–220 stg) | Tier 1+2 (320–390 stg) | Tier 1–3 (364–434 stg API equiv) |
| --- | ---: | ---: | ---: | ---: |
| `economy_180k_tokens_per_stage` | 180,000 | 32.4M–39.6M (\$129.6–\$158.4) | 57.6M–70.2M (\$230.4–\$280.8) | \$262.08–\$312.48 |
| `nominal_320k_tokens_per_stage` | 320,000 | 57.6M–70.4M (\$288.0–\$352.0) | 102.4M–124.8M (\$512.0–\$624.0) | \$582.4–\$694.4 |
| `heavy_500k_tokens_per_stage` | 500,000 | 90.0M–110.0M (\$540.0–\$660.0) | 160.0M–195.0M (\$960.0–\$1170.0) | \$1092.0–\$1302.0 |

## (e) Human Blind-Audit Time Budget

- **Blind `Indeterminate` Pool Dual-Annotator Check**: 5%–15% of `284` Tier-1 outcomes (`14–43` items × 2 annotators × 10–15 min) = **`4.7–21.5` person-hours**.
- **Overlapping Dual-Annotator `Tier-1` Audit (`Cohen's κ`)**: `36` stratified targets × 2 annotators × 15–20 min = **`18.0–24.0` person-hours**.
- **Total Human Audit Commitment**: **`22.7–45.5` person-hours** (evaluator verification only; not claimed as a human production trial).

## (f) Pre-Registered `Set A` Calibration Cut Triggers

- **Gate**: Run Set A (4 episodes, 6 stages, 19 targets) live agent calibration across DirectAutonomous and StateGatedWorkbench BEFORE locking final Tier 1-3 execution matrix.
- **Green (`Set A live median stage latency <= 20.0 min`)**: Execute full Tier 1 (220 stage-execs, full 12-cluster R=3) + full Tier 2 (170 stage-execs) + Tier 3 (+44 stage-execs).
- **Amber (`20.0 min < Set A live median stage latency <= 30.0 min`)**: Preserve full Tier 1 main matrix & RQ3/RQ4, switch R=3 core repetitions to pre-registered 6-cluster stratified subset (Tier 1 = 180 stage-execs); run Tier 2 with 6-cluster ablation subset (140 stage-execs); defer Tier 3 unless spare wall-clock remains.
- **Red (`Set A live median stage latency > 30.0 min (or single-stage p90 > 75 min)`)**: Hard-protect Tier 1 (180 stage-execs with 6-cluster R=3); restrict Tier 2 strictly to D+/D- injection (12) + 6-cluster Oracle/model/ablation slices (<= 96 stage-execs); drop Tier 3 Frozen-rule transfer completely.
