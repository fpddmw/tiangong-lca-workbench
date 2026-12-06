---
name: workbench-card-runner
description: Run single-card TianGong LCA data production end-to-end inside tiangong-lca-workbench using bin/demand.py, bin/check_package_closure.py, independent review, and bin/persist_card.py.
---

# Workbench Card Runner

Produce, verify, review, and persist an individual demand card (`AGENTS.md`, `roles/data.md`).

## 1. Preflight & Claim

```sh
.venv/bin/python bin/setup_local.py --init --assignee <your_handle>
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/demand.py pull --status open
.venv/bin/python bin/demand.py claim <DEMAND_ID>
```

## 2. Author & Run Physical Closure Gate

Author `source_<uuid>.json` (1 or more), optional `flow_<uuid>.json`, and `process_<uuid>.json` with version `01.01.000` inside `workspace/runs/<DEMAND_ID>/`, then validate offline redlines:

```sh
.venv/bin/python bin/check_package_closure.py workspace/runs/<DEMAND_ID>/ \
  --candidate workspace/runs/<DEMAND_ID>/process_*.json \
  --candidate workspace/runs/<DEMAND_ID>/source_*.json
```

## 3. Independent Review & Verified State=0 Persistence

```sh
.venv/bin/python bin/worker.py review --unit <DEMAND_ID> \
  --artifacts workspace/runs/<DEMAND_ID>/process_*.json workspace/runs/<DEMAND_ID>/source_*.json \
  --question "Delivery readiness review" --wait

.venv/bin/python bin/persist_card.py card <DEMAND_ID> --summary "Reviewed state=0 draft"
```
