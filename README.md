# TianGong LCI Agent Benchmark & Shared Domain Toolkit

A modular, capability-isolated benchmark, authentic task dataset, controlled research sandbox, and pure TypeScript / Node.js 24 CLI framework for evaluating autonomous AI agents on **TIDAS / ILCD Life Cycle Inventory (LCI)** database development and maintenance.

> **Start here for the full Chinese project report, experiment results, and critical reflections**: [`docs/PROJECT_SUMMARY.md`](docs/PROJECT_SUMMARY.md) · [`docs/BENCHMARK_REDESIGN_PLAN.md`](docs/BENCHMARK_REDESIGN_PLAN.md)

---

## Architecture Overview

1. **Fair Shared Baseline — Layer 1 & Layer 2 (Mounted Identically to BOTH Arms, Pure Node.js 24 TypeScript)**:
   - **Neutral Task Contract & Docs (`domain/guidance/SHARED_AGENTS_BASE.md`, `domain/neutral_docs/`)**: Open scientific research policy, transparent reproducible engineering estimation contract, TIDAS data object reference, neutral CLI manual, and a task-unrelated synthetic format example.
   - **Canonical Neutral TIDAS Schemas (`domain/schemas/tidas/`)**: 18 standard TIDAS / ILCD JSON Schema files (pure public data contract, zero TianGong heuristics).
   - **Zero-Dependency Pure-TS Neutral Workspace CLI (`tools/workspace/` -> `.venv/bin/lci-ws`)**: `db {search|list|get|trace-refs|diff}`, deterministic neutral `validate` (full Draft-7/2020-12 JSON Schema, required fields, exact references, unit dimensions, allocation arithmetic sum = 100%, immutable committed-version protection, manifest & evidence SHA-256 integrity), `stage`, `list-staged`, `save-manifest`, atomic `commit`, and `evidence {list|search|toc|read-page|read|register|verify|fetch}`. **Zero `.py` files under `tools/`.**
2. **Controlled Open-Web Retrieval & Evidence Sealing (`lci_bench/runtime/research_proxy.py`, `lci_bench/evidence_seal.py`)**:
   - macOS Seatbelt TCP-only loopback confinement (`allow_loopback_ports`) routing external research through a host-managed `ResearchProxy` blocking TianGong repositories/live DBs, Supabase, Feishu, external LLM APIs, commercial LCI DBs, SSRF, double-slash `//` paths, and uninspected 3xx redirects.
   - Independent per-arm cache, host-only append-only `network_provenance.jsonl`, dynamic `evidence/registry.json` acceptance without static bibliography whitelists, and post-submission Merkle-hashed evidence sealing.
3. **TianGong Domain Method — Layer 3 (`TianGong-Native` Exclusive, Frozen `method_sha256: 204b461f...`)**:
   - **Official Offline `@tiangong-lca/cli@0.4.6` (`@tiangong-lca/tidas-sdk@0.9.0`, Node `v24.19.0`)** backed by a pure-TS CoW adapter (`tools/ts/src/lca-cow.ts`, `bench-lca-shim.ts`) executing directly inside macOS Seatbelt with zero Python `cli_tools` subprocesses.
   - **TianGong Scientific CLI (`tools/ts/src/cli.ts` -> `.venv/bin/tiangong-lci-tools`)**: `flow {contract|build|update|validate|candidates}`, `closure` (including `target-dispositions.json`, `allocation-ledger.json`, `evidence-anchors.json`, and `submission-manifest.v2`), `projection`, `evidence-table` & `evidence-table account` (`joint-account.ts`), and host-queued `impact-probe`.
   - **25 Adapted TianGong Skills (`domain/skills/`, [`UPSTREAM_PROVENANCE.json`](domain/skills/UPSTREAM_PROVENANCE.json))**: 16 adapted operational Skills + 6 adapted open-web retrieval/parsing Skills + 3 workflow-stage methodology Skills (`lci-scientific-modeling`, `lci-supply-gap-governance`, `lci-scientific-maintenance`), plus [`domain/docs/PRINCIPLES_AND_DATA_RULES.md`](domain/docs/PRINCIPLES_AND_DATA_RULES.md). Production remote-write skills (`tiangong-lca-remote-ops`, `current-account-dataset-review`) are strictly excluded.
4. **Simplified 3-Gate / 3-Metric Commission Evaluator & OS-Seatbelt Blinded Judge (`lci_bench/commission_v2.py`, `lci_bench/judge_commission.py`, `lci_bench/rubric_cards.py`)**:
   - **3 Gates**: Gate 1 Engineering Completion (deterministic DB diff & sealed evidence), Gate 2 Scientific Validity (cross-family single blinded Judge answering 3 questions → `VALID | INVALID | INSUFFICIENT`), Gate 3 Use Fulfillment (downstream supply/maintenance graph replay & coproduct burden conservation).
   - **3 Core Metrics**: Effective Delivery Rate ↑, Severe Misdelivery Rate ↓, Cost per Effective Delivery ↓, paired via exact two-sided McNemar test and 95% Newcombe CI.
   - **Release Gates (`lci_bench/release_gates_v2.py`)**: Automated cryptographic verification across G1–G8 (`Phase 7` hard-locked `authorized: false`).

---

## Key Verified Results & Reports

| Study / Verification | Headline Result | Report |
|---|---|---|
| **Project Summary & Critical Reflections** | Full architecture, pilot & calibration results, and honest scientific limitations | [`docs/PROJECT_SUMMARY.md`](docs/PROJECT_SUMMARY.md) |
| **Live 16-Case Blinded Judge Calibration** (`claude-opus-5-5`, macOS Seatbelt) | Round 1: `15/16` (κ = 0.9000, caught `CAL-15` stop-scoring bug) → Round 2: **`16/16` (`100%`, κ = 1.0000, 0/4 severe false passes, 4/4 representation fairness, 0 leaks, USD 9.42)** (`PENDING_HUMAN_COSIGN`) | [`phase6_judge_calibration_report.md`](docs/reports/benchmark_v2/phase6_judge_calibration_report.md) |
| **Pilot `EP-02` Gypsum Maintenance Trace** (`Astra` & `Neon` × 3 arms) | `Astra-Generic` failed 3/3 cement repair paths while `Astra-TG`, `Astra-Tool`, and all `Neon` arms passed 3/3 + preserved protected aluminum path | [`ep02_maintenance_before_after.csv`](docs/reports/pilot_experiments/ep02_maintenance_before_after.csv) · [`ep02_maintenance_trace.html`](docs/reports/pilot_experiments/ep02_maintenance_trace.html) |
| **15-Run Audit & 10-Case Coproduct Equivalence** | `15/15` historical runs reconciled (254 objects, 75 processes, 1,047 exchanges); `10/10` TIDAS joint-vs-split coproduct checks passed | [`historical_15run_receipt_audit.csv`](docs/reports/pilot_experiments/historical_15run_receipt_audit.csv) · [`tidas_coproduct_representation.csv`](docs/reports/pilot_experiments/tidas_coproduct_representation.csv) |
| **Benchmark v2 Dataset & Gates (G1–G8)** | 32 authentic formal commissions + 18 reserves (`0` future versions, `0` supplemented leaks); G1–G6 & G8 `PASS`, G7 `PASS_PENDING_HUMAN_COSIGN`; `0` leakage violations across 361 files | [`phase4_formal_dataset_catalog.csv`](docs/reports/benchmark_v2/phase4_formal_dataset_catalog.csv) · [`phase6_g1_g8_release_checklist.md`](docs/reports/benchmark_v2/phase6_g1_g8_release_checklist.md) |

---

## Reproducible Verification & Quickstart

```sh
# 1. Run all Node.js 24 pure-TypeScript CLI tests (31/31 PASS)
node --test tests/tools_ts/*.test.ts

# 2. Run full Python benchmark & evaluation test suite (268+ PASS)
PATH="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin:$PATH" \
  .venv/bin/python -m pytest -q tests/

# 3. Run leakage, guardrail purity, and asset digest audit (57/57 assets verified)
.venv/bin/python scripts/audit_leakage_and_rules.py

# 4. Verify G1–G8 release gates against frozen digests (if local runs/benchmark_v2/ is present)
.venv/bin/python scripts/verify_benchmark_v2_gates.py --verify-existing-protocol --json

# 5. Inspect Layer 2 neutral workspace CLI help
node --no-warnings tools/workspace/src/cli.ts --help
```

## Directory Layout

| Path | Contents |
|---|---|
| `tools/workspace/` | Pure Node.js 24 TypeScript Layer 2 neutral workspace CLI (`lci-ws`, zero `.py`, zero Layer 3 imports) |
| `tools/ts/` | Pure Node.js 24 TypeScript Layer 3 TianGong CLI (`tiangong-lci-tools` & `tiangong-lca` `0.4.6` CoW adapter) |
| `domain/` | Neutral shared docs (`neutral_docs/`), 18 TIDAS JSON schemas (`schemas/tidas/`), 25 adapted Skills (`skills/`), principles & guardrails, SHA-256 asset manifest (`assets.json`) |
| `lci_bench/` | CoW workspace mounter, Seatbelt sandbox & loopback `ResearchProxy`, evidence sealing, dataset curation, rubric cards, v2 3-gate evaluator, single blinded Judge runner, and G1–G8 gate verifier |
| `sandbox_store/` | Copy-on-Write TIDAS SQLite/JSON dataset store and delta scanner |
| `docs/` | Master redesign plan ([`BENCHMARK_REDESIGN_PLAN.md`](docs/BENCHMARK_REDESIGN_PLAN.md)), executive project summary ([`PROJECT_SUMMARY.md`](docs/PROJECT_SUMMARY.md)), and curated reports ([`reports/`](docs/reports/)) |
| `tests/` | Complete Python (`tests/lci_bench/`, `tests/sandbox_store/`, `tests/tools/`) and Node.js 24 (`tests/tools_ts/`) test suites |
