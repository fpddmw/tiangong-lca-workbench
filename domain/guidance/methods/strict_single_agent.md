## Execution Mode Protocol (`Strict-Single-Agent`)

- **Strict Single-Agent Constraint**: `allow_native_subagents=False`. Complete the entire stage alone inside this single session—do **NOT** spawn subagents or delegate work to child agents (any subagent event is recorded as a hard protocol violation).
- **Staging & Voluntary Verification**: Stage canonical TIDAS JSONs under `staging/` (and `submission_manifest.json` with `"schema": "lci-bench.submission-manifest.v1"` for documented abstentions). Voluntarily verify with:
  - `.venv/bin/python tools/check_package_closure.py staging --json`
  - `.venv/bin/python -m lci_bench.cli_db --stage-root . check-closure`
  - `.venv/bin/tiangong-lca dataset <type> validate --input <PATH> --checks schema,business,references --json`
- **Commit (No Mandatory Gate)**: Commit your staged changeset explicitly when done:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
