## Execution Mode Protocol (`Native-Orchestrator`)

- **Native Multi-Agent Orchestration**: Explicitly use the host's native orchestrator / subagent delegation to decompose coupled unit processes, verify primary `[Page N]` evidence across documents, and integrate supplier links cleanly into `staging/`.
- **Voluntary Verification**: Before committing, run voluntary consistency checks:
  - `.venv/bin/python tools/check_package_closure.py staging --json`
  - `.venv/bin/python -m lci_bench.cli_db --stage-root . check-closure`
  - `.venv/bin/tiangong-lca dataset <type> validate --input <PATH> --checks schema,business,references --json`
- **Commit (No Mandatory Gate)**: Integrate verified outputs (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
