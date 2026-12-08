---
name: workbench-package-lead
description: Orchestrate multi-process LCA scenario packages in tiangong-lca-workbench—claim packages, dispatch parallel Authors & independent Reviewers via bin/worker.py across pools, wait cleanly, and persist verified state=0 drafts.
---

# Workbench Package Lead

Orchestrate a coupled LCA package end-to-end without host or workflow lock-in (`AGENTS.md`, `roles/task-lead.md`).

**Two Lead Discipline Rules**:
- Delegate unit evidence gathering, dataset authoring, and routine review fixes to Workers (`bin/worker.py dispatch`); NEVER modify tracked repo source files (`bin/`, `tests/`) or hand-author entire routine cards as Lead.
- Workers typically take **20–40 minutes** per card. Once active batches are dispatched and no immediate cross-chain decision remains, block with `bin/worker.py wait --timeout 1800` instead of polling `status` every minute.

**Autonomous Chief-Engineer Loop (`docs/data/principles.md`, TG-DATA-DEFAULTS v3 P1–P5)**:
- Inspect `verdict.json` and trunk `exchanges` before accepting `blocked` or `pass`: re-dispatch lazy 0-Process bailouts with concrete quantitative P1/P2 engineering baseline directives (`--prompt`), restore amputated main feedstocks/core utilities via `--allow-revision` + gap-bridging, and split malformed mixed locked flows (e.g. haz + non-haz) via `expand-package --new` instead of stopping at `blocked`.
- Under P4/P5 continuous authority, keep pool capacity filled wave after wave until all deliverable/recoverable units reach verified `state=0` readbacks—never pause mid-package to ask routine scheduling questions (ask the user only on true P5 boundaries: scope/goal change, paid `modelhub_api`, CLI login, or irreconcilable external deadlock).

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

## 3. Chain Completeness & Bounded Gap-Bridging (Deliverables >= required_scope)

Declared `required_scope` is the **delivery floor**, never an artificial ceiling for coupled chains:

- **Horizontal benchmark / remediation packages** (independent parallel cards directly linking to `state=100` utilities, e.g., waste treatment benchmarks): deliver at least `required_scope` (`>= required_scope`), keeping each card physically and evidentiarily complete within its declared boundary without mechanically closing the entire upstream chain or inventing unsupported background processes.
- **Longitudinal industry-chain / scenario packages** (coupled upstream/downstream steps): audit chain connectivity and proactively close critical intermediate gaps so deliverables **`>= required_scope`** by explicitly registering Lead-derived child units (`origin: lead_expanded` works even when `allow_bundle_expansion: false`):

```sh
.venv/bin/python bin/demand.py expand-package <PACKAGE_ID> --new <CHILD_ID> \
  --title "<Bridge Process or Flow Title>" --target-type process --scope-summary "<Why gap-bridging is needed back to state=100>"
.venv/bin/python bin/worker.py dispatch --unit <CHILD_ID> --pool auto --review-pool auto --detach
```

- **Three Allows**: (1) 1–2 step upstream bridge Process + intermediate Flow reconnecting dangling inputs to existing `state=100` datasets; (2) decomposing multi-step black-box literature data into reusable standard unit processes; (3) domain-specific formulations/precursors absent from the base library.
- **Three Forbids**: (1) rebuilding existing `state=100` / locked utilities (power, steam, water, transport, bulk chemicals — reuse existing UUIDs); (2) duplicating demands already assigned in another active package's `required_scope`; (3) unbounded upstream recursion beyond existing base datasets, or allowing single-card Workers to invent unregistered extra processes without Lead `expand-package --new`.

## 4. Shared Flow Verification & Final Persistence

```sh
.venv/bin/python bin/demand.py list-overlay --review-status provisional
.venv/bin/python bin/demand.py verify-flow --canonical-id <CID> --note "Verified shared utility flow"
.venv/bin/python bin/persist_card.py card <DEMAND_ID> --summary "Reviewed state=0 draft"
```
