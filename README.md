# TianGong LCI Agent Benchmark & Shared Domain Toolkit

A clean, modular evaluation and tooling platform for autonomous AI agents constructing and maintaining native **TIDAS / ILCD Life Cycle Inventory (LCI)** databases.

Unlike heavy multi-role orchestration pipelines, **capability profiles share a single neutral workspace contract (`AGENTS.md`)** and selectively mount the **TianGong CLI & Diagnostic Toolkit** (`tools/` + `@tiangong-lca/cli@0.4.5`) and **TianGong Skills + Distilled Scientific References** (`domain/skills/`) for clean, capability-isolated experiments.

## Architecture Overview

1. **Unified TianGong Skill + CLI Base (`domain/` + `tools/` + `lci_bench/checks/`)**:
   - **19 TianGong Skills (`domain/skills/`, [`UPSTREAM_PROVENANCE.json`](domain/skills/UPSTREAM_PROVENANCE.json))**: `16` localized adapted upstream operational Skills from `tiangong-lca/agent-skills` plus `3` study-organized workflow-stage Skills (`lci-scientific-modeling` with on-demand `references/{industrial-calculations,waste-treatment,topic-electricity}.md`, `lci-supply-gap-governance`, and `lci-scientific-maintenance`), backed by shared Node launcher `tools/skill_cli/`.
   - **Unified TypeScript CLI Interface + Python Scientific Backend (`tools/` -> `.venv/bin/tiangong-lci-tools` & `.venv/bin/tiangong-lca`, zero `.py` files under `tools/`)**: Node 24 TypeScript CLI (`flow`, `closure`, `projection`, `evidence-table`, `db`, `corpus`) paired with `@tiangong-lca/cli@0.4.5` (`bench-lca-shim.ts`) and routing `impact-probe` / `evidence-pages` to the isolated Python scientific backend in `lci_bench/checks/` behind `lci_bench/tool_boundary.py`. Note `domain/guardrails/` enforces universal scientific rules only (zero case-specific overrides).
2. **Core Capability Profiles & Retained Legacy Baselines (`lci_bench/paradigm_configs.py`)**:
   - `Generic-Native`: Neutral Python + `corpus/` + `db/` + `schemas/` + `cli_commit` (OS Seatbelt blocks `tools/` and internal host science/eval modules).
   - `TianGong-Tool-Only`: Adds full TianGong CLI & scientific feedback tools (`mount_tiangong_tools=True, mount_scientific_feedback=True`), without Skills.
   - `TianGong-Native-Stock`: TianGong Tools + Feedback + 16 localized adapted upstream Skills (`mount_skill_references=False`, mandatory upstream baseline).
   - `TianGong-Native-NoScientificFeedback`: TianGong basic object/corpus tools + all 19 Skills, with executable scientific feedback (`closure`/`projection`/`impact-probe`) disabled.
   - `TianGong-Native`: Full unified TianGong capability environment (Tools + Scientific Feedback + all 19 Skills).
   - `TianGong-Native-Audit`: Full `TianGong-Native` with mandatory closure gate and OS-Seatbelt metadata-blinded independent review (`max_review_rounds=2`).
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
