# Repository Agent & Developer Guide

This repository hosts the clean, Workbench-free **TianGong LCI Agent Benchmark & Shared Tooling Framework** (`icml-experiments` branch). Heavy multi-role Workbench orchestration (`demand.py`, `worker.py`, `persist_card.py`, `roles/`, `workflows/`, `docs/onboarding/`) has been retired in favor of a unified **TianGong Skill + CLI capability system** (`domain/` + `tools/` + `@tiangong-lca/cli@0.4.5` + Python scientific backend `lci_bench/checks/`) paired cleanly with native agent harnesses and fail-closed capability-controlled benchmark profiles (`Generic-Native`, `TianGong-Tool-Only`, `TianGong-Native-Stock`, `TianGong-Native-NoScientificFeedback`, `TianGong-Native`, `TianGong-Native-Audit`).

## Directory Layout

| Path | Purpose | Tracked / Ignored |
|---|---|---|
| `domain/` | Agent-facing domain capability base: 19 TianGong `skills/` (16 localized adapted upstream operational Skills + 3 workflow-stage Skills `lci-scientific-modeling` with on-demand `references/{industrial-calculations,waste-treatment,topic-electricity}.md`, `lci-supply-gap-governance`, and `lci-scientific-maintenance` + `UPSTREAM_PROVENANCE.json`), concise `docs/SHARED_TOOLING_GUIDE.md`, neutral `guidance/` (`SHARED_AGENTS_BASE.md` + profile footers), purified `guardrails/` (`flow-guardrails.json`, `policy.json`, EF 3.1 index), `schemas/`, and `assets.json` digest manifest | Tracked (`ef31` stays out of workspaces) |
| `tools/` | Unified TypeScript / Node.js 24 CLI interface (zero `.py` files under `tools/`): [`tools/ts/`](tools/ts/) (`tiangong-lci-tools` covering `flow`, `closure`, `projection`, `evidence-table`, `db`, `corpus` in Node 24 TS and bridging `impact-probe`/`evidence-pages` to the Python scientific backend, plus `bench-lca-shim.ts` for `tiangong-lca`) and shared Node launcher `skill_cli/` | Tracked |
| `lci_bench/` | Core benchmark harness, CoW stage materializer, capability-aware `workspace_assets.py` & `paradigm_configs.py`, native method drivers (`method_drivers.py`), deterministic `state_gate.py`, benchmark-internal Python checks/probes `checks/` (`content_hygiene.py`, `projection.py`, `references.py`, `flow_registry.py`, `cli_guard.py`, `science_probe.py`, `evidence_pages.py`), `cli_db.py`, `cli_corpus.py`, `cli_commit.py`, `tool_boundary.py`, `runtime/sandbox.py`, and evaluation/judge stack | Tracked |
| `sandbox_store/` | Copy-on-Write TIDAS SQLite/JSON dataset store, delta scanner, and baseline materializer | Tracked |
| `pool_adapters/` | Decoupled stateless worker adapters (`dsh_headless.py`, `devin_acp.py`, `profiles/`) | Tracked |
| `scripts/` | Experiment lifecycle & validation scripts (`run_experiment.py`, `preflight_workspace.py`, `audit_leakage_and_rules.py`, etc.) | Tracked |
| `datasets/` | Set A (`set_a/`), Set B (`set_b/`), `inventory/`, `_hydrated_sources/`, and `_shared_snapshots/` (1.5 GB shared DB/corpus snapshots, ignored) | Specs tracked; `_shared_snapshots/` ignored |
| `runs/` | Preserved calibration archives and active run workspaces (180 GB) | Ignored |
| `docs/` | Benchmark & research protocol documentation (`docs/archive/` holds retired legacy data docs) | Tracked |
| `tests/` | Complete Python + Node.js 24 test suites (`tests/lci_bench/`, `tests/sandbox_store/`, `tests/tools/`, `tests/tools_ts/`) | Tracked |

## Operational Rules

1. **Workspace Mounting & Manifest Integrity**: `lci_bench/workspace_assets.py` mounts capabilities according to `ParadigmSpec.workspace_capabilities` (`mount_tiangong_tools`, `mount_tiangong_skills`, `mount_skill_references`, `mount_scientific_feedback`) alongside the official `@tiangong-lca/cli@0.4.5` SDK runtime when enabled, and verifies SHA-256 digests against `domain/assets.json`. Whenever you intentionally update files under `domain/schemas/`, `domain/guardrails/`, or `tools/`, regenerate `domain/assets.json` using `asset_digests()` and run `scripts/preflight_workspace.py` + `scripts/verify_set_b_freeze_gate.py` + `pytest`.
2. **Leakage & Blinding Discipline**: Never copy `datasets/*/private_eval/`, `domain/guardrails/ef31-effective-protected-uuid-families.csv.gz`, `.bench_control/`, or personal `/Users/...` paths or API keys into tracked files or agent workspaces. EF 3.1 protected-family checks run strictly through the trusted science queue (`lci_bench/tool_boundary.py`).
3. **Zero-Copy Heavy Data**: `datasets/_shared_snapshots/` and `runs/` live in place on APFS. Never duplicate them inside subdirectories or temporary archives without explicit instruction.
4. **Python & CLI Environment**: Always run tests and benchmark commands with the repo `.venv` and Codex binary on `PATH` when invoking Codex CLI sandboxes:
   ```sh
   PATH="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin:$PATH" .venv/bin/python -m pytest -q tests/
   ```
5. **Model & Commit Hygiene**: Use `gpt-6.3-astra` for Codex runs; legacy `gpt-6.2-sol` and `gpt-6.2-astra` are retired; never use `modelhub_api`. Never touch external `datasets/_shared_snapshots/` or run `git commit`/`git push` without explicit user sign-off.
