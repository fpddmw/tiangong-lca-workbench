---
name: workbench-card-runner
description: Run single-card TianGong LCA data production end-to-end inside tiangong-lca-workbench using WORKER_PROTOCOL.md, bin/demand.py, TianGong CLI validation, and optional close telemetry.
---

# Workbench Card Runner (Single-Card Track)

Use this Skill when producing individual Process/Flow datasets one demand card at a time (`WORKER_PROTOCOL.md`). This is the default onboarding path for students and independent contributors working on Feishu/file demand cards or ecoinvent gap items.

## 1. Preflight & Environment Check

Verify local environment readiness and TianGong CLI authentication before claiming work:

```sh
.venv/bin/python bin/setup_local.py --doctor
tiangong-lca auth status --json
```

If CLI login is stale, ask the human operator to run `tiangong-lca auth login` in their terminal. Never request passwords, verification codes, or tokens in chat.

## 2. Inspect Backlog & Pick a Card

Pull open cards (filter by `--domain` or `--priority` when needed) and inspect card boundaries and upstream dependencies:

```sh
.venv/bin/python bin/demand.py pull --status open
.venv/bin/python bin/demand.py show <demand_id>
.venv/bin/python bin/demand.py check-deps <demand_id>
```

Pick cards with cleared upstream dependencies first.

## 3. Claim & Initialize Run Workspace

Claim the card to lock it and create `workspace/runs/<demand_id>/`:

```sh
.venv/bin/python bin/demand.py claim <demand_id> --assignee <your_id>
```

Keep source notes, intermediate evidence, and draft JSON inside `workspace/runs/<demand_id>/`. For long sessions, renew the claim lease:

```sh
.venv/bin/python bin/demand.py heartbeat <demand_id>
```

## 4. Gather Evidence & Author Dataset

Follow domain Skills for discovery and authoring (`flow-hybrid-search`, `process-hybrid-search`, `process-automated-builder`, `tidas-contract-context`):

1. Establish functional unit, system boundary, reference flow, geography, period, and source provenance before authoring exchanges.
2. Pin net-new Flow and Process datasets to initial version `01.01.000`. Never fabricate data, annual volumes (`[]` when unknown per CLI contract), or proxy flows without source evidence.
3. Run `tiangong-lca auth doctor-auth --json` before any remote write (`create` / `save`), and read back exact dataset records after confirmed writes.
4. Keep `create` and `save` intents distinct; never guess or replay writes whose outcome is unknown (re-read first).
5. If a verified net-new Flow UUID is created locally for package reuse, register it via:

```sh
.venv/bin/python bin/demand.py register-flow \
  --canonical-id <canonical_id> \
  --flow-key <flow_uuid>@01.01.000 \
  --unit <unit> \
  --demand-id <demand_id>
```

## 5. Validate & Close Gate

Run online TianGong CLI validation on authored datasets (`dataset process validate --input <file> --json` and related flow/source checks) and inspect every `validation_layers` diagnostic.

When local package-closure reference CSVs exist, also run the offline closure gate:

```sh
.venv/bin/python bin/check_package_closure.py workspace/runs/<demand_id>/
```

### Offline Flow-Lock Fallback Rule

If local Flow-Lock CSV snapshots (`01_final_locked_flow_catalog_v2.csv`, etc.) are absent or omit a newly verified upstream/tail Flow UUID, **do not stall** waiting for offline CSV regeneration:
1. Validate directly via online TianGong CLI (`tiangong-lca dataset flow get` / `dataset process validate`).
2. Confirm remote UUID existence, property/unit consistency, and write readback.
3. Record the online validation evidence in your close summary (`check_package_closure.py --flow-only` or online CLI report).

## 6. Close Card & Record Telemetry

Once finished and verified, close the card cleanly (`draft_for_review` / `submitted` / `published` / `blocked` / `abandoned`):

```sh
.venv/bin/python bin/demand.py close <demand_id> \
  --assignee <your_id> \
  --status draft_for_review \
  --summary "<concise deliverable summary and validation result>" \
  --result-ref "<process_uuid>@01.01.000"
```

When measuring onboarding or pilot efficiency (optional telemetry flags supported by `bin/demand.py close`), also include observed values:

```sh
  --human-minutes <minutes> \
  --human-interventions <count> \
  --review-rounds <count> \
  --first-pass true \
  --host-profile "<host_name>"
```

If blocked (`--status blocked`), provide `--reason-code` and `--blocker-category`, and keep the run directory for inspection rather than deleting partial evidence. After closing, return to step 2 for the next open card.
