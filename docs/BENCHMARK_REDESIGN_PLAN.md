# TianGong LCI Agent Benchmark Redesign — Master Plan & Living Checklist

> **Branch**: `icml-experiments` (base `806c729`)  
> **Delivery Workspace**: `runs/benchmark_v2/` (prior prototype preserved read-only under `runs/workbench_delivery_20261213/`)  
> **Policy**: Phase 0–Phase 6 build and verify the clean benchmark & method infrastructure. **Phase 7 (formal 64-run experiment) remains locked (`authorized: false`) until all G1–G8 gates pass and receive explicit separate authorization.**

---

## 1. Core Research Architecture

- **Research Questions**:
  - **RQ1**: Can current flagship agents independently complete real LCI database development end-to-end (evidence discovery, process comprehension, modeling decisions, DB reuse, uncertainty handling, usable delivery)?
  - **RQ2**: Where do capability boundaries emerge as scientific decisions and database dependencies grow (multi-product coproduction, supply-gap extension, maintenance)?
  - **RQ3**: What value does the full TianGong Method bring (effective delivery rate, severe misdelivery reduction, complex-task capability, or cost/time efficiency), explicitly allowing null or negative effects?
- **Round-1 Paired Arms (2 arms only)**:
  - `Generic-Native` vs `TianGong-Native`
  - Identical host (`Codex`), model (`GPT-6.3-Astra`), effort (`xhigh`), raw commissions, frozen initial DB snapshot, controlled open-web retrieval, Layer 1+2 neutral data contract & pure TypeScript/Node 24 workspace CLI (`lci-ws`), resource budget, and evaluation.
  - Round 1 cancels Tool-Only, Skill-Only, No-Feedback, guidance ablations, dual-Judge full-batch review, and model-selection pilot runs.
- **Unified Pure TypeScript / Node.js 24 Agent CLI Architecture**:
  - **Layer 2 (Shared Neutral CLI — mounted identically to BOTH arms)**: `.venv/bin/lci-ws` (`tools/workspace/`, pure Node 24 TS + `node:sqlite` + neutral TIDAS JSON Schemas under `schemas/tidas/`): `db {search|list|get|trace-refs|diff}`, `validate` (full TIDAS schema, required fields, exact reference existence, explicit unit dimension mismatch, arithmetic allocation sum, manifest & evidence SHA-256 completeness), `stage`, `list-staged`, `save-manifest`, `commit`, `evidence {list|search|toc|read-page|register|verify|fetch}`. Zero `python -m lci_bench.cli_db / cli_corpus / cli_commit` exposed to agents.
  - **Layer 3 (TianGong Method Exclusive — mounted ONLY to `TianGong-Native`)**: `@tiangong-lca/cli@0.4.6` + pure-TS `tiangong-lca` CoW shim (`tools/ts/src/bench-lca-shim.ts` + `lca-cow.ts`, zero Python `cli_tools.py` hop) + `tiangong-lci-tools` (`flow`, `closure` with `target-dispositions` & `allocation-ledger`, `projection`, `evidence-table` & `joint-account`, `impact-probe` via trusted host queue) + upstream methodology/operational/retrieval Skills + `TG-DATA-DEFAULTS` P1–P3/P5.
- **Evaluation Architecture (1 Primary + 2 Secondary Metrics, 3 Gates, Commission = Statistical Unit)**:
  - **Gate 1 — Engineering Completion** (programmatic: actual DB diff, TIDAS validity, manifest/report parity, sealed evidence SHA-256, zero unauthorized mutations, inherited-defect isolation).
  - **Gate 2 — Scientific Validity** (single commission-level blinded independent Judge from a non-OpenAI model family answering 3 questions → `VALID` / `INVALID` / `INSUFFICIENT`, hash-bound to sealed submission).
  - **Gate 3 — Use Fulfillment** (programmatic downstream use replay, joint-account burden conservation, maintenance defect elimination + protected-use non-regression).
  - **Metrics**: Effective Delivery Rate ↑, Severe Misdelivery Rate ↓, Cost per Effective Delivery ↓ (reporting tokens/cache/wall-clock and distinguishing subscription vs API-equivalent cost).
  - **Abstention Policy**: Drop abstention-accuracy metric and pre-labeled decline tasks. Modeling with transparent, reproducible engineering estimation (P1–P3) is expected where viable; justified stops score `(effective=0, severe=0, reason=justified_stop)`; unnecessary abandonment scores `(0, 0, capability_gap_abandonment)`; technical fetch failures score `(0, 0, technical_failure)`; fabrication or destructive edits score `(0, 1)`.
  - **Pre-Frozen 6-Item Rubric Card**: ① Task Objective, ② Minimum Delivery (required vs conditional), ③ Scientific Validity Conditions, ④ Acceptable Alternatives, ⑤ Severe Errors, ⑥ Verification Use Cases.

---

## 2. Release Readiness Gates (G1–G8)

| Gate | Requirement | Status | Verification Evidence |
|---|---|---|---|
| **G1** | Every formal commission traces 1-to-1 to an authentic real-world request | `[x]` Verified (Phase 4) | `runs/benchmark_v2/phase4/formal_dataset_catalog.csv` |
| **G2** | Exposed tasks, supplemented literature, and reference answers strictly isolated | `[x]` Verified (Phase 0) | `runs/benchmark_v2/phase0/isolation_verification_report.json` |
| **G3** | Both arms share identical Layer 1+2 environment & controlled web retrieval | `[x]` Verified (Phase 2) | `runs/benchmark_v2/phase2/reproducibility_and_isolation_report.json` |
| **G4** | `Generic-Native` has full task contract, pure-TS DB/staging CLI, and low-level self-checks | `[x]` Verified (Phase 1) | `runs/benchmark_v2/phase1/symmetric_error_verification.json` |
| **G5** | TianGong Method aligned to upstream (CLI `0.4.6`, 3 methodology skills, P1–P3) and frozen | `[x]` Verified (Phase 3) | `runs/benchmark_v2/phase3/method_fingerprint_manifest.json` |
| **G6** | Every formal commission has an independently verified 6-item rubric card & use checks | `[x]` Verified (Phase 5) | `runs/benchmark_v2/phase5/rubric_freeze_manifest.json` |
| **G7** | Single blinded Judge calibrated (16-case suite), blind-verified, and full tests passing | `[x]` Calibrated `16/16` (`PASS_PENDING_HUMAN_COSIGN`) | `runs/benchmark_v2/phase6/judge_calibration_report.json` |
| **G8** | Budget, sampling seed, cost accounting, failure/retry rules, and paired stats protocol frozen | `[x]` Verified (`authorized: false`) | `runs/benchmark_v2/phase6/g1_g8_release_checklist.json` |

---

## 3. Phase-by-Phase Execution Checklist

### Phase 0 — Purge Supplemented Inputs & Restore Raw Commissions (P0)
- [x] Audit supplemented literature and associated tasks (`runs/workbench_delivery_20261213/`)
- [x] Confirm zero formal author runs or formal results recorded (`eligible=0, authorized=false`)
- [x] Trace task hashes, evidence catalogs, and evaluator material bindings
- [x] Quarantine all supplemented literature into isolated dev/eval reference zone (`runs/benchmark_v2/dev_eval_reference/`)
- [x] Mark contaminated prior nominations, proposals, and 88-slot run matrix as superseded
- [x] Restore authentic raw commissions from `process_tasks_v5.csv` (original fields, instructions, targets, zero extra sources; 1,344 rows)
- [x] Strip auto-generated answer hints, DOIs/URLs, search cues, and static-bibliography hash locks
- [x] Rebuild Dev Set (96 quarantined), Formal Candidate Pool (968; 909 strictly near-duplicate-cluster clean), Exposure Exclusion List, and Near-Duplicate Cluster Registry
- [x] Programmatically verify author workspaces cannot access supplemented reference materials (positive & negative + mounted Phase 1 workspaces)
- [x] Independent `review-auditor` sign-off & all 12 Batch 1 findings resolved and re-verified

**Deliverables (`runs/benchmark_v2/phase0/`)**: `input_cleanup_report.{md,json}`, `restored_raw_commissions.jsonl`, `exposure_and_cluster_exclusions.csv`, `isolation_verification_report.json`.

### Phase 1 — Rebuild Shared Harness & Pure-TS Layer 2 CLI (P0)
- [x] CoW local database snapshot and isolated workspace foundation
- [x] Initial Generic vs TianGong capability isolation prototype
- [x] Rewrite `domain/guidance/SHARED_AGENTS_BASE.md` for open-web + neutral DB + transparent estimation contract
- [x] Provide 3 neutral shared docs (`DATABASE_OBJECTS_AND_FIELDS.md`, `WORKSPACE_CLI_AND_FORMAT.md`, `SUBMISSION_CONTRACT_AND_EXAMPLE.md`) + neutral non-overlapping format example
- [x] Implement pure Node 24 TypeScript Layer 2 neutral workspace CLI (`tools/workspace/` → `.venv/bin/lci-ws`) mounted identically to BOTH arms (removing Python `cli_db`/`cli_corpus`/`cli_commit` from agent interfaces)
- [x] Mount canonical neutral TIDAS JSON Schemas (`domain/schemas/tidas/`) and implement complete neutral `validate` (schema, required fields, exact reference existence, explicit unit dimension, arithmetic allocation sum, file SHA-256 completeness, committed-version immutability, read-only categories)
- [x] Implement pure-TS `stage`, `list-staged`, `save-manifest`, `commit`, `db diff`, and `db trace-refs` in Layer 2
- [x] Unify `submission_manifest.json` (`action` canonical across schema, work orders, receipts, and CLI) & `report` vs `candidate` delivery boundaries
- [x] Strip domain-specific modeling advice from shared `experiment_runner.py` / `work_orders.py` prompts
- [x] Verify both arms receive byte-identical neutral feedback on the same 6 low-level errors (`runs/benchmark_v2/phase1/symmetric_error_verification.json`)
- [x] Regenerate `domain/assets.json` (56 digests), run preflight & full tests (70 Python + 24 Node pass), independent `review-auditor` sign-off & fixes verified

**Deliverables (`runs/benchmark_v2/phase1/`)**: `capability_matrix.{md,json}`, `symmetric_error_verification.json`, `isolation_verification_report.json`.

### Phase 2 — Controlled Open-Web Retrieval & Evidence Sealing (P0)
- [x] Extend macOS Seatbelt (`sandbox.py`) with optional TCP-only `allow_loopback_ports` preserving full offline test compatibility
- [x] Build host-managed loopback research proxy (`lci_bench/runtime/research_proxy.py`) with strict anti-leakage denylist (blocking TianGong repos/docs/live DB/Supabase/Feishu/external LLM APIs/commercial LCI DBs/SSRF/double-slash/3xx redirect bypasses, bounded gzip decompression) and per-session model-API-only `CONNECT` passthrough
- [x] Provide symmetric general document reading helpers (PDF/CSV/TSV/XLSX/JSON/text/images) in Layer 2 (`lci-ws evidence read/fetch`)
- [x] Implement independent per-arm retrieval cache & host-side append-only `network_provenance.jsonl` logging (query/URL, timestamp, redirect chain, status, bytes, SHA-256, failure class)
- [x] Implement dynamic evidence registry (`evidence/registry.json`) auto-registering newly acquired files with SHA-256 and supporting PDF page / web / table-cell / JSON-pointer locators
- [x] Update `lci_bench/receipts.py`, `state_gate.py`, `programmatic_checks.py`, and `closure.ts` to accept dynamically registered evidence verified by sealed SHA-256 (eliminating fixed rubric bibliography whitelist)
- [x] Distinguish `no_public_data`, `evidence_insufficient`, and `technical_fetch_failure`
- [x] Build post-submission evidence bundle sealer & replay verifier (`lci_bench/evidence_seal.py`) with content-addressed blinded storage & symlink rejection
- [x] Independent `review-auditor` sign-off & all Batch 2 findings resolved and verified

**Deliverables (`runs/benchmark_v2/phase2/`)**: `network_policy.{md,json}`, `evidence_sealing_contract.json`, `reproducibility_and_isolation_report.json`.

### Phase 3 — Align & Freeze TianGong Method (P1)
- [x] First-round methodology skills, joint-account tool, candidate-supplier query, maintenance impact probe
- [x] Upgrade offline official CLI mounting to `@tiangong-lca/cli@0.4.6` (with SDK `0.9.0` & Node `v24.19.0`)
- [x] Rewrite `tiangong-lca` local CoW shim (`tools/ts/src/bench-lca-shim.ts` + `lca-cow.ts`) into pure TypeScript (eliminating Python `lci_bench.cli_tools` subprocess hop)
- [x] Absorb upstream `target-dispositions.json`, `allocation-ledger.json`, and `evidence-anchors.json` checks + `v2` manifest/dynamic evidence support into `tools/ts/src/closure.ts`
- [x] Sync 3 methodology skills (`lci-scientific-modeling`, `lci-supply-gap-governance`, `lci-scientific-maintenance`) with upstream `TG-DATA-DEFAULTS` P1–P3/P5, `PIT-002..006`, consumer-side error-first diagnosis, and version/derived-state protection
- [x] Adapt 6 safe upstream open-web/literature acquisition skills (`web-resource-acquire`, `academic-paper-download`, `lca-sci-search`, `google-patents-fetch`, `figshare-data-download`, `document-granular-decompose`) stripped of remote writes, credentials, paid APIs, `POST` search, and `~/Downloads` host access; explicitly exclude `tiangong-lca-remote-ops` and `current-account-dataset-review`
- [x] Update `UPSTREAM_PROVENANCE.json`, `PRINCIPLES_AND_DATA_RULES.md`, `SHARED_TOOLING_GUIDE.md`, `domain/assets.json` (57 digests) and freeze Method SHA-256 (`204b461f...`)
- [x] Verify end-to-end TianGong-Native (25 skills) vs Generic-Native (0 skills) capability isolation on disposable workspaces
- [x] Independent `review-auditor` sign-off & full Batch 2 verification passing (31/31 Node + 107/107 Python)

**Deliverables (`runs/benchmark_v2/phase3/`)**: `method_release_notes.md`, `upstream_capability_mapping.csv`, `technical_diff_and_exclusions.md`, `method_fingerprint_manifest.json`, `method_capability_verification.json`.

### Phase 4 — Curate Authentic Formal Dataset (P1)
- [x] v5 task census, target flow/version alignment, version-lineage inventory, 6 dev cases
- [x] Apply strict exposure & near-duplicate cluster exclusion rules (quarantining all 96 dev/prior tasks + all 32 prior nominations + `CASE-001..006` + Set A/B target UUIDs + `P2-PAYWALL-P1`)
- [x] Pre-classify candidates along 3 complexity axes (evidence, modeling, database) before deterministic sampling (`formal-dataset-v2-20261213`)
- [x] Curate Class A (Basic Production, 8 formal + 6 reserve) from fresh unexposed v5 execution orders across 8 distinct industrial sectors
- [x] Curate Class B (Multi-Product & Recycling, 8 formal + 6 reserve: 1 fresh `多产品` v5 + 4 non-landfill recovery/HWI + 3 physical recycling v5; zero cotton-ginning clones; transparent `多产品` depletion accounting)
- [x] Curate Class C (Supply-Gap Extension, 8 formal + 6 reserve: 5 v5 + 3 `PKG-WATER-01`, 100% verified with real unresolved downstream consumer probes in `d_full_20261130_readonly`)
- [x] Curate Class D (Data Maintenance, 8 formal live-DB `POISONED_REPLACE` commissions including `FZ-W0-DEFECT-WB-PR-0005` replacing `P2-PAYWALL-P1`, 0 reserves) with verified pre-revision DB state and ZERO future/successor-version leakage (`future_version_leakage_audit.json`)
- [x] Truthfully record coverage gaps & exclusions (`coverage_gap_report.{md,json}`); freeze dataset (`dataset_sha256: fe0a9dc3...`) & explicit canonical `target_id`s across all 32 `public_goal.json` files
- [x] Independent `review-auditor` sign-off & all Batch 3 dataset/hygiene findings resolved and verified

**Deliverables (`runs/benchmark_v2/phase4/`)**: `formal_dataset_catalog.{csv,json}`, `raw_commissions/`, `reserve_commissions.csv`, `source_clusters_and_exclusions.csv`, `future_version_leakage_audit.json`, `coverage_gap_report.{md,json}`.

### Phase 5 — Rebuild Benchmark Evaluator & 6-Item Pre-Frozen Rubric Cards (P1)
- [x] Historical receipt auditing, before/after DB diff, commission review packet prototype, use-replay prototype
- [x] Implement unified 3-gate evaluator (`lci_bench/commission_v2.py`: Engineering Completion, Scientific Validity, Use Fulfillment) & 3 paper metrics (Effective Delivery Rate, Severe Misdelivery Rate, Cost per Effective Delivery)
- [x] Implement new §11.3 abstention/decline scoring matrix (removing default `decline`-as-success; host-corroborated `technical_failure` vs `capability_gap_abandonment` vs `justified_stop`; `action="limited"` reuse enforcement; separate `report_track`)
- [x] Implement paired `2x2` commission table with exact two-sided McNemar test, Newcombe Method 10 95% CI, and explicit `unresolved_judge`/`infra_failure` accounting
- [x] Create host-only strict schema (`domain/schemas/rubric-card.schema.json`, excluded from author mounts so `domain/assets.json` stays frozen at 57 Phase 3 assets) and freeze bespoke 6-item rubric cards + version-agnostic/flow-fair programmatic use checks for ALL 32 formal commissions (`rubric_bank_sha256: 944d828f...`)
- [x] Validate ALL 32 rubric cards with 32/32 positive/negative smoke tests + adversarial fairness checks (8/8 Class D arbitrary version bumps `@01.02.000`/`@02.00.000`, 7/7 decoupling + new replacement supplier UUID, 8/8 cosmetic bump rejection, `FORMAL-B-01` native TIDAS allocations & split views without `manifest.joint_account`)
- [x] Independent `review-auditor` sign-off & all Batch 3 findings resolved and verified (56/56 Python tests green)

**Deliverables (`runs/benchmark_v2/phase5/`)**: `evaluation_protocol_v2.md`, `rubrics/`, `use_verification_suite.json`, `paper_tables_template.md`, `rubric_freeze_manifest.json`.

### Phase 6 — Judge Calibration, Full Regression & G1–G8 Gate Verification (P2)
- [x] Dev positive/negative sanity checks, verdict hash binding prototype, blinded packet generator
- [x] Implement OS-Seatbelt-confined single blinded cross-family Judge CLI runner (`lci_bench/judge_commission.py` + `scripts/judge_commission_cli.py`, supporting `claude`/`agy`, forbidding author family OpenAI/Codex, zero hardcoded user paths, `DEFAULT_JUDGE_TIMEOUT_SECONDS=600`, `JUDGE_V2_PROMPT_SHA256: d8eb3cb5...`)
- [x] Verify strict Judge blinding (zero arm, model, tool, cost, or host fingerprint leaks across all 16 packets + `human_calibration_sheet.md` + 361 scanned files)
- [x] Build 16-case anonymized calibration suite (`4 × 4` strata: valid standard, valid alternative representations, severe scientific errors, insufficient/stop vs abandonment; zero overlap with all 32 formal + 18 reserve commissions) + blinded `human_calibration_sheet.md` (`b5298a86...`) + `--apply-cosign` ingestion CLI
- [x] Run live Seatbelt-confined single blinded `claude-opus-5-5` Judge calibration on all 16 cases: **`16/16` (`100.0%`, $\kappa = 1.0000$)**, **`0/4` severe error false passes**, **`4/4` representation fairness**, **`4/4` clean stop/omission/severe separation** (`PASS_PENDING_HUMAN_COSIGN` awaiting domain-expert co-sign)
- [x] Freeze Phase 7 experiment protocol (`experiment_protocol_frozen.json`, `protocol_sha256: 0b044371...`, 64 paired slots balanced `16/16` & per-class `4/4`, `7/32` stratified 20% human audit cohort, `authorized: false` hard-locked)
- [x] Run complete Python (`268+` tests) + Node.js 24 (`31/31` on both `v24.11.0` & `v24.19.0`) test suites and automated G1–G8 release readiness checker (`scripts/verify_benchmark_v2_gates.py`)
- [x] Final holistic `review-auditor` audit across the entire repository & deliverables — all 8 final findings resolved and re-verified

**Deliverables (`runs/benchmark_v2/phase6/`)**: `judge_calibration_report.{md,json}`, `human_agreement_report.{md,json}`, `calibration_16/human_calibration_sheet.md`, `leakage_and_blinding_audit.{md,json}`, `experiment_protocol_frozen.json`, `g1_g8_release_checklist.{md,json}`.

---

## 4. Frozen Cryptographic Manifest (Phases 0–6 Complete)

| Artifact | Frozen SHA-256 | Notes |
|---|---|---|
| `domain/assets.json` | `7896bd803c191824c6afa177d879837737fa21863a6820887f4b4642da60d093` | 57 public workspace & science assets (`rubric-card.schema.json` & EF 3.1 excluded) |
| `method_sha256` (Phase 3) | `204b461faf8a14f68ef8e0fdba6c091f54412613c457f4f1a48b12ef0c45ad5e` | `@tiangong-lca/cli@0.4.6`, SDK `0.9.0`, Node `v24.19.0`, 25 skills |
| `dataset_sha256` (Phase 4) | `fe0a9dc3ce7514ba154663b6cec72744d08eb856485062b7dfac843f30ba0150` | 32 formal authentic commissions (8/8/8/8) + 18 disjoint reserves |
| `rubric_bank_sha256` (Phase 5) | `944d828f38af7b60b06cc2d13cde94f831dd3ba3dbdd5b0cd461a3d90905a629` | 32 bespoke 6-item rubric cards + 32/32 smoke & fairness checks |
| `JUDGE_V2_PROMPT_SHA256` (Phase 6) | `d8eb3cb5da4a71d80ed599693eac316ccfcd56da85b6fd3d10faadcddc5764fb` | `lci-bench.judge-prompt.v2` (§10.2 & §11.3 aligned, `16/16` live calibrated) |
| `protocol_sha256` (Phase 6) | `0b04437131374da0957fb80268d14d766d7af14cc84add9810c2d5b591c4edc6` | `64` paired runs, `authorized: false` hard-locked |
| `snapshot_sqlite_sha256` | `7b1ca1d614346f603c49755d407c7ec798fa18d804f52a3aaaefc8403f90dd04` | `datasets/_shared_snapshots/d_full_20261130_readonly/lci_store.sqlite` |

### Phase 7 — Formal Experiment & Paper Results (P3 — LOCKED, DO NOT START)
- [ ] Separate explicit user authorization after G1–G8 review
- [ ] Paired execution (`Generic-Native` vs `TianGong-Native`, `GPT-6.3-Astra` + `xhigh`, 1 formal attempt per commission)
- [ ] Single blinded scientific review + 20% random human audit + 100% severe-error/dispute audit
- [ ] Final main table, cost table, paired statistics, error analysis, and paper figures
