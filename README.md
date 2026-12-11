# TianGong LCI Agent Benchmark & Shared Domain Toolkit

A clean, modular evaluation and tooling platform for autonomous AI agents constructing and maintaining native **TIDAS / ILCD Life Cycle Inventory (LCI)** databases.

Unlike heavy multi-role orchestration pipelines, **capability profiles share a single neutral workspace contract (`AGENTS.md`)** and selectively mount the **TianGong CLI & Diagnostic Toolkit** (`tools/` + `@tiangong-lca/cli@0.4.5`) and **TianGong Skills + Distilled Scientific References** (`domain/skills/`) for clean, capability-isolated experiments.

## Architecture Overview

1. **Unified TianGong Skill + CLI Base (`domain/` + `tools/`)**:
   - **16 Official TianGong Skills + 6 Shared Scientific References** (`domain/skills/` & `domain/skills/references/`): Upstream skills wired via `../references/*.md` to distilled scientific modeling, industrial mass/energy physics, missing-supplier diagnosis, waste classification, scientific maintenance/review, and electricity topic rules (backed by shared Node wrapper `tools/skill_cli/`).
   - **Sandboxed Offline Tooling & Native TypeScript/Node.js CLI** (`tools/` + `tools/ts/` + `.venv/bin/tiangong-lci-tools` + `.venv/bin/tiangong-lca` + `domain/docs/SHARED_TOOLING_GUIDE.md`): `@tiangong-lca/cli@0.4.5` schema/business/reference validation, native zero-dependency Node 24 TypeScript CLI `.venv/bin/tiangong-lci-tools` (`flow`, `closure`, `projection`, `evidence-table`, `db`, `corpus`), Python diagnostics/utilities (`science_check.py impact-probe`, `evidence_pages.py`, and parity `tools/*.py`), `lci_bench.cli_db`, and `lci_bench.cli_corpus`, running inside network-denied macOS Seatbelt subprocesses via `lci_bench/tool_boundary.py`.
2. **Primary Capability Profiles & Retained Baselines (`lci_bench/paradigm_configs.py`)**:
   - `Generic-Native`: Neutral Python + `corpus/` + `db/` + `schemas/` + `cli_commit` (no TianGong tools or Skills).
   - `TianGong-Tool-Only`: Adds full TianGong CLI & scientific checking tools (`mount_tiangong_tools=True`), without Skills.
   - `TianGong-Native`: Full unified TianGong capability environment (`Tools + Official Skills + Distilled Shared References`).
   - `TianGong-Native-Stock`: TianGong Tools + stock upstream Skills only (`mount_skill_references=False`, footer links stripped cleanly).
   - `TianGong-Native-Audit`: Full `TianGong-Native` with mandatory closure gate and OS-Seatbelt CoT-stripped independent review (`max_review_rounds=2`).
   - Retained scheduling/gating/maintenance profiles: `DirectAutonomous`, `Strict-Single-Agent`, `Native-Orchestrator`, `ModularRAG-LCA`, `RolePipeline-MAS`, `Autonomous-Gated`, `Autonomous-Review-Gate`, `NoOp`, `DeterministicRule-Repair`.
3. **Stateless Worker Pool Adapters (`pool_adapters/`)**:
   - Lightweight headless adapters for `dsh` (`dsh_headless.py`) and `devin` (`devin_acp.py`), decoupled from any central board or task-lead daemon.
4. **CoW Sandbox Store & Scientific Evaluation (`sandbox_store/`, `lci_bench/`)**:
   - Copy-on-Write dataset sandboxing, protected non-regression probes, and blinded two-stage scientific judging.

## Quickstart

```sh
# 1. Verify datasets, snapshots, Python env, and official offline SDK availability
.venv/bin/python scripts/run_experiment.py doctor

# 2. Prepare and preflight a clean stage workspace
.venv/bin/python scripts/run_experiment.py prepare-stage \
  --split set_a --episode EP-02 --stage stage_01 \
  --paradigm TianGong-Native --out-dir runs/smoke_ep02_tg
.venv/bin/python scripts/preflight_workspace.py "$(pwd)/runs/smoke_ep02_tg/workspace"

# 3. Run stage & programmatic checks
PATH="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin:$PATH" \
  .venv/bin/python scripts/run_experiment.py run-stage \
  --stage-dir runs/smoke_ep02_tg --routing-profile homo-codex --require-complete-telemetry
.venv/bin/python scripts/run_experiment.py evaluate-stage \
  --stage-dir runs/smoke_ep02_tg --programmatic-only

# 4. Run full test suite
PATH="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin:$PATH" \
  .venv/bin/python -m pytest -q tests/
```
