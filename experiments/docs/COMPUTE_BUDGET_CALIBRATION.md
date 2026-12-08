# Compute Budget Calibration & Latency Baseline

> **Scope & Hygiene**: Strictly aggregated read-only metrics from `workbench.sqlite` (`277` runs, `197` reviews, `94` units; zero `unit_id`/PII/log paths exported), real local APFS CoW + SQLite FTS5 timings on `d_full_20261130_readonly`, and exact stage-execution counts from [`active_benchmark_roster.json`](active_benchmark_roster.json) (`Set B`: `12` clusters, `22` stages, `71` targets, `10` post-S1 cross-stage reuse transitions).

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
| **Tier 1** | 4 Main Systems (`DirectAutonomous`, `ModularRAG-LCA`, `RolePipeline-MAS`, `LCI-Workbench`) × 22 stages | 88 | 88 |
| **Tier 1** | Core 2 Systems (`DirectAutonomous`, `LCI-Workbench`) +2 Extra Repetitions (`R=3`) | 48 (6-cluster / 12-stage subset) | 88 (all 22 stages) |
| **Tier 1** | `RQ2` Reuse Arms A & C × 10 post-S1 transitions × 2 Core Systems (Arm B in main matrix) | 40 | 40 |
| **Tier 1** | `RQ2` `D+/D-` Paired Controlled Error Injection (3 multi-stage × 2 arms × 2 core) | 12 | 12 |
| **Tier 1** | `RQ3` Deterministic / `NoOp` Maintenance Baselines × 4 Maintenance stages | 4 | 4 |
| **Tier 1 Subtotal** | | **192** | **232** |
| **Tier 2** | 3 Single-Factor Ablations (`NoClosureGate`, `NoReview`, `SingleAuthor-Gated`) | 36 (12-stage subset) | 66 (all 22 stages) |
| **Tier 2** | `Oracle-Assisted` vs `Corpus-Retrieval` (2 Core Methods × 22 stages) | 44 | 44 |
| **Tier 2** | 2nd Model Family + Budget Gradients (6-cluster / 12-stage stratified subset) | 48 | 48 |
| **Tier 2 Subtotal** | | **128** | **158** |
| **Tier 3** | `Frozen-rule transfer` (`Set A -> Set B` `2×2`, Static arms reuse Tier 1) | **+44** | **+44** |
| **Grand Total** | **`Tier 1 + Tier 2` / `Tier 1–3`** | **320 / 364** | **390 / 434** |

## (c) Sequential Critical-Path Wall-Clock (`2×` vs. `4×` Episode Concurrency)

- `Set B` DAG stage lengths across `12` episodes: `[2, 2, 3, 2, 2, 2, 2, 1, 1, 3, 1, 1]` (`K_max = 3` sequential floor).
- Exact LPT makespan per full 22-stage sweep: `22` waves (`1×`), **`11` waves (`2×`)**, **`6` waves (`4×`)**.

| Latency Regime | Stage Latency | 1 Sweep (22 stg, `2×` / `4×`) | Tier 1 excl. `D+/D-` (180 stg, `2×` / `4×`) | Tier 1 excl. `D+/D-` (220 stg, `2×` / `4×`) | Tier 1+2 w/ `D+/D-` (320 stg, `4×`) | All Tiers w/ T3 (`4×`) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `optimistic_slim_12m` | 12.0 min | 2.2h / 1.2h | 17.6h / 10.4h | 21.6h / 12.0h | 19.6h | 22.0h |
| `nominal_slim_18m` | 18.0 min | 3.3h / 1.8h | 26.4h / 15.6h | 32.4h / 18.0h | 29.4h | 33.0h |
| `conservative_25m` | 25.0 min | 4.58h / 2.5h | 36.67h / 21.67h | 45.0h / 25.0h | 40.83h | 45.83h |
| `empirical_prod_p50_31m` | 31.1 min | 5.7h / 3.11h | 45.61h / 26.95h | 55.98h / 31.1h | 50.8h | 57.02h |

> *(注：上表第 4–5 列为不含 `D+/D-` 12 阶段的主矩阵+R=3+复用三臂+维护基线 `180 / 220` 阶段数；含 `D+/D-` 的 `Tier 1 = 192 / 232` 约再增加 `1.2–2.5h @ 4×`，已在第 6 列 `320 stg` 合并计入。)*

## (d) Multi-Role Token & API-Equivalent Cost Scenarios

> **Production vs. Evaluation Cost Accounting Separation**: Production runs (Lead + Author + internal Reviewer + voluntary self-checks) are charged strictly to Efficiency ($E$). Independent scientific evaluation (Programmatic verification helpers + Dual-family Method-Blinded `LLM Judges` + Human Expert Calibration & Blind Audit) is accounted separately below under **Evaluation Cost** per [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md).

| Token Profile | Tokens / Stage (Lead+Author+Rev) | Tier 1 Production (192–232 stg) | Tier 1+2 Production (320–390 stg) | Tier 1–3 API Equiv |
| --- | ---: | ---: | ---: | ---: |
| `economy_180k_tokens_per_stage` | 180,000 | 34.6M–41.8M (\$138.2–\$167.0) | 57.6M–70.2M (\$230.4–\$280.8) | \$262.08–\$312.48 |
| `nominal_320k_tokens_per_stage` | 320,000 | 61.4M–74.2M (\$307.2–\$371.2) | 102.4M–124.8M (\$512.0–\$624.0) | \$582.40–\$694.40 |
| `heavy_500k_tokens_per_stage` | 500,000 | 96.0M–116.0M (\$576.0–\$696.0) | 160.0M–195.0M (\$960.0–\$1170.0) | \$1092.00–\$1302.00 |

### Independent Evaluation Cost Ledger (Tier-1 Main Matrix + Calibration)

- **Tier-1 Main Target Evaluations**: `426–568` target deliverables (`4 × 71 = 284` main matrix + `2` extra `R=3` reps over 6-cluster/36-target subset `142` or full 71-target set `284`, before counting `RQ2` reuse/injection or `RQ3` maintenance baseline targets).
- **Tool-Augmented Dual-Family `LLM Judges` + `~15%` Tie-Breaker (`Judge C`)**:
  - `Judge A` + `Judge B` blinded reviews: `852–1,136` target reviews (`50k–80k` tokens/review incl. PDF `[Page N]` & DB tool calls).
  - Escalated `Judge C` tie-breaker reviews (~15% disagreement/novel-path): `128–170` reviews.
  - **Total Tier-1 `LLM Judge` Volume**: **`980–1,306` reviews** = **`~49.0M–104.5M` evaluation tokens (`\$196–\$418` at `\$4.0/1M` API)**, tracked strictly outside production $E$.

## (e) Three-Stage Human Expert Calibration & Blind-Audit Budget (Initial Resource Plan)

- **Stage 1 · Pre-Freeze `Set A` Expert Calibration**: `30–50` multi-paradigm & representation-invariance outputs rated blind by human experts on the 4-criterion categorical protocol (with dual-expert overlap for `Human–Human κ`) = **`~20–30` person-hours**.
- **Stage 2 · Formal `Set B` `10%–15%` Stratified Random Blind Audit**: Initial budget auditing `10%–15%` of main Tier-1 target deliverables stratified across `method × task_genre × provisional_verdict` (explicitly covering dual-Judge unanimous `Valid` and unanimous `Invalid` cells to catch shared blind spots & method-conditioned bias) = **`~18–35` person-hours** (`43–85` cases incl. dual-expert overlap).
- **Stage 3 · Disagreement & High-Risk Escalation Adjudication**: Targeted expert resolution of persistent Judge disagreements or high-risk `Propagated Error` / novel topology disputes = **`~6–12` person-hours**.
- **Initial Commitment**: **`~44–77` person-hours** (starting resource plan subject to empirical calibration adjustment; scoped strictly to evaluator calibration & reliability verification, not claimed as a human production benchmark).

## (f) Pre-Registered `Set A` Calibration Cut Triggers (Strict Evaluator Protection Rule)

- **Gate**: Run `Set A` (`4` episodes, `6` stages, `19` targets) live agent + dual-Judge calibration (`30–50` expert-rated outputs) across `DirectAutonomous` and `LCI-Workbench` BEFORE locking final `Set B` production tiers.
- **Invariant Budget Protection Rule**: When wall-clock or token limits tighten, **cut `Tier 3` first $\to$ trim `Tier 2` secondary slices $\to$ NEVER reduce primary `[Page N]` evidence, drop `$D^+/D^-$`, or weaken independent tool-augmented `LLM Judge` / stratified human audit**.
- **Green (`Set A live median stage latency <= 20.0 min`)**: Execute full `Tier 1` (`232` stage-execs incl. `R=3` + `D+/D-`) + full `Tier 2` (`158` stage-execs) + `Tier 3` (`+44`).
- **Amber (`20.0 min < Set A live median stage latency <= 30.0 min`)**: Preserve full `Tier 1` main matrix, `RQ2` (`Arm A/C` + `D+/D-`) & `RQ3` baselines, switch `R=3` repetitions to pre-registered 6-cluster stratified subset (`Tier 1 = 192` stage-execs); run `Tier 2` with 6-cluster subset (`128` stage-execs); defer `Tier 3`.
- **Red (`Set A live median stage latency > 30.0 min (or single-stage p90 > 75 min)`)**: Hard-protect `Tier 1` (`192` stage-execs with 6-cluster `R=3` & `D+/D-`); restrict `Tier 2` to 6-cluster Oracle/ablation slices (`<= 84` stage-execs); drop `Tier 3` completely while preserving 100% full-corpus & dual-Judge evaluation quality.
