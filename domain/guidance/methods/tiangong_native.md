## Mounted Capabilities & Commit (`TianGong-Native`)

- **Available Capabilities**: Full TianGong domain environment—both the unified CLI documented in [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md) (`.venv/bin/tiangong-lca` and `.venv/bin/tiangong-lci-tools` covering `flow`, `closure`, `projection`, `impact-probe`, `evidence-table`, `evidence-pages`, `db`, `corpus`) and the 19 TianGong domain `skills/` (16 upstream operational Skills plus `lci-scientific-modeling`, `lci-supply-gap-governance`, and `lci-scientific-maintenance`).
- **Workflow**: Solve autonomously end-to-end using native host capabilities. Consult relevant Skills under `skills/`, verify candidates with `tiangong-lca` and `tiangong-lci-tools` (`flow`, `closure`, `projection`, `impact-probe`), and check `tiangong-lci-tools db trace-refs` before mutating existing assets.
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
