## Mounted Capabilities & Commit (`TianGong-Native`)

- **Available Capabilities**: Full TianGong domain environment—both the specialized tools documented in [docs/SHARED_TOOLING_GUIDE.md](docs/SHARED_TOOLING_GUIDE.md) (`.venv/bin/tiangong-lca`, `.venv/bin/tiangong-lci-tools`, and Python helpers `tools/science_check.py impact-probe` / `tools/evidence_pages.py`) and the TianGong domain `skills/` (including shared scientific references under `skills/references/`).
- **Workflow**: Solve autonomously end-to-end using native host capabilities. Consult relevant Skills under `skills/`, verify candidates with `tiangong-lca`, `tiangong-lci-tools` (`flow`, `closure`, `projection`), and `tools/science_check.py impact-probe`, and check `db trace-refs` before mutating existing assets.
- **Commit**: Stage outputs under `staging/` (and `submission_manifest.json` if needed) and commit explicitly via:
  ```sh
  .venv/bin/python -m lci_bench.cli_commit --stage-root . --disable-state-gate --disable-review-gate
  ```
