---
name: workbench-coordinator
description: Coordinate Feishu demand backlogs, package claiming, pool capacity monitoring, and active worker tracking in tiangong-lca-workbench.
---

# Workbench Coordinator

Coordinate demand backlogs and active multi-pool execution (`AGENTS.md`, `roles/global-main.md`).

## 1. Inspect Backlog, Pools & Active Workers

```sh
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/demand.py summary
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/worker.py pools --json
.venv/bin/python bin/worker.py status --active
```

## 2. Dispatch & Wait

```sh
.venv/bin/python bin/demand.py claim-package <PACKAGE_ID>
.venv/bin/python bin/worker.py dispatch --unit <DEMAND_ID> --pool auto --review-pool auto --detach
.venv/bin/python bin/worker.py wait --timeout 1800
```

## 3. Feishu CSV Sync & Review Decisions

```sh
.venv/bin/python bin/demand.py import-feishu-csv --csv <csv_path>
.venv/bin/python bin/demand.py export-feishu-csv --output <csv_path>
.venv/bin/python bin/demand.py review-decide --help
```
