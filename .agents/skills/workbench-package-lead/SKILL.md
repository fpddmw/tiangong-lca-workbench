---
name: workbench-package-lead
description: Orchestrate multi-process LCA scenario packages in tiangong-lca-workbench as a Task Lead—slicing Feishu demand scopes, dispatching Authors and read-only Reviewers via bin/harness.py, converging gates, and delivering packages cleanly.
---

# Workbench Package Lead (Scenario Package Track)

Use this Skill when leading a multi-process LCA scenario package (`roles/task-lead.md`, `workflows/business-flow/README.md`). Your job is to turn a scenario package (or cohesive slice of Feishu demands) into validated, boundary-closed Process/Flow datasets, delegating authoring and independent scientific review while keeping integration under explicit control.

## 1. Preflight & Intake

Verify runtime tools and inspect your assigned packages before launching workers:

```sh
.venv/bin/python bin/setup_local.py --doctor
.venv/bin/python bin/harness.py work-packages
.venv/bin/python bin/harness.py work-show --mine
```

To claim an open published package from the board:

```sh
.venv/bin/python bin/demand.py list-packages
.venv/bin/python bin/demand.py claim-package <package_id>
```

Keep each ongoing package in its existing assignment directory and run ID.

## 2. Slice Scenario Boundaries From Feishu Demands

Treat Feishu demand rows—not historical or arbitrary database groupings—as the source of truth for scenario scope:
- Group tightly coupled upstream/downstream processes into one cohesive modeling boundary.
- Split oversized or unrelated multi-scenario pools into clear stages or separate packages using `bin/demand.py expand-package` or `bin/demand.py update-plan-doc`, and request central review (`bin/demand.py review-request`) when changing shared scope boundaries.
- Pin net-new Flow and Process versions to `01.01.000`.

## 3. Delegate Authors & Read-Only Scientific Review

Keep Authors focused on scoped dataset construction and Scientific Reviewers focused purely on read-only candidate/evidence critique (`roles/data.md`, `roles/reviewer.md`):

- Check host capacity and resolve dispatch targets:
  ```sh
  .venv/bin/python bin/harness.py work-capacity
  .venv/bin/python bin/harness.py work-dispatch --help
  ```
- Inspect returns and record adoption decisions cleanly:
  ```sh
  .venv/bin/python bin/harness.py work-show --mine
  .venv/bin/python bin/harness.py work-dispose --help
  ```
- **Idle-friendly waiting**: Once workers are dispatched and only named delegated dependencies remain active, block with a single long wait rather than tight polling loops:
  ```sh
  .venv/bin/python bin/harness.py work-show --mine --wait-seconds 1800
  ```

## 4. Converge Gates & Handle Missing Flow-Lock Entries

Ensure every delivered dataset passes TianGong CLI validation (`dataset process validate`), readback verification after remote writes (`auth doctor-auth --json` beforehand), and package closure checks (`bin/check_package_closure.py`).

### Offline Flow-Lock Fallback

If local Flow-Lock CSV snapshots (`01_final_locked_flow_catalog_v2.csv`) lack recently added or tail Flow UUIDs, **never block finished Process deliverables solely on missing offline CSV rows**:
- Verify missing Flows directly with online `tiangong-lca dataset flow get` / `dataset process validate`.
- Confirm remote persistence via readback and document the exact CLI verification results in the package delivery summary.

## 5. Deliver & Close Cleanly

Record staged or final package delivery, update central package status, and mark the harness task complete:

```sh
.venv/bin/python bin/demand.py deliver-package <package_id> --result-ref <ref> --evidence <path> --stage --summary "<stage_summary>"
.venv/bin/python bin/harness.py work-complete --help
```

When closing associated demand cards (`bin/demand.py close`), record accurate `--status`, `--result-ref`, and optional telemetry (`--human-minutes`, `--human-interventions`, `--review-rounds`, `--first-pass`, `--host-profile`, `--blocker-category`) so coordinator reports reflect real throughput.
