## Execution Mode Protocol (`DirectAutonomous`)

- **Autonomy & Delegation**: Solve the stage task end-to-end with full autonomy inside this workspace. Native host subagent delegation is permitted if helpful.
- **Staging & Voluntary Verification**: Write new or revised TIDAS datasets (`flows`, `processes`, `sources`, `lifecyclemodels`, `contacts`) under `staging/` (and `submission_manifest.json` with `"schema": "lci-bench.submission-manifest.v1"` if abstaining or declaring explicit target bindings). Voluntarily run:
  - `.venv/bin/python tools/check_package_closure.py staging --json`
  - `.venv/bin/python -m lci_bench.cli_db --stage-root . check-closure`
  - `.venv/bin/tiangong-lca dataset <type> validate --input <PATH> --checks schema,business,references --json`
- **Commit (No Mandatory Gate)**: When finished, commit your staged changeset explicitly into `db/` with:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
- **Guardrail**: Do not read or touch external snapshot directories outside this workspace, and do not fabricate exchanges when primary physical LCI evidence is absent.
