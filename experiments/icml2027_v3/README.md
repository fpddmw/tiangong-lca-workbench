# ICML 2027 Benchmark & Experimental Code (`experiments/icml2027_v3/`)

This directory lives on the `icml-experiments` branch of `fpddmw/tiangong-lca-workbench` alongside the production workbench at the repository root (`README.md`, `AGENTS.md`, `bin/`, `roles/`). Placing both in one repository makes it straightforward to compare the production system's design against the current `v3` / `v3.2` benchmark harness and empirical results.

## 1. Two Codebases Side-by-Side

| Aspect | Repository Root (`main`: TianGong Workbench) | `experiments/icml2027_v3/` (Current `v3/v3.2` Benchmark) |
| :--- | :--- | :--- |
| **Core design** | **5-Redline Minimal Harness**: full host-agnostic agent freedom inside `workspace/runs/<id>/`; deterministic gates only at boundary exits (`check_package_closure.py`, read-only `Reviewer` + `candidate_sha256` hash binding, `persist_card.py` `state=0` readback, `demand.py` CAS, credential isolation) | Fixed 4-step synchronous pipeline (`live_runner_v2.py`: Lead -> Worker -> Reviewer -> Repair) with Python-level JSON slicing (`assigned_fragment`, `adopt_shared`) |
| **Scale & workflow** | Industrial packages across continuous waves (`demand.py claim-package`, `worker.py dispatch`, `verify-flow`, multi-pool failover) | 8–12 node single-wave held-out capsules (`capsules_v3_heldout/H1..H8`) fitting inside one LLM context window |
| **Key entrypoints** | `bin/demand.py`, `bin/worker.py`, `bin/persist_card.py`, `bin/check_package_closure.py`, `bin/review_service.py` | `native_bench/live_runner_v3.py`, `native_bench/live_runner_v2.py`, `run_campaign_v3.py`, `run_v32_external.py`, `run_v32_agy_tiered.py`, `evaluate_capsule_v3.py`, `aggregate_v31_campaign.py` |

## 2. Directory Layout

- `native_bench/`: Benchmark runners, host drivers (`host_drivers.py`, `agy_driver.py`), offline CLI (`offline_lca_cli.py`), review bridge (`review_bridge.py`), public view exporter (`export_public_view.py`), and control state (`control_state.py`).
- `run_campaign_v3.py`, `run_v32_external.py`, `run_v32_agy_tiered.py`: Campaign orchestration scripts for `v3` and `v3.2` (external baselines + `AGY_Gemini` / `AGY_Opus` tiered runs).
- `evaluate_capsule_v3.py`, `evaluate_capsule_v2.py`, `evaluate_capsule.py`, `aggregate_v31_campaign.py`: Evaluators and empirical table aggregators.
- `capsules_v3_heldout/`: Held-out evaluation capsules `H1`–`H8` (raw copyrighted PDFs/HTML under `source_snapshots/` are excluded from git).
- `workloads_v3/`: Scaling / structural workloads (`exp2a`, `exp2b`, `exp4a`–`exp4c`).
- `out/v3_formal/`: Formal empirical outputs and summary reports (`.sqlite*`, `.lock`, `__pycache__`, and superseded bug-archive folders are excluded):
  - `out/v3_formal/FINAL_EMPIRICAL_TABLES_V31.md` & `FINAL_EMPIRICAL_TABLES_V31.json`
  - `out/v3_formal/RUNNER_FIX_LOG.md`
  - `out/v3_formal/exp1/`, `exp1_external/`, `exp2a/`, `exp2b/`, `exp3/`, `exp3_agy_tiered/`, `exp4b/`
- `docs/`:
  - `docs/icml2027_v32_empirical_results_report.md`
  - `docs/icml2027_master_blueprint.md`
  - `docs/experimental_design_and_metrics_v22.md`
