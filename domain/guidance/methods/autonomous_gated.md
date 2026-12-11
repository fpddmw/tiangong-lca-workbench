## Execution Mode Protocol (`Autonomous-Gated`)

- **Authoring Scope & Sandbox**: Solve the stage autonomously inside this workspace. Direct writes to `db/` are denied by the OS sandbox and commits must pass the mandatory deterministic state/closure gate (`enable_closure_gate=True`, `enable_independent_review=False`).
- **Pre-Gate Verification**: Stage canonical TIDAS JSONs under `staging/` (or `submission_manifest.json` with `"schema": "lci-bench.submission-manifest.v1"` for documented abstentions with no staged datasets). Before finishing, verify locally with:
  - `.venv/bin/python tools/check_package_closure.py staging --json`
  - `.venv/bin/python tools/flow_tool.py validate ...` and `.venv/bin/tiangong-lca dataset <type> validate ...`
- **Commit Execution**: Do **NOT** attempt to bypass `db/` write protections; the harness executes the mandatory gated atomic commit over `staging/` automatically when your session exits.
