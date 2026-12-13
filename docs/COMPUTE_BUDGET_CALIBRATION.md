# Compute Budget Calibration & Latency Baseline

> **Scope & Hygiene (`2026-12-11 Frozen Set B Update`)**: Historical empirical baseline from `workbench.sqlite` (`277` runs, `197` reviews, `94` units; zero `unit_id`/PII/log paths exported) + local APFS CoW / SQLite FTS5 timings (`d_full_20261130_readonly`), paired with the frozen **`Set B` roster** in [`active_benchmark_roster.json`](active_benchmark_roster.json) (`9` clusters / `16` stages / `55` targets / `7` post-S1 transitions; `EP-14`, `EP-17`, and `PKG-STEEL-METALLURGY` excluded as Group-3 unready). Legacy `DirectAutonomous`, `LCI-Workbench`, `gpt-6.2-sol`, and `gpt-6.2-astra` labels from pre-pivot drafts are retired; active runs use the `5+1` capability ladder with `Codex (gpt-6.3-astra, xhigh)`.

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

## (b) Closed Stage-Execution Matrix (`5+1` Capability Ladder on Frozen `Set B`: `9` Clusters / `16` Stages / `55` Targets)

| Tier / Priority | Table & Component | Stage-Executions | Notes |
| :--- | :--- | ---: | :--- |
| **Core** | **Table 1** · 3 Primary Stack Configs (`Generic-Native`, `TianGong-Native-Stock`, `TianGong-Native`) × 16 stages (`M1 = Codex gpt-6.3-astra`) | 48 | Full frozen `Set B` (`9` clusters / `16` stages / `55` targets); zero Claude CLI |
| **Core** | **Table 1** · 3 Additional Mechanism Contrasts (`TianGong-Tool-Only`, `TianGong-Native-NoScientificFeedback`, `TianGong-Native-Audit`) × 16 stages | 48 | Completes the full `5+1` capability ladder (`6 × 16 = 96` before repeats) |
| **Core** | **Table 2** · `RQ2` Reuse Arms A & C × 7 post-S1 transitions × 3 Core Configs (`Arm B` reuses Table 1) | 42 | Full memory-wiped stage transitions (`state_lineage.json` enforced) |
| **Core** | **Table 2** · `RQ2` `D+/D-` Paired Controlled Error Injection (`2` 3-stage episodes × `2` arms × `2` configs) | 8 | Same-stack paired injection (`EP-08`, `EP-16`) |
| **Core** | **Table 3** · `RQ3` Deterministic / `NoOp` Maintenance Baselines × 5 Maintenance stages | 5 | Main capability ladder reuses Table 1 |
| **Recommended** | **Table 1** · Extra Repetitions (`+2` reps for `R=3` on core contrasts across `9` clusters / `16` stages) | +96 | Cluster bootstrap CIs (`R=3`) |
| **Optional** | Second Model–Harness Stack `M2` (`DSH`) replication on `11`-stage strict-clean subset (`6` clusters × `3` configs × `R=1–3`) & `Gemini CLI` slice | +33–99 | Cross-stack generalization check after `M1` completes cleanly |
| **Zero-Build Supplement** | **Set A 32-item Calibration + `2×2` Frozen Review Study** | **0 stage builds** | Validates Judge calibration (`P0-10`) and cross-family review signal |

## (c) Sequential Critical-Path Wall-Clock (`2×` vs. `4×` Episode Concurrency)

- Frozen `Set B` DAG stage lengths across `9` episodes (`[2, 3, 1, 1, 2, 2, 3, 1, 1]`, sum = `16`, `K_max = 3` sequential floor).
- Exact LPT makespan per full `16`-stage sweep: `16` waves (`1×`), **`8` waves (`2×`)**, **`5` waves (`4×`)**.

*(Historical 12-cluster / 22-stage pre-pivot latency scenario table retired; empirical wall-clock estimates follow `Set A` calibration latency once live `M1 = gpt-6.3-astra` runs complete.)*

## (d) Multi-Role Token & API-Equivalent Cost Scenarios

> **Production vs. Evaluation Cost Accounting Separation**: Production runs (Lead + Author + internal Reviewer + voluntary self-checks) are charged strictly to Efficiency ($E$). Independent scientific evaluation (Programmatic verification helpers + Dual-family Method-Blinded `LLM Judges` + Human Expert Calibration & Blind Audit) is accounted separately below under **Evaluation Cost** per [`SCIENTIFIC_EVALUATION_PROTOCOL.md`](SCIENTIFIC_EVALUATION_PROTOCOL.md).

> **Pre-Freeze Phase-2 Set A Real Pilot (`20` Stage-Executions)**: Prior to unlocking `Set B`, execute `4` core profiles (`Generic-Native`, `TianGong-Native-Stock`, `TianGong-Native-NoScientificFeedback`, `TianGong-Native`) across `5` Set A stages (`EP-27` [1], `EP-02` [3], `EP-22` [1]) = `20` stage runs, then extract `30–50` blinded real candidates via `scripts/run_judge_calibration.py build-real-packet` for dual-expert calibration alongside the `32`-item synthetic stress suite.

| Token Profile | Tokens / Stage (Effective Stack) | `Core` Sweep (`151` stg) | `Recommended R=3` (`247` stg) | Full Range + `M2/M3` (`247–370` stg) API Equiv |
| --- | ---: | ---: | ---: | ---: |
| `economy_180k_tokens_per_stage` | 180,000 | 27.2M (\$108.7) | 44.5M (\$177.8) | \$177.84–\$266.40 |
| `nominal_320k_tokens_per_stage` | 320,000 | 48.3M (\$241.6) | 79.0M (\$395.2) | \$395.20–\$592.00 |
| `heavy_500k_tokens_per_stage` | 500,000 | 75.5M (\$453.0) | 123.5M (\$741.0) | \$741.00–\$1,110.00 |

### Independent Evaluation Cost Ledger (`Table 1` Main Matrix + Calibration)

- **Main `Table 1` Target Deliverables (`55` targets/sweep: `43` primary + `12` diagnostic)**: `6 × 55 = 330` targets (`Core R=1`) to `660` targets (`Recommended` with `R=3` on 3 primary configs = `12 × 55`, before counting `RQ2` transitions, `$D^+/D^-$`, or `RQ3` baseline targets; full `6`-config `R=3` reaches `18 × 55 = 990` targets).
- **Tool-Augmented Dual-Family `LLM Judges` + `~15%` Tie-Breaker (`Judge C`)**:
  - `Judge A` + `Judge B` blinded reviews: `660–1,320` target reviews (`50k–80k` tokens/review incl. full multi-page DB/corpus tool calls).
  - Escalated `Judge C` tie-breaker reviews (~15% disagreement/novel-path): `99–198` reviews.
  - **Total Main `LLM Judge` Volume**: **`759–1,518` reviews** = **`~38.0M–121.4M` evaluation tokens (`\$151.8–\$485.8` at `\$4.0/1M` API)**, tracked strictly outside production $E$.

## (e) Three-Stage Human Expert Calibration & Blind-Audit Budget (Initial Resource Plan)

- **Stage 1 · Pre-Freeze `Set A` Expert Calibration**: `30–50` multi-paradigm & representation-invariance outputs rated blind by human experts on the 4-criterion categorical protocol (with dual-expert overlap for `Human–Human κ`) = **`~20–30` person-hours**.
- **Stage 2 · Formal `Set B` `10%–15%` Stratified Random Blind Audit**: Initial budget auditing `10%–15%` of main Tier-1 target deliverables stratified across `method × task_genre × provisional_verdict` (explicitly covering dual-Judge unanimous `Valid` and unanimous `Invalid` cells to catch shared blind spots & method-conditioned bias) = **`~18–35` person-hours** (`43–85` cases incl. dual-expert overlap).
- **Stage 3 · Disagreement & High-Risk Escalation Adjudication**: Targeted expert resolution of persistent Judge disagreements or high-risk `Propagated Error` / novel topology disputes = **`~6–12` person-hours**.
- **Initial Commitment**: **`~44–77` person-hours** (starting resource plan subject to empirical calibration adjustment; scoped strictly to evaluator calibration & reliability verification, not claimed as a human production benchmark).

## (f) Pre-Registered `Set A` Calibration Cut Triggers (Strict Evaluator Protection Rule)

- **Gate**: Complete `P0-10` Set A `32`-item Judge calibration (`scripts/run_judge_calibration.py run-judges` + dual human expert scoring) AND verify live `Set A` runtime latency before launching full `Set B`.
- **Invariant Budget Protection Rule**: When wall-clock or token limits tighten, **cut optional secondary stacks (`M3`) first $\to$ reduce non-core repeats (`R=3 -> R=1`) second $\to$ NEVER reduce primary `[Page N]` evidence, drop `$D^+/D^-$`, or weaken independent tool-augmented `LLM Judge` / stratified human audit**.
- **Green (`Set A live median stage latency <= 20.0 min` & complete Codex telemetry/quota stability)**: Lock `M1 = Codex (gpt-6.3-astra, xhigh)`, `M2 = DSH (deepseek-v41-1M)`; execute full `5+1` capability ladder across `9` Set B episodes (`16` stages, `R=3`) + `RQ2` Arms `A/C` & `$D^+/D^-$` + `M2` `11`-stage strict-clean slice.
- **Amber (`20.0 min < Set A live median stage latency <= 30.0 min` or Codex quota constrained)**: Prioritize core `5+1` capability contrasts on all `9` clusters (`R=3` on `Generic-Native`, `TianGong-Native-Stock`, `TianGong-Native-NoScientificFeedback`, `TianGong-Native`) + `RQ2`/`RQ3`, trimming optional `M3` slices.
- **Red (`Set A live median stage latency > 30.0 min` or single-stage p90 > 75 min)**: Hard-protect `5+1` capability contrasts + `RQ2` `A/B/C` + `RQ3` while preserving 100% full-corpus & dual-Judge evaluation quality.

## (g) Pre-Freeze Budget Fairness & 7-Layer Configuration Gate

Before any `Set B` run starts, every `Model–Harness Stack × Method` cell MUST freeze and log the following 7 configuration layers into `execution_result.json` & `telemetry.json`:
1. **Model**: exact model ID (`gpt-6.3-astra` with `xhigh` effort for primary `Codex` runs; legacy `gpt-6.2-sol` and `gpt-6.2-astra` retired), and version metadata.
2. **Harness**: CLI name/version (`codex`, `dsh`, `devin`, `gemini`), system prompt / profile, and execution mode.
3. **Orchestration**: explicit subagent switch (`default`, `disabled`, or `explicit_orchestrator` when running secondary scheduling comparisons), role specs, and `max_concurrency`.
4. **Unified Stage Resource Ledger (`StageBudgetEnvelope`, Natural-Completion Mode)**: formal and calibration runs default to **unbounded natural completion** (`max_cumulative_agent_seconds = None`, `max_stage_tokens = None`) with only a **`14400s` (4-hour) anti-deadlock wall-clock safety fuse**, eliminating `timeout // 3` hard-slicing and eliminating divide-by-$N$ parallel worker throttling so every method completes naturally while recording exact empirical wall-clock, cumulative agent-seconds, and parent+subagent tokens into $E$.
5. **Role Routing**: explicit per-role stack (`task_lead`, `author`, `independent_reviewer`); homogeneous runs prohibit cross-pool failover (`allow_cross_pool_failover=False`), while `wb-production` permits only deterministic pre-registered transport failover (never model switching on scientific review rejection).
6. **Layered Cost Accounting**: separately report `actual_billed_usd` (metered API), subscription pool usage, grant API usage, and normalized `api_equivalent_usd`.
7. **Complete Parent + Subagent Telemetry Gate**: `Set A` MUST verify non-zero token accounting across both parent and child/subagent sessions (`require_complete_telemetry=True` marks zero-token CLI runs as `infra_failed` rather than recording `0` tokens).
