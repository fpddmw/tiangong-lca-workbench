---
name: workbench-package-lead
description: Orchestrate multi-process LCA scenario packages in tiangong-lca-workbench—claim packages, dispatch parallel Authors & independent Reviewers via bin/worker.py across pools, wait cleanly, and persist verified state=0 drafts.
---

# Workbench Package Lead

Orchestrate a coupled LCA package end-to-end without host or workflow lock-in (`AGENTS.md`, `roles/task-lead.md`).

**Two Lead Discipline Rules**:
- Delegate unit evidence gathering, dataset authoring, and routine review fixes to Workers (`bin/worker.py dispatch`); NEVER modify tracked repo source files (`bin/`, `tests/`) or hand-author entire routine cards as Lead.
- Workers typically take **20–40 minutes** per card. Once active batches are dispatched and no immediate cross-chain decision remains, block with `bin/worker.py wait --timeout 1800` instead of polling `status` every minute.

## 1. Preflight & Claim Package

```sh
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/worker.py pools --json
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/demand.py claim-package <PACKAGE_ID>
```

`claim-package` automatically scaffolds `workspace/runs/<member_id>/demand.json` + `skeleton.json` and registers all package members in `.control/workbench.sqlite`.

## 2. Parallel Dispatch & Wait Across Pools

```sh
# Dispatch independent Author workers in parallel (automatic grant_api -> subscription failover)
.venv/bin/python bin/worker.py dispatch --unit <DEMAND_ID> --pool auto --review-pool auto --detach

# Block until at least one active worker completes
.venv/bin/python bin/worker.py wait --timeout 1800
.venv/bin/python bin/worker.py status --active
```

- Pool routing respects `.control/worker-pools.local.json`: `grant_api` (free responses review) > `subscription` (`devin-pro`, `dsh-cluster`, `codex-sub-sol`) > `modelhub_api` (`auto_eligible: false`, requires explicit `--pool modelhub-sol`).

## 3. Shared Flow Verification & Final Persistence

```sh
.venv/bin/python bin/demand.py list-overlay --review-status provisional
.venv/bin/python bin/demand.py verify-flow --canonical-id <CID> --note "Verified shared utility flow"
.venv/bin/python bin/persist_card.py card <DEMAND_ID> --summary "Reviewed state=0 draft"
```
