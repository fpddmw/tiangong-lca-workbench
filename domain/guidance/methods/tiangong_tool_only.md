## Mounted Capabilities & Commit (`TianGong-Tool-Only`)

- **Available Tools**: Full TianGong domain CLI and verification tooling are mounted without specialized Skills—see [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md):
  - `.venv/bin/tiangong-lca` (`@tiangong-lca/cli@0.4.5` schema/business/reference validation, flow search/get, contract inspection)
  - `.venv/bin/tiangong-lci-tools` (unified TypeScript/Node.js CLI: `flow {contract|build|update|validate}`, `closure staging --json`, `projection staging --json`, `impact-probe staging --json`, `evidence-table`, `evidence-pages`, `db`, `corpus`)
  - `.venv/bin/python -m lci_bench.cli_db` (`stage`/`save-manifest`/`list-staged`) and `.venv/bin/python -m lci_bench.cli_commit`
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
