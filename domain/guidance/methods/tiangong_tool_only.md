## Mounted Capabilities & Commit (`TianGong-Tool-Only`)

- **Mounted Environment**: Full TianGong offline CLI and scientific feedback tools documented in [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md) (`.venv/bin/tiangong-lca`, `.venv/bin/tiangong-lci-tools` covering `flow`, `closure`, `projection`, `impact-probe`, `evidence-table`, `evidence-pages`, `db`, `corpus`), plus neutral stage I/O (`.venv/bin/python -m lci_bench.cli_corpus`, `.venv/bin/python -m lci_bench.cli_db`). Domain Skills are not mounted in this configuration.
- **Autonomy**: Solve the stage autonomously end-to-end using native host capabilities and mounted tools.
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
