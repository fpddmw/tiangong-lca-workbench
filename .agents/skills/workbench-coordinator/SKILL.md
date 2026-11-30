---
name: workbench-coordinator
description: Coordinate Feishu demand backlogs, scenario package slicing, central scope approvals, and team efficiency telemetry / staffing projections in tiangong-lca-workbench.
---

# Workbench Coordinator (Backlog & Rollout Management)

Use this Skill when acting as Scenario Coordinator / Global Main (`roles/global-main.md`) or Pilot Manager: organizing Feishu demand pools, assigning single-card or package work, deciding central scope reviews, and tracking throughput telemetry for staffing plans.

## 1. Sync & Audit the Demand Backlog

Check workbench readiness, summarize current backlog status, and sync Feishu Bitable CSV exports when needed:

```sh
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/demand.py summary
.venv/bin/python bin/demand.py pull
```

To import or export Feishu Bitable CSV snapshots:

```sh
.venv/bin/python bin/demand.py import-feishu-csv --csv <csv_path>
.venv/bin/python bin/demand.py export-feishu-csv --output <csv_path>
```

Keep high-frequency core gaps, long-tail demands, and ecoinvent comparison gaps explicitly tagged in the board so contributors can pick cleanly.

## 2. Partition Work Between Single-Card and Package Tracks

Choose the lightest track that preserves modeling boundary closure:
- **Single-Card Track (`workbench-card-runner`)**: Best for standalone Unit Processes, ecoinvent gap fills, and onboarding students (low setup overhead, immediate per-card telemetry).
- **Package Track (`workbench-package-lead`)**: Best for tightly coupled multi-process scenarios requiring shared intermediate Flows and cross-card matrix closure (`bin/demand.py publish-package` / `assign-package`).

## 3. Monitor Active Packages & Central Reviews

Inspect active packages and task states without micromanaging inner author turns:

```sh
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/harness.py work-list
.venv/bin/python bin/harness.py work-show <task_id>
```

Handle incoming scope/plan approvals via central board commands:

```sh
.venv/bin/python bin/demand.py review-decide --help
.venv/bin/python bin/demand.py publish-guidance --help
```

## 4. Measure Pilot Throughput & Project Staffing Plans

Aggregate archived close outcomes and telemetry across contributors with the read-only efficiency report CLI:

```sh
.venv/bin/python bin/efficiency_report.py --markdown
.venv/bin/python bin/efficiency_report.py --target-demands 1000 --workdays 10 --markdown
```

Use `--json` for machine-readable output or `--assignee <id>` to inspect a single student's pilot metrics (completed count, blocker breakdown, wall/human minutes, interventions, review rounds, first-pass rate). Feed these measured averages directly into `docs/onboarding/templates/implementation-plan-template.md` when preparing staffing proposals (e.g. 10-person × 100-item long-tail + ecoinvent backlog rollout).
