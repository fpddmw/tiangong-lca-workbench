# Runner Pipeline Fix Log (ICML 2027 v3.1 Formal Campaign)

Only pure host/pipeline runner bugs discovered prior to formal `--run` execution were patched.
**Zero edits** were made to `evaluate_capsule_v3.py`, `capsules_v3_heldout/*/private/*`,
`workloads_v3/exp4b_historical_evolution/*/private/hidden_eval_cases.json`, or `configs/experiments_v3.json`.

## Logged Patches

1. **`run_campaign_v3.py` (line 159)**
   - **Cause**: `_run_spec_matrix` referenced undefined `FORMAL_OUT` instead of `FORMAL_DIR` (defined at line 21), which raises `NameError` during non-dry `exp1` and `exp3`.
   - **Fix**: Replaced `FORMAL_OUT / exp_key` with `FORMAL_DIR / exp_key`.

2. **`native_bench/live_exp4b_runner.py` (lines 25-100, 194-225)**
   - **Cause**:
     - `v2.artifact(role)` strictly validates LCI graph keys (`nodes` and `deliverables`), crashing `M1_Memory` curator turns and `M1_Memory`/`M2_Instruction` hidden-eval adaptation turns that emit memory records or normalized scenario inputs to `out/submission.json`.
     - `_eval_arm_on_hidden` reused the same role name `f"{arm.lower()}-hidden-eval"` across Round 1 and Round 2, overwriting `stage.roles[name]` and dropping Round 1 metering/close handling, and did not clear stale `out/submission.json` between hidden cases.
   - **Fix**:
     - Added `_json_submission(role)` reading an arbitrary JSON `dict` from `out/submission.json` (returning `None` if absent/invalid).
     - Added `round_idx: int = 1` to `_eval_arm_on_hidden`, renamed the role to `f"{arm.lower()}-hidden-eval-r{round_idx}"`, unlinked `eval_role.out / "submission.json"` (`missing_ok=True`) before each case turn, and passed `round_idx=r_idx` from both `M1_Memory` and `M2_Instruction` branches.

3. **`native_bench/live_exp2_runners.py` (line 139)**
   - **Cause**: `native_bench/v3_methods/specs.json` defines `"recovery_mode": "general_recovery"` for `"B3 + Registry + Recovery"`, whereas `_public_exp2a_view` checked `{"registry_readback", "domain_governed"}`, causing `B3 + Registry + Recovery` to skip journal creation and remote readback reconciliation in `Exp 2A`.
   - **Fix**: Updated the condition to `if recovery_mode in {"general_recovery", "registry_readback", "domain_governed"}:`.

4. **`native_bench/live_exp4b_runner.py` (Fix #4: lines 67-75, 238-295)**
   - **Cause**: First-wave live quality gate on `Exp 4B` caught `AttributeError: module 'exp4b_seed_S1_delivery_markdown' has no attribute 'intake_review'` in `_eval_arm_on_hidden`, because `fn_map` eagerly dereferenced all 6 family entrypoints on a single family's seed module. Additionally, `verdict.json` parsing and `evaluate_overlay_on_hidden` lacked exception guards against malformed LLM outputs, and `sessions` metering was skipped on exceptions.
   - **Fix**: Replaced eager `fn_map` with `getattr(mod, entrypoints[fid])`, added `_safe_eval_hidden` and `try/except` around `verdict.json` parsing, and moved `sessions`/`improvement_cost_usd`/`wall_time_seconds` telemetry collection into `finally:`.

5. **`build_exp2b_scaling.py` (`evaluate_exp2b_run`, lines 288-296)**
   - **Cause**: Checked `got_id == dnid` against hidden private oracle node IDs (which `_deliverable_measurement_view` redacts), causing any renamed valid agent deliverable node to score 0 and violating node-renaming invariance.
   - **Fix**: Verified deliverable match by `(drole, unit)` lookup on `submission_db["nodes"][got_id]` paired with Leontief whole-DB vector equivalence; added renamed-node positive invariance assertion in `main()`.

6. **`native_bench/live_exp2_runners.py` (`_public_exp2a_view` & `run_live_exp2b`)**
   - **Cause**: In `Exp 2A`, non-`P4` baselines lacked raw quantitative targets (`source_evidence.json`) on `post_l1_review_handoff` and `pre_commit_abort`, creating an information asymmetry; in `Exp 2B`, `P4` and `B3 + Registry + Recovery` shared an undifferentiated merge path without Lead governance, programmatic pin/corrupt write fences, L1 review, or integrator resolution.
   - **Fix**: Provided symmetric raw `source_evidence.json` + `reconciliation_receipts` across `Exp 2A` arms; implemented genuine governed pipeline (`lead`, programmatic `single_writer` pin/corrupt filter, `l1-reviewer`, readback journal) vs `integrator` in `Exp 2B`.

7. **`native_bench/live_runner_v3.py` & `run_campaign_v3.py`**
   - **Cause**: `_l2_closure_summary` omitted `reuse_deliverables` in `reuse`/`update` phases; `RoleV3.metering` read `rate_card["cached"]` instead of `"cached_input"`; `run_v3` labeled `DSH` `AdmissionDeferred` as `"failed"` (`sys.exit(1)`) and left stage dirs in `/private/tmp/scm_live_runs_v3/`.
   - **Fix**: Checked phase-appropriate deliverables in `_l2_closure_summary`, fixed `cached_input` key lookup, mapped `AdmissionDeferred` to `"deferred"` (handled cleanly by `run_campaign_v3.py`), and cleaned `stage_root` in `finally:`.

8. **`native_bench/live_exp4b_runner.py`**
   - **Cause**: Removed orphaned dead lines after `_eval_arm_on_hidden`; skipped wasted `eval_role.turn()` calls on immutable external parser families `S3–S6`; emitted `in/base_module.py` as plain Python source instead of wrapped JSON.

---

## Independent Multi-Turn Code & Fairness Audit Remediations (Turns 1–5 -> `CLEAR`)

All pre-launch pipeline, evaluator, and workload defects surfaced by Independent Codex Auditor (`01a23bc8-e265-7ae0-935a-a33a5696c03e`, Turns 1–4) were fixed and hardened by Codex Implementer (`01a23c56-60f5-7652-95a5-9d4175d6c92a`, `scm-v31-codex-implementer`), and verified **`CLEAR (0 P0/P1/P2)`** with zero paid formal `--run` cells executed prior to freeze:

1. **Filesystem & Transport Quarantine (`P0-1`, `P0-2`)**:
   - Quarantined unconfined `AGY_Gemini` and `AGY_Opus` (`"agy_formal_enabled": false` in `configs/experiments_v3.json`), restricting formal `Exp 3` to `56` Seatbelt-confined `Codex` + `DSH` + `Native_Codex` runs (`410` total active Seatbelt-confined formal live runs: `Exp 1=144, Exp 2A=144, Exp 2B=36, Exp 3=56, Exp 4B=30`).
   - Pinned `(st_dev, st_ino)` + `O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC` descriptors for `role.cwd` and `role.out` at `Role.__init__` time (`native_bench/live_runner.py`), hardened `read_confined_regular_bytes` / `read_role_out_bytes` (`build_exp4b_evolution.py`, `native_bench/live_exp4b_runner.py`) and `v2.artifact` (`native_bench/live_runner_v2.py`), and enforced deny-by-default Seatbelt execution (`-I -B`, different PID, timeout, `<=1MB` intake) in `Exp 4B`.
2. **Gate Order, Full-Graph Readback, & Exact-Once Recovery (`P1-6`, `P1-7`, `P1-8`)**:
   - `Exp 1/3` (`native_bench/live_runner_v3.py`) validates full-graph canonical digest across write-then-readback, handles malformed readback reads cleanly (`mark_unknown`), holds publication/lifecycle advance on L2 or readback failure, and distinguishes `missing_admissible_prior`, `executed_cold_recovery`, and `skipped_due_to_missing_prior`.
   - `Exp 2A` (`native_bench/live_exp2_runners.py`) validates whole-graph closure on both submission and disk state, applies intent-scoped remote updates on recovery, and requires strict `committed_ops == 1 and total_committed_ops == 1`.
   - `Exp 2B` (`build_exp2b_scaling.py`, `native_bench/live_exp2_runners.py`) reconciles wave-to-wave full-graph state against `ControlLedger` journal digests and enforces typed unit conversions (`convert_lci_unit`) on inventory channels.
3. **Resumability, Metering, & Token/Subprocess Bounds (`P1-1`, `P1-2`, `P1-11`, `P2-1`, `P2-2`)**:
   - `_attested_payload` + `_validate_readiness_artifact` (`run_campaign_v3.py`) verify `artifact_sha256`, canonical JSON equality, and `Exp 4 / 4A / 4C` count/partition invariants.
   - Unified `check_resume_receipt`, finite `opt_nonneg_float`, `sum_known_costs`, and `_valid_receipt_costs` (`native_bench/control_state.py`) prevent `1e309`/`NaN`/`10**400` crashes and preserve cumulative retry + `Exp 4B` activity-separated cost attribution.
   - `Condition(lock)` pre-release token reservation (`native_bench/live_runner_v3.py`) and multiplexed non-blocking `stdin`/`stdout`/`stderr` deadlines in `_dsh_once` (`native_bench/live_runner.py`) enforce hard runtime caps cleanly.
4. **Retrospective & Evolution Rigor (`P1-10`, `P1-12`, `P2-5`, `P3-2`)**:
   - Read-only double-read converged WAL snapshots (`snapshot_sqlite_ro`) replace URI `mode=ro`; `Exp 4A/4C` enforce within-cohort pre/post cutoffs, strict `#PR/#issue` linkage, and zero fabricated labels on unadjudicated failed rows; `Exp 4B` scores `round1_retention_eval` vs `round2_adaptation_eval` strictly across `S1–S6`.
5. **Verified Readiness Sign-Off**: `62/62` unit/regression tests (`test_v2_validity.py`, `test_v3_validity.py`, `test_v31_e2e_mock_pipeline.py`), `--preflight`, and `--exp all --run --dry` (`410/410`) all exited `0` prior to formal launch.

---

## Live Campaign Fix #9 (Discovered in Stage 2b `Exp 2B` First-Wave `P4_serial` Check)

9. **`native_bench/live_exp2_runners.py` (Fix #9: lines 875–882, `run_live_exp2b` `l1-reviewer`)**
   - **Cause**: All `4/4` `P4_serial` cells (`K4, K12, K24, K48`) failed with `ValueError("Submission must contain nodes and deliverables objects")` at `v2.artifact(reviewer)` because the `Exp 2B` `l1-reviewer` prompt did not specify the required `{"nodes": ..., "deliverables": ...}` top-level schema for `out/submission.json`, causing the reviewer LLM to emit a review-verdict JSON instead of the verified full graph.
   - **Fix**: Explicitly specified the required `{'nodes': {...}, 'deliverables': {...}}` graph JSON schema in `reviewer.turn(...)` and wrapped `v2.artifact(reviewer)` in `try ... except ValueError: rev_db = None` so the intended `missing_artifact` fallback executes without aborting the multi-wave run. Zero edits to evaluators, workloads, or `configs/experiments_v3.json`.

---

## Live Campaign Fix #10 (Discovered in Stage 3 `Exp 1` at `H2__B3__A__Codex__seed1`)

10. **`native_bench/offline_lca_cli.py` (Fix #10: lines 30–37, `atomically` & `_json_default`)**
    - **Cause**: `evaluate_capsule_v3.score_static_v3` returned `numpy.bool_` (`np.True_`) in `demand_pass` and `slots` (from comparing `numpy.float64` against `float`), causing `json.dumps` inside `atomically()` to raise `TypeError: Object of type bool is not JSON serializable` at `live_runner_v3.py:808,838`.
    - **Fix**: Added `_json_default(obj)` converting `numpy` scalar values via `.item()` while preserving `allow_nan=False` and leaving `evaluate_capsule_v3.py` and `live_runner_v3.py` untouched (zero evaluator edits and zero `runner_hash`/`eval_hash` invalidation of completed `Exp 1` cells).

---

## Live Campaign Fix #11 (Discovered in Stage 4 `Exp 3` `DSH` Slice)

11. **`native_bench/live_runner_v2.py` (Fix #11: lines 92–93, `Role.argv`)**
    - **Cause**: All `24/24` `DSH` runs failed in `0.56s` with `DSH did not report one opening and terminal event` because `Role.argv()` injected `["--max-parallel-workers", "1"]`, which the installed `dsh --profile headless` binary rejects (`{"type":"error","message":"unknown option '--max-parallel-workers'"}`).
    - **Fix**: Removed the unsupported `--max-parallel-workers 1` injection for `DSH` in `native_bench/live_runner_v2.py` (leaving `live_runner_v3.py` and `evaluate_capsule_v3.py` untouched so all `31` already-completed `Codex` and `Native_Codex` cells in `Exp 3` remain cached under `--resume`).

---

## Live Campaign Fix #12 (Discovered in Stage 4 `Exp 3` `DSH` First-Wave Timeout)

12. **`native_bench/live_runner_v2.py` (Fix #12: `Role.__init__`)**
    - **Cause**: Both `H1__B2+__A__DSH` and `H2__B2+__A__DSH` ran cleanly under `seatbelt_v3` with full token metering (`~216k` input, `83,356` output tokens, `\$0.111`), then hit `timed out after 420 seconds` because `RoleV3` passed `timeout=420` (7 min) instead of `host.Role`'s original `timeout=900` (15 min), cutting off `deepseek-v41-1M` mid-generation.
    - **Fix**: Restored `timeout = 900` for `host == "DSH"` when `timeout == 420` in `native_bench/live_runner_v2.py:Role.__init__` (leaving `live_runner_v3.py` and `evaluate_capsule_v3.py` untouched so all `32/32` completed `Codex` and `Native_Codex` cells in `Exp 3` remain cached).

---

## Live Campaign Fix #13 (Exp 3 DSH Cell-Level Parallelism Once External DSH Cleared)

13. **`run_campaign_v3.py` (Fix #13: `--workers N` via `ProcessPoolExecutor`, `_run_one_spec_cell`)**
    - **Cause**: Once external `htam` `DSH` occupancy cleared (`external_dsh_count() == 0`), sequential single-process execution in `_run_spec_matrix` ran only 1 `DSH` cell at a time (~20 min/cell for 22 remaining cells).
    - **Fix**: Added opt-in cell-level process parallelism (`--workers N`, default `1`) to `run_campaign_v3.py` using `_run_one_spec_cell` + per-cell `_cell_lock` + deterministic order preservation in `campaign_index.json`. Zero edits to `live_runner_v3.py`, evaluators, workloads, or `configs/experiments_v3.json`.

---

## Live Campaign Fix #14 (Exp 3 DSH Coupled Capsules Wall Timeout & Polite Stream-Idle Timeout)

14. **`native_bench/live_runner_v2.py` (`Role.__init__`) & `native_bench/live_runner.py` (`_dsh_once` `idle_limit`)**
    - **Cause**: Under `--workers 5` in `task-1016`, `7/24` `DSH` cells completed (including `H7__P4`), `1` cell hit `DSH transport contention or provider rate limit` (`deferred`), `9` cells hit the `900s` turn wall timeout, and `7` cells hit `DSH step stream idle` due to `polite_dsh` forcing `idle_limit = 300` (5 min) during deep `deepseek-v41-1M` reasoning pauses.
    - **Fix**: Increased `DSH` turn wall timeout from `900s` to `1800s` in `live_runner_v2.py` (`timeout == 420 -> 1800`) and increased `polite_dsh` `idle_limit` from `300s` to `900s` in `live_runner.py`, paired with moderate `--workers 3` concurrency. Zero edits to `live_runner_v3.py`, evaluators, workloads, or `configs/experiments_v3.json` (preserving all `39` already-completed `Exp 3` cells).

## ICML 2027 v3.2 supplement, 2026-12-05

- The external matrix adds 24 lifecycle cells and 24 Exp2A continuity cells in independent output directories. It uses the frozen v3 judges, Codex `gpt-6.2-sol`, staged public evidence, the public checker, and the v3 Seatbelt policy.
- SDAI-institute/LCA-Skills is checked out detached at `f2ee22a9c295ffefc86de8bee7de4eea0a6b51c4`. The runner reads the committed scope, inventory, review, supporting references, and G0–G5 workflow instructions from that commit.
- iamZhihanZhang/AI-Agents-for-LCA is checked out detached at `c14e3a698ea17bea17985af5905583b7653e21f4`. The adapter follows schema design, stakeholder evidence extraction, and independent expert critique over the local evidence pool through the same Codex host. The preprint is dated 2025 and the [Nature Electronics version](https://www.nature.com/articles/s41928-026-01653-w) was published in 2026.
- The local `.venv_v32` uses CPython `3.12.16`, `langgraph==1.2.25`, `langgraph-checkpoint==4.3.2`, `langgraph-checkpoint-sqlite==3.1.3`, and `numpy==2.5.5`. The 42-package version lock is `requirements-v32.lock`. The official `StateGraph` and `SqliteSaver` resume the validator after reopening the checkpoint database. For ack-lost and mid-batch fixtures, a remote side effect precedes the missing workflow acknowledgement. The frozen Exp2A grader observes the repeated committed operation after replay.
- `P4_Tiered` reuses the frozen P4 scheduling and gates. The installed Codex CLI configuration interface accepts `-c model_reasoning_effort="low"`, and the local `gpt-6.2-sol` model catalog advertises both `low` and `xhigh`. The two workers use CLI configuration and the explicit `turn/start.effort="low"` parameter. Lead, L1 review, and L2 repair use `xhigh`. The provider payload was checked offline.
- AGY has a separate 24-cell matrix, recursive transcript checks, and a Plan→Execute on-disk smoke gate. The offline smoke uses a fixture transport and a real Seatbelt-confined writer. Real AGY is gated on an isolated ConversationService transport with its own transcript locator. The installed desktop ConversationService supplies no host-enforced filesystem boundary. Real AGY smoke and formal measurements remain pending.
- The six v3.1 M3 cells were copied byte-for-byte into `exp4b_m3_v31_archive/`. M3 records a read-only verifier's initial verdict, at most one revision and second verdict per workload round, and the public regression gate and full costs. The 24 other Exp4B arms still match their original run fingerprints. The frozen non-M3 runner hash is `b02e6f07a344e30d54fb68e94ee1db2693570d78996e39c10471cb7cad306e6b`.
- Aggregation reads per-cell receipts and reports v3.1 coverage alongside the new formal directories. Matched observations and frozen reference channels provide MAPE, median absolute relative error, and symmetric Within-2x. Fixed slots provide recall, and slot F1 requires observed false-positive counts. Fault vectors, Leontief closure, active updates, and pinned preservation retain their explicit eligibility. Missing measurements remain `N/A`. Bootstrap uses 10,000 draws with seed 2027 and pairs only identical experimental units.

### Offline verification

- `python3 -m unittest discover -s . -p "test_*.py"` passed 71 tests with exit 0.
- `python3 run_v32_external.py --exp all --run --dry --workers 4` checked 24 Exp1 and 24 Exp2A cells with exit 0. The H1 checkpoint sample contains five checkpoints for each of build, reuse and update.
- `python3 run_v32_agy_tiered.py --run --dry` checked 12 Gemini, 12 Opus and 6 P4_Tiered cells with exit 0. A later dry resume reused all 78 supplemental receipts across both runners without rewriting them.
- `python3 run_v32_agy_tiered.py --smoke-write --dry` checked a Plan→Execute transition through idle, a sandboxed JSON write, and archive telemetry with exit 0.
- `python3 run_campaign_v3.py --exp exp4b --run --dry` checked 30 cells including all six M3 cells with exit 0.
- `python3 aggregate_v31_campaign.py` generated the tables and supplementary report with exit 0. The v3.1 Exp3 receipts show 46 completed, 5 deferred, and 5 failed cells. The DSH slice accounts for 14 completed, 5 deferred, and 5 failed cells.
- All 527 protected-file and original formal-receipt SHA-256 digests matched the pre-edit snapshot. The six archived M3 directories matched their original file contents. Paid formal cells launched during verification totaled zero.

---

## Live Campaign Fix #15 (AGY Headless ConversationService Protocol — Out-of-Workspace `write_file` Stall)

15. **`run_v32_agy_tiered.py` & `native_bench/agy_driver.py`**
    - **Cause**: Live `AGY_Gemini` `--smoke-write` (`task-1242`) proved `gemini-4-neon-high` exited Step 0 cleanly and called `write_file` at `step_index=1` targeting `.v32-cache/stages/.../out/submission.json`, where Antigravity IDE paused indefinitely in `RUN_STATE_RUNNING` awaiting interactive UI permission for out-of-workspace file writes.
    - **Fix**: Added compact `step_index>=1` timeout diagnostics in `agy_driver.py` and implemented a headless inline-evidence + fenced JSON response path (`_inline_stage_context` + `_extract_json_submission`) in `run_v32_agy_tiered.py` for unconfined `ConversationService` roles (`allow_unconfined_agy_transport=True`), keeping `inspect_transcript()`, subagent allowance for `Native_AGY_*`, strict token metering, and `archived=True` intact while leaving `live_runner_v3.py`, `evaluate_capsule_v3.py`, and existing dry/isolated fixtures untouched.

## Live Campaign Fix #16 — Restore AGY inline evidence and preserve Tiered receipts

- The headless AGY launcher recursively inlines complete staged public and inbox text, non-reviewer registry JSON, and the full public checker and unit conversion source. Context admission excludes private paths, Python caches, and symlinks and uses confined reads. The limits are 60,000 bytes per file and 180,000 characters for the complete context. Limit violations stop the cell before dispatch.
- The frozen stage flattens the selected phase under `phase_evidence/`. The prompt retains the actual staged paths and records the capsule source paths, including `phase_evidence/update/...` for update material. Both native AGY prompts request schema, input-unit, deliverable, and boundary checks. Native subagent delegation remains available within the existing tool restrictions.
- `--cell-filter` selects keys by substring and `--workers` sets matrix concurrency. Only an unfiltered `--exp all` publishes the full campaign index. The six historical Tiered fingerprints are bound to the sealed capsule manifests and the released method config. Formal selection reads those receipts without locking or rerunning the cells. The AGY launcher owns this scheduling so the external baselines retain their shared-runner fingerprint.
- Offline verification passed 75 discovered tests, the smoke-write fixture, and all 30 matrix dry checks, each with exit 0. A single-cell filter and a two-worker 12-cell Gemini filter preserved the full index contents and modification time. An offline `--exp all --resume` exercise reused all six copied Tiered receipts byte for byte. All 620 protected paths matched their pre-fix SHA-256 and modification time. Paid formal launches totaled zero.

## Live Campaign Fix #17 — LangGraph baseline fairness

- Exp1's supervisor now generates the two assignments from staged public evidence. Both branch packets pass through the official SQLite checkpoint as emitted. The resumed validator owns conflict resolution, graph assembly, protected-route handling, and the public checker invocation inside Seatbelt.
- Exp2A resumes `commit_or_recover` from an official SQLite checkpoint. The recovery agent sees the currently observed remote nodes and deliverable bindings after a spoiler check and selects `skip_already_committed` or `upsert`. The stated target is the only row the agent's upsert can mutate, and its submitted body is the payload. The workload's independent stale writer exercises the same unlocked API. After execution, an observer translates the initial committed state and actual writes/readbacks into the format of the frozen grader. No observer state is available to the graph or controls execution.
- `--arm` filters cells without replacing the full campaign index. The original receipt provenance recomputes all 16 Skills and Handoff fingerprints, and formal selection reuses these receipts read-only. The H8 Skills brief contained a 62-character transcription. Its unchanged formal receipt and recomputed SHA-256 agree on `d0fcbe77a2a2878a30e7c5c172cfa59309d4dbb8f02e5e0895ea6b16d9f672d1`.
- Verified 78 discovered tests, the filtered dry matrix of 8 Exp1 and 24 Exp2A LangGraph cells, and the full 24-cell Exp1 dry check, each with exit 0. Both full dry indexes matched their pre-filter bytes and modification time. All 32 LangGraph dry cells reopened real SQLite checkpoints. All 291 snapshotted protected paths matched, including the existing 8 + 24 LangGraph archive and 16 formal Skills/Handoff receipts. Paid formal launches totaled zero.

## Live Campaign Fix #18 — AGY transcript audit, released receipts and core tables

- The audit links Antigravity creation and sender rows to delegation calls, recursively audits child transcripts, and restricts inter-agent messaging and management to known conversation IDs. Idle sessions with zero model turns receive an explicit error.
- Formal dispatch validates and reuses the 12 released Fix #16 AGY receipts and six Tiered receipts read-only. `--exp all --reconcile-index` builds the formal index from disk, including failed and missing cells, without dispatch. Dry checks use their separate output tree.
- The empirical tables organize the frozen evidence into three blocks and D1–D7, with matched capsule statistics, observed cost and token coverage, H_maint as the primary maintenance metric, and operational side-tracks retained in JSON.

## Live Campaign Fix #19 — Wait for AGY child replies before archiving

- The driver polls discovered child conversations when an idle parent has delegated. It waits for the parent model turn after the child wakeup and clears pre-wakeup text when no reply text has arrived. Idle grace is 15 polls for incomplete child metering and 10 for a pending parent reply. An incomplete round-trip fails closed. A zero-turn abort requires five consecutive idle polls.
- Offline verification passed 89 discovered tests and all 30 AGY/Tiered dry cells, each with exit 0. All 18 released receipts and the launcher containing both release maps matched their original SHA-256 and modification times. Paid launches totaled zero.
