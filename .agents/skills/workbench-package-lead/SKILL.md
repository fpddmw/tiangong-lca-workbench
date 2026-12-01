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

## 3. Delegate Authors, Verify Shared Bases & Intervene Directly

Keep Authors focused on scoped dataset construction and Scientific Reviewers read-only (`roles/data.md`, `roles/reviewer.md`), while preserving full freedom for the strong Task Lead to verify critical bases and step in directly:

- **Default effort & host tuning (`docs/tools/devin-host.md`)**: Default DSH profiles (`dsh.json`, `devin-swe2*-dsh.json`) use `effort: "high"` to avoid long queue/spin loops; pass `--config .control/profiles/dsh-max.json` only when deep multi-hop synthesis requires `max`. For personal Devin Pro accounts, see `docs/tools/devin-host.md` for host tuning (`"devin_max_concurrency": 2` in `.control/runtime.local.json` + `.control/profiles/devin-swe21-dsh.json` pairing Devin authoring with DSH `high` review), and advance other independent chains when one host cools down.
- **Five high-value Lead deliverables & dual-side boundaries**: Own (1) scenario scoping and stage boundaries, (2) upstream/downstream dependency and interface sequencing, (3) well-specified author/reviewer delegation contracts, (4) targeted deep checks, cross-chain reconciliation, shared utility verification, and complex coupling assembly (`>10` nodes as a complexity signal alongside real system risk), and (5) adoption, targeted revision, `work-wait` deferral, authorized review submission, and package convergence decisions. Authors deliver bounded evidence/modeling/routine revisions and Reviewers stay read-only. Never cap deep Lead verification/planning by duration or command count—yet avoid collapsing into single-card frontline production OR mechanically filling seats without regard to dependencies. Whenever you step in directly on a production blocker, record why it warranted direct Lead action and return to package oversight once unblocked.
- **Keep complex assemblies on the strong Lead**: Handle multi-chain coupling and complex full-network assembly verification in the strong Task Lead session rather than delegating it to weaker worker models.
- **Sign off shared utility bases (`provisional` -> `lead_verified`)**: Before downstream chains lock onto shared utility/background Flows (electricity, water, gas, transport, common reagents), inspect provisional entries and sign off or rebind cleanly:
  ```sh
  .venv/bin/python bin/demand.py list-overlay --review-status provisional
  .venv/bin/python bin/demand.py verify-flow --canonical-id <cid> --note "Verified background provider choice"
  # Or fix a wrong worker binding immediately with audit trail:
  .venv/bin/python bin/demand.py register-flow --canonical-id <cid> --flow-key <uuid>@01.01.000 --unit <unit> --demand-id <id> --force --review-status lead_verified --override-reason "Replace coproduct trap with clean utility provider"
  ```
- **Auditable overrides (when workflow locks get in the way)**: Hard safety redlines (EF 3.1, `01.01.000`, readback, read-only reviewers, `delete` / `Elementary flow` grants) stay strict, whereas workflow locks can be overridden with an explicit audit reason:
  - Release a grouped card for single-card hotfix: `bin/demand.py claim <id> --allow-package-override --override-reason "..."`
  - Adjust central-bound local scope/owner: `bin/harness.py work-revise --task <id> --base-sha256 <sha> --note <file> --reason "..." --required-scope <scope> --override-reason "..."`
  - Waive `review_before_draft` or allow direct draft on a blocked unit: `bin/harness.py work-decision-record --override waive_review_before_draft|allow_direct_draft --task <id> --reason "..."`
- Check live host capacity (`dsh` and `devin`) and resolve dispatch targets:
  ```sh
  .venv/bin/python bin/harness.py work-capacity
  .venv/bin/python bin/harness.py work-capacity --host devin
  .venv/bin/python bin/harness.py work-dispatch --help
  ```
- Inspect returns, record adoption decisions, and defer blocked items cleanly:
  ```sh
  .venv/bin/python bin/harness.py work-show --mine
  .venv/bin/python bin/harness.py work-dispose --help
  .venv/bin/python bin/harness.py work-wait --help
  ```
- **When to block on long wait (instead of short sleep loops)**: Dependency- or capacity-blocked items enter `waiting` automatically (use `work-wait` for explicit external or dated deferrals). Once your selected scope has no remaining `actionable` items, block with a single long wait rather than repeated short `sleep` polling or inventing filler frontline work. Note that `--after CURSOR` filters `new` for the same actor and task selection; any remaining `actionable` item in the selected scope causes `work-show` to return immediately:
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
